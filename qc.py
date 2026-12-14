"""Quality check (QC agent): looks at a finished clip file before it reaches review.

Every check here measures the real file with ffmpeg; nothing is assumed. A check that fails at level "fail" keeps
the clip out of the review queue until it is fixed (re-rendered, trimmed or approved anyway by hand).
"""
import re
import subprocess
import time

import engine

VERSION = "qc-1"
SAFE_BOTTOM_PCT = 12        # TikTok / Reels / Shorts put buttons and the caption over roughly the bottom 12%
SAFE_TOP_PCT = 80           # ...and the account name / search bar over the top ~10–20%
TECHNICAL = {"format", "codec", "audio", "duration"}      # problems a fresh render can fix


def _measure(path):
    """One ffmpeg pass: stream info, black stretches, silent stretches, peak and mean volume."""
    cmd = [engine.ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
           "-vf", "blackdetect=d=0.4:pix_th=0.10", "-af", "silencedetect=n=-45dB:d=2.5,volumedetect", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True, timeout=600).stderr or ""
    m = {"vcodec": None, "acodec": None, "w": None, "h": None, "dur": 0.0, "black": [], "silence": [],
         "max_db": None, "mean_db": None}
    v = re.search(r"Stream #\S+.*?Video: (\w+).*?\b(\d{2,5})x(\d{2,5})\b", err)
    if v:
        m["vcodec"], m["w"], m["h"] = v[1], int(v[2]), int(v[3])
    a = re.search(r"Stream #\S+.*?Audio: (\w+)", err)
    if a:
        m["acodec"] = a[1]
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if d:
        m["dur"] = int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3])
    for s, e in re.findall(r"black_start:(\d+(?:\.\d+)?) black_end:(\d+(?:\.\d+)?)", err):
        m["black"].append((float(s), float(e)))
    starts = [float(x) for x in re.findall(r"silence_start: (-?\d+(?:\.\d+)?)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: (\d+(?:\.\d+)?)", err)]
    for i, s in enumerate(starts):
        m["silence"].append((max(0.0, s), ends[i] if i < len(ends) else m["dur"]))
    mx = re.search(r"max_volume: (-?\d+(?:\.\d+)?) dB", err)
    mn = re.search(r"mean_volume: (-?\d+(?:\.\d+)?) dB", err)
    m["max_db"] = float(mx[1]) if mx else None
    m["mean_db"] = float(mn[1]) if mn else None
    return m


def _cut_words(words, t0, t1):
    """Words the cut slices through at the start or end (the clip begins or ends partway through a word)."""
    a, b = t0 - 0.2, t1 + 0.5          # the render keeps 0.2 s before and 0.5 s after the cut
    start = [w for w in words if w["s"] + 0.05 < a < w["e"] - 0.08]
    end = [w for w in words if w["s"] + 0.08 < b < w["e"] - 0.05]
    return start, end


def check(path, clip, words=None):
    """-> {"ok", "checks": [...], "version", "at"}. clip needs t0, t1 and optionally cap_pos, captions."""
    m = _measure(path)
    checks = []

    def add(key, label, ok, detail, level="fail"):
        checks.append({"key": key, "label": label, "ok": bool(ok), "detail": detail, "level": level})

    add("format", "1080x1920 (9:16)", (m["w"], m["h"]) == (1080, 1920), f"{m['w']}x{m['h']}")
    add("codec", "H.264 video", m["vcodec"] == "h264", m["vcodec"] or "no video stream")
    add("audio", "AAC audio", m["acodec"] == "aac", m["acodec"] or "no audio stream")
    want = float(clip["t1"]) - float(clip["t0"]) + 0.7
    if clip.get("dead_air") or clip.get("jumpcut"):       # pauses were taken out, so it is meant to be shorter
        ok = want * 0.4 <= m["dur"] <= want + 1.5
    else:
        ok = abs(m["dur"] - want) <= 1.5
    add("duration", "Length matches the cut", ok, f"{m['dur']:.1f} s (cut is {want:.1f} s)")
    black = sum(e - s for s, e in m["black"])
    lead = next((e - s for s, e in m["black"] if s < 0.3), 0.0)
    add("black", "No black screen", black < 1.0 and lead < 0.6,
        "none" if not m["black"] else f"{black:.1f} s black" + (" at the start" if lead >= 0.6 else ""))
    if m["mean_db"] is not None:
        add("silent", "Has sound", m["mean_db"] > -50, f"average {m['mean_db']:.0f} dB")
        add("clipping", "No distorted (clipping) audio", (m["max_db"] or -99) < -0.05, f"peak {m['max_db']:.1f} dB", "warn")
        add("loudness", "Loud enough for phones", m["mean_db"] > -32, f"average {m['mean_db']:.0f} dB", "warn")
    long_quiet = [(s, e) for s, e in m["silence"] if e - s >= 2.5]
    add("dead_air", "No long silences", not long_quiet,
        "none" if not long_quiet else ", ".join(f"{e - s:.0f} s at {s:.0f} s" for s, e in long_quiet[:3]), "warn")
    if clip.get("captions"):
        pct = clip.get("cap_pos")
        ok = pct is None or SAFE_BOTTOM_PCT <= float(pct) <= SAFE_TOP_PCT
        add("safe_area", "Captions clear of app buttons", ok,
            "automatic position" if pct is None else f"{pct}% from the bottom", "warn")
    if words:
        cut_in, cut_out = _cut_words(words, float(clip["t0"]), float(clip["t1"]))
        add("start", "Doesn't start mid-word", not cut_in, ("starts during “" + cut_in[0]["w"] + "”") if cut_in else "clean", "warn")
        add("end", "Doesn't end abruptly", not cut_out, ("cuts off “" + cut_out[0]["w"] + "”") if cut_out else "clean")
    fails = [c for c in checks if not c["ok"] and c["level"] == "fail"]
    return {"ok": not fails, "checks": checks, "version": VERSION, "at": time.time(),
            "fixable": bool(fails) and all(c["key"] in TECHNICAL for c in fails)}


def summary(result):
    if not result:
        return None
    bad = [c["label"] for c in result.get("checks", []) if not c["ok"] and c["level"] == "fail"]
    warn = [c["label"] for c in result.get("checks", []) if not c["ok"] and c["level"] == "warn"]
    return {"ok": result.get("ok"), "fails": bad, "warnings": warn}
