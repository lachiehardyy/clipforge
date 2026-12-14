#!/usr/bin/env python3
"""Check dead air removal (jump cuts) on a made-up clip where we know exactly what is in it.

The test video has eight bursts of "talking" (loud noise shaped like speech, each with a matching word in the
transcript) separated by pauses of different kinds:
  - short pauses (0.3 s) that are natural breathing room and must be KEPT
  - long silent pauses (1.5 to 3 s) that are dead air and must be CUT
  - a long pause with quiet background music, which counts as dead air and must be CUT
  - a long pause holding a loud laugh with no words, which must be KEPT
Every burst starts with a white flash in the picture, so after rendering we can check that sound and picture still
line up at every cut. Needs ffmpeg and numpy only (no speech model).

Usage: test_deadair.py
"""
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa: E402

SR, FPS, W, H = 16000, 30, 320, 180
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


# (kind, length) in order. talk = a burst with a word; the others are pauses.
TIMELINE = [("quiet", 0.6), ("talk", 1.2), ("quiet", 0.3), ("talk", 1.0), ("quiet", 2.0), ("talk", 1.4), ("quiet", 0.3),
            ("talk", 0.8), ("music", 2.5), ("talk", 1.0), ("laugh", 1.6), ("quiet", 0.3), ("talk", 1.2), ("quiet", 3.0),
            ("talk", 1.1), ("quiet", 1.5), ("talk", 1.0), ("quiet", 1.0)]


def build(tmp):
    rnd = np.random.default_rng(3)
    audio, words, flashes, t = [], [], [], 0.0
    for kind, ln in TIMELINE:
        n = int(ln * SR)
        x = np.zeros(n, dtype=np.float32)
        if kind == "talk":
            env = 0.6 + 0.4 * np.sin(np.linspace(0, ln * 2 * np.pi * 4, n)) ** 2      # syllable-like wobble
            x = (rnd.standard_normal(n) * 0.18 * env).astype(np.float32)
            words.append({"w": f"word{len(words) + 1}", "s": round(t, 3), "e": round(t + ln, 3)})
            flashes.append(t)
        elif kind == "music":
            x = (0.004 * np.sin(2 * np.pi * 220 * np.arange(n) / SR)).astype(np.float32)   # about 33 dB under the talking
        elif kind == "laugh":
            x = (rnd.standard_normal(n) * 0.2 * (np.sin(np.linspace(0, ln * 2 * np.pi * 6, n)) > 0)).astype(np.float32)
        audio.append(x)
        t += ln
    pcm = (np.clip(np.concatenate(audio), -1, 1) * 32767).astype(np.int16)
    wav = tmp / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    flash = "+".join(f"between(t,{f:.3f},{f + 0.2:.3f})" for f in flashes)
    video = tmp / "src.mp4"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=0x202020:s={W}x{H}:r={FPS}:d={t:.3f}",
                    "-i", str(wav), "-vf", f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='{flash}'",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video)],
                   check=True)
    return video, words, flashes, t


def stream_durations(path):
    out = subprocess.run([engine.ffmpeg(), "-hide_banner", "-i", str(path), "-map", "0:v", "-f", "null", "-",
                          "-map", "0:a", "-f", "null", "-"], capture_output=True, text=True).stderr
    return out


