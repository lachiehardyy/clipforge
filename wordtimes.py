"""Exact word times: each caption word shows up at the moment it is said.

Speech-to-text says roughly when a word was spoken; it is often a few tenths of a second out, which is what makes
captions look automatic. WhisperMLX (its aligner, a small sound model) listens to the clip again with the words already
known, and finds where each one really starts and ends. The words themselves never change here, only their times.

It is set up by itself, once, into its own folder (data/captions/timing), and runs as a short-lived helper on the Mac.
Anything that goes wrong leaves the times as they were: a clip is never lost or held up by this.
"""
import json
import platform
import re
import subprocess
import tempfile
from pathlib import Path

import captionkit

HERE = Path(__file__).resolve().parent
GAP = 0.6              # a pause this long starts a new piece
LONGEST = 14.0         # seconds; longer pieces are cut at the next sentence end
PAD = 0.45             # how far outside the rough times a word may turn out to be
MIN_SCORE = 0.15       # how sure the aligner must be of a word
MAX_SHIFT = 0.9        # a word that moves further than this was matched to the wrong sound
MIN_WORD = 0.06
_NOT_ENGLISH = re.compile(r"[^\x00-\u024F\u2000-\u206F\u20A0-\u20BF\U0001F000-\U0001FAFF\u2600-\u27BF]")


def packages():
    """What the helper needs. WhisperMLX 4 only runs on macOS 15 and newer. Its other parts (telling speakers apart,
    its own speech-to-text) aren't used, so what they need isn't downloaded."""
    try:
        old = 0 < int((platform.mac_ver()[0] or "0").split(".")[0]) < 15
    except ValueError:
        old = False
    return ["whispermlx==3.15.0" if old else "whispermlx==4.0.2"], \
           ["torch~=2.8.0" if old else "torch~=2.15.0", "transformers>=4.48,<6", "nltk>=3.9.1", "pandas>=2.2.3", "scipy>=1.15.1",
            "numpy>=2.1.0", "tqdm", "huggingface-hub>=0.28.1"]


def pieces(words, length):
    """The words cut into short stretches to listen to: [(start, end, [word indexes])], in the words' seconds."""
    out, cur = [], []
    for i, w in enumerate(words):
        if cur:
            last = words[cur[-1]]
            long = w["s"] - words[cur[0]]["s"] > LONGEST and re.search(r"[.?!]$", str(last["w"]))
            if w["s"] - last["e"] > GAP or long or w["s"] - words[cur[0]]["s"] > 2 * LONGEST:
                out.append(cur)
                cur = []
        cur.append(i)
    if cur:
        out.append(cur)
    res = []
    for k, idx in enumerate(out):
        a, b = words[idx[0]]["s"] - PAD, words[idx[-1]]["e"] + PAD
        if k:                                    # never into the words of the pieces around it
            a = max(a, words[out[k - 1][-1]]["e"] - 0.05)
        if k + 1 < len(out):
            b = min(b, words[out[k + 1][0]]["s"] + 0.05)
        a, b = max(0.0, a), min(length, b)
        if b - a >= 0.1:
            res.append((round(a, 3), round(b, 3), idx))
    return res


def merge(words, segs, got):
    """The words with the found times. A word keeps its rough time where the found one can't be right, and the words
    always stay in order. -> (words, how many got an exact time)."""
    out = [dict(w) for w in words]
    hit = set()
    for (_a, _b, idx), found in zip(segs, got):
        for i, f in zip(idx, found or []):
            if not f:
                continue
            s, e, score = float(f[0]), float(f[1]), float(f[2] or 0)
            if score >= MIN_SCORE and e > s and abs(s - words[i]["s"]) <= MAX_SHIFT:
                out[i].update(s=round(s, 3), e=round(max(e, s + MIN_WORD), 3))
                hit.add(i)
    for i in range(1, len(out)):                 # in order, and never on top of each other
        p, w = out[i - 1], out[i]
        if w["s"] < p["s"] + 0.02:
            if i in hit and i - 1 not in hit:    # the rough one gives way
                p["s"] = max(0.0, round(min(p["s"], w["s"] - MIN_WORD), 3))
                if i > 1:
                    p["s"] = max(p["s"], out[i - 2]["s"] + 0.02)
            w["s"] = round(max(w["s"], p["s"] + 0.02), 3)
        if p["e"] > w["s"]:
            p["e"] = w["s"]
        w["e"] = round(max(w["e"], w["s"] + 0.02), 3)
    for w, o in zip(out, words):
        if abs(w["s"] - o["s"]) > 0.01 or abs(w["e"] - o["e"]) > 0.01:
            w["s0"], w["e0"] = o["s"], o["e"]    # a slur is muted at both times (censor.mute), so none slips through
    return out, len(hit)


def usable(words):
    text = "".join(str(w.get("w") or "") for w in words or [])
    return bool(text) and not _NOT_ENGLISH.search(text) and all(str(w.get("w") or "").strip() and " " not in w["w"].strip()
                                                               for w in words)


def refine(video, words, cancel=None):
    """The words (seconds in the video) with exact times, or the same words if that isn't possible right now."""
    if not words or not captionkit.ready("timing") or not usable(words):
        return words
    import engine
    base = max(0.0, words[0]["s"] - 1.0)
    length = words[-1]["e"] + 1.0 - base
    try:
        with tempfile.TemporaryDirectory() as td:
            wav, job = Path(td) / "clip.wav", Path(td) / "job.json"
            engine.extract_audio(video, wav, base, base + length, cancel)
            near = [{**w, "w": str(w["w"]).strip(), "s": w["s"] - base, "e": w["e"] - base} for w in words]
            segs = pieces(near, engine._wav_seconds(wav))
            job.write_text(json.dumps({"wav": str(wav), "segments": [
                {"start": a, "end": b, "words": [near[i]["w"] for i in idx]} for a, b, idx in segs]}), encoding="utf-8")
            r = subprocess.run([str(captionkit.timing_python()), str(HERE / "wordtimes_worker.py"), "align", str(job)],
                               capture_output=True, text=True, timeout=240, env=captionkit.timing_env())
        if r.returncode != 0:
            raise RuntimeError((r.stderr or "").strip()[-300:] or f"exit {r.returncode}")
        done, n = merge(near, segs, json.loads(r.stdout.strip().splitlines()[-1])["segments"])
        out = []
        for o, w in zip(words, done):
            x = {**o, "s": round(w["s"] + base, 3), "e": round(w["e"] + base, 3)}
            if "s0" in w:
                x.update(s0=o["s"], e0=o["e"])
            out.append(x)
        print(f"[clipforge] Word times: {n} of {len(words)} words timed exactly")
        return out
    except engine.Cancelled:
        raise
    except Exception as e:
        print(f"[clipforge] Word times left as they were: {type(e).__name__}: {str(e)[:300]}")
        return words
