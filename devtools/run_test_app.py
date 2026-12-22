#!/usr/bin/env python3
"""Starts the real ClipForge server for browser tests, with the local rig as the "platform" and a speech-to-text stand-in.
Usage: run_test_app.py RIGDIR DATADIR PORT [RIG_PORT]"""
import json, os, sys
from pathlib import Path

rig, data, port = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
os.environ.update(CLIPFORGE_DATA=data, PORT=port, NO_BROWSER="1", CLIPFORGE_NO_MONITOR="1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine  # noqa
import devtools.rig_server as rs  # noqa

truth = json.loads((rig / "truth.json").read_text())


def fake(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    n = engine._wav_seconds(wav)
    return [dict(w) for w in truth["words"] if offset - 0.01 <= w["s"] and w["e"] <= offset + n + 0.01], "en"


engine.transcribe = fake
srv, rp = rs.start(rig, int(sys.argv[4]) if len(sys.argv) > 4 else 0, 40)
print("rig on", rp, flush=True)
import app  # noqa
app.main()