def flash_times(path):
    """Times (s) where the picture turns bright: the start of each flash."""
    raw = subprocess.run([engine.ffmpeg(), "-loglevel", "error", "-i", str(path), "-vf", "scale=16:28,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True).stdout
    fr = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 16 * 28).mean(axis=1)
    info = engine.probe_info(path)
    bright = fr > 128
    return [i / info["fps"] for i in range(len(bright)) if bright[i] and (i == 0 or not bright[i - 1])]


def sound_level(path):
    """Loudness (dB) every 10 ms."""
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "o.wav"
        engine.extract_audio(path, wav)
        x = engine._read_wav(wav, 0, 1e6)
    n = int(SR * 0.01)
    m = len(x) // n
    db = 20 * np.log10(np.sqrt((x[:m * n].reshape(m, n) ** 2).mean(axis=1)) + 1e-6)
    return np.maximum(db, np.percentile(db, 90) - 30)    # ignore how deep the 15 ms fades at the joins go


def onset_near(db, t, reach=0.08):
    """Where, within `reach` of t, the sound rises the most (comparing the 60 ms after with the 60 ms before)."""
    best, at = -1e9, None
    for i in range(max(6, int((t - reach) * 100)), min(len(db) - 6, int((t + reach) * 100) + 1)):
        rise = db[i:i + 6].mean() - db[i - 6:i].mean()
        if rise > best:
            best, at = rise, i / 100
    return at, best


def main():
    tmp = Path(tempfile.mkdtemp(prefix="cf_deadair_"))
    video, words, flashes, total = build(tmp)
    start, end = words[0]["s"], words[-1]["e"]

    # ---- the plan, on its own
    cut_start = max(0.0, start - 0.2)
    dur = (end + 0.5) - cut_start
    db = engine.loudness(video, cut_start, dur)
    plan = engine.dead_air_plan(db, words, cut_start)
    check("found dead air to cut", plan is not None)
    gaps = [(plan[i][1], plan[i + 1][0]) for i in range(len(plan) - 1)]
    print("  kept:", [(round(a, 2), round(b, 2)) for a, b in plan])
    for w in words:
        inside = any(a - 0.01 <= w["s"] and w["e"] <= b + 0.01 for a, b in plan)
        check(f"{w['w']} kept whole", inside)
    t, expect_cut, expect_keep = 0.0, [], []
    for kind, ln in TIMELINE:
        if kind in ("quiet", "music") and ln >= 1.0 and t > 0.1 and t + ln < total - 1.1:
            expect_cut.append((t, t + ln, kind))
        if kind in ("laugh",) or (kind == "quiet" and ln < 0.5):
            expect_keep.append((t, t + ln, kind))
        t += ln
    for a, b, kind in expect_cut:
        hit = [g for g in gaps if g[0] >= a - 0.01 and g[1] <= b + 0.01]
        removed = sum(g1 - g0 for g0, g1 in hit)
        check(f"{kind} pause at {a:.1f}s ({b - a:.1f}s) cut down to about 0.24s", hit and abs((b - a) - removed - 0.24) < 0.06,
              f"removed {removed:.2f}s")
    for a, b, kind in expect_keep:
        check(f"{kind} at {a:.1f}s ({b - a:.1f}s) kept", any(p0 <= a + 0.01 and b - 0.01 <= p1 for p0, p1 in plan))
    check("no more than 0.2s of quiet before the first word", start - plan[0][0] <= 0.21, f"{start - plan[0][0]:.2f}s")
    check("last word rings out for about 0.3s", abs(plan[-1][1] - (end + 0.3)) < 0.06, f"{plan[-1][1] - end:.2f}s")
    # a clip that starts with a long silence: the silence goes
    lead = engine.dead_air_plan(np.concatenate([np.full(100, -70.0), np.full(200, -15.0)]), [{"s": 2.0, "e": 6.0}], 0.0)
    check("long silence before the first word trimmed to about 0.12s", lead and abs(lead[0][0] - 1.88) < 0.03,
          str(lead and lead[0]))

    # ---- remapping caption times
    rw = engine.remap_words(words, plan)
    check("every word still has a caption", len(rw) == len(words))
    check("caption times only move earlier", all(r["s"] <= w["s"] - cut_start + 1e-6 for r, w in zip(rw, words)))

    # ---- a real render
    out = tmp / "out.mp4"
    rep = {}
    used = engine.render_clip(video, start, end, words, out, layout="blur", captions=True, dead_air=True, report=rep)
    info = engine.probe_info(out)
    print("  report:", {k: v for k, v in rep.items() if k != "pieces"}, "layout:", used)
    check("clip is 1080x1920", (info["w"], info["h"]) == (1080, 1920))
    check("clip got shorter by what was removed", abs(info["dur"] - rep["length"]) < 0.12 and rep["removed"] > 5,
          f"file {info['dur']:.2f}s, expected {rep['length']:.2f}s, removed {rep['removed']:.2f}s")
    check("several jump cuts made", rep["cuts"] >= 4, str(rep["cuts"]))
    fl, lv = flash_times(out), sound_level(out)
    on = [onset_near(lv, f) for f in fl]
    print("  flashes:", [round(x, 2) for x in fl])
    print("  sounds: ", [(x, round(r)) for x, r in on])
    check("every talking burst is still there", len(fl) == len(words), f"{len(fl)} flashes for {len(words)} words")
    expected = [engine.remap_time(f, rep["pieces"]) for f in flashes]
    check("flashes where they should be", len(fl) == len(expected) and max(abs(a - b) for a, b in zip(fl, expected)) < 0.05,
          str([round(a - b, 3) for a, b in zip(fl, expected)]))
    worst = max((abs(f - s) if s is not None and r > 10 else 9 for f, (s, r) in zip(fl, on)), default=9)
    check("sound and picture in step at every cut (within a frame and a half)", worst <= 0.05, f"worst {worst * 1000:.0f} ms")

    # ---- switched off: nothing changes
    out2 = tmp / "plain.mp4"
    rep2 = {}
    engine.render_clip(video, start, end, words, out2, layout="blur", captions=True, dead_air=False, report=rep2)
    check("off: clip keeps its full length", abs(engine.probe_info(out2)["dur"] - dur) < 0.12 and rep2["cuts"] == 0)

    # ---- nothing worth cutting: plain render
    tight = [{"w": "a", "s": 0.0, "e": 30.0}]
    check("no pauses: no plan", engine.dead_air_plan(np.full(500, -20.0), tight, 0.0) is None)
    print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
