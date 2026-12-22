#!/usr/bin/env python3
"""Live clipping end to end: feeds a 2-minute piece of a recording into a live session at real speed (as if it were
OBS writing it), with speech-to-text replaced by the recording's known words, and checks a clip comes out of the
rolling buffer, rendered, and that the buffer is deleted afterwards.
Usage: test_live.py VIDEO TRANSCRIPT.json START_SECONDS   (takes about 2.5 minutes)"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

video, tjson, start = sys.argv[1], sys.argv[2], float(sys.argv[3])
data = Path(tempfile.mkdtemp(prefix="cf-live-"))
os.environ.update(CLIPFORGE_DATA=str(data), CLIPFORGE_NO_MONITOR="1", NO_BROWSER="1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa
words_all = json.loads(Path(tjson).read_text())


def fake(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    n = engine._wav_seconds(wav)
    return [{**w, "s": round(w["s"] - start, 2), "e": round(w["e"] - start, 2)} for w in words_all
            if start + offset - 0.01 <= w["s"] and w["e"] <= start + offset + n + 0.01], "en"


engine.transcribe = fake
import app  # noqa  (sets up the database and job workers)
import db  # noqa
import live  # noqa

feed = data / "feed.ts"
engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-ss", str(start), "-i", video, "-t", "120", "-c:v", "libx264",
            "-preset", "ultrafast", "-g", "30", "-c:a", "aac", str(feed)])
uid = db.x("INSERT INTO users(username, salt, pw, created) VALUES(?,?,?,?)", ("livetester", "s", "x", time.time()))
live.SEG = 30
sid = live.start(uid, "file", str(feed), None, 40, data)
t = time.time()
while time.time() - t < 240:
    r = db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True)
    if r["state"] in ("ended", "error", "stopped") and not live.running(sid):
        break
    time.sleep(3)
print("session:", r["state"], "|", r["message"])
deadline = time.time() + 120
while time.time() < deadline:
    clips = db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.kind='live'")
    if clips and all(c["status"] in ("ready", "error") for c in clips):
        break
    time.sleep(2)
ok = True
for c in clips:
    qc = json.loads(c["qc"] or "null") or {}
    print(f"clip {c['id']}: {c['status']} {c['t1'] - c['t0']:.1f}s judge={json.loads(c['judge'] or '{}').get('total')} qc={qc.get('ok')} {c['error'] or ''}")
    ok &= c["status"] == "ready"
print(("PASS" if clips and ok else "FAIL"), "live clip made from the rolling buffer")
gone = not (data / "live" / str(sid)).exists()
print(("PASS" if gone else "FAIL"), "buffer deleted after the session")
sys.exit(0 if clips and ok and gone else 1)
