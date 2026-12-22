#!/usr/bin/env python3
"""Old full-download workflow vs the new stream-first workflow, on the same recording, over the same throttled link.

Both runs use the real application code (pipeline._run). Only speech-to-text is a stand-in (see test_e2e.py), so:
  * MEASURED here: time until analysis can begin, bytes over the wire, disk used, number of candidates/clips, which real
    moments were found, failures, wall-clock for everything except speech-to-text.
  * COUNTED, not timed: how many seconds of audio went to speech-to-text, per model (that is where the real time and cost go).

Usage: compare.py RIGDIR [--mbps 40] [--out report.json]
"""
import argparse
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
ap = argparse.ArgumentParser()
ap.add_argument("rig")
ap.add_argument("--mbps", type=float, default=40)
ap.add_argument("--out", default="")
a = ap.parse_args()
os.environ["CLIPFORGE_NO_MONITOR"] = "1"
RIG = Path(a.rig)

import db, engine, footage, orchestrator, pipeline  # noqa
import devtools.rig_server as rs  # noqa

truth = json.loads((RIG / "truth.json").read_text())
ASR = []                # (model, seconds of audio)
_t_first_asr = []


def fake_transcribe(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    n = engine._wav_seconds(wav)
    ASR.append((model_size or "default", n))
    if not _t_first_asr:
        _t_first_asr.append(time.time())
    return [dict(w) for w in truth["words"] if offset - 0.01 <= w["s"] and w["e"] <= offset + n + 0.01], "en"


engine.transcribe = fake_transcribe
srv, port = rs.start(RIG, 0, a.mbps)
BASE = f"http://127.0.0.1:{port}"


def dir_size(p):
    return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())


def run(mode):
    DATA = Path(tempfile.mkdtemp(prefix=f"cf_cmp_{mode}_"))
    db.init(DATA / "clipforge.db")
    pipeline.init(DATA)
    uid = db.create_user("t", "pw12345678")
    db.set_setting(uid, "ingest_mode", mode)
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created) VALUES(?,?,?,?,?,?,?,?,?)",
               (uid, "rig", BASE + "/hls/master.m3u8", "url", "queued", 0, "", json.dumps({"count": 0, "target": 30, "layout": "auto", "captions": True}), time.time()))
    ASR.clear()
    _t_first_asr.clear()
    rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
    t0 = time.time()
    fails = 0
    try:
        pipeline._run(pid)
    except Exception as e:
        fails += 1
        print("run failed:", e)
    total = time.time() - t0
    p = db.get_project(pid)
    clips = db.clips_for(pid)
    first = (_t_first_asr[0] - t0) if _t_first_asr else None
    found = [m["kind"] for m in truth["moments"] if any(c["t0"] <= m["end"] and c["t1"] >= m["start"] for c in clips)]
    secs = {}
    for m, n in ASR:
        secs[m] = round(secs.get(m, 0) + n)
    cands = db.q("SELECT COUNT(*) AS n FROM candidates WHERE project_id=?", (pid,), one=True)["n"]
    # the original flow keeps the whole recording; the new one only a cache of the pieces it fetched
    res = {"mode": mode, "status": p["status"], "message": p["message"], "seconds_until_analysis_starts": round(first, 1) if first else None,
           "total_seconds": round(total, 1), "bytes_over_the_wire_MB": round(rs.STATS["bytes"] / 1e6, 1), "requests": rs.STATS["requests"],
           "disk_MB_sources_and_cache": round((dir_size(DATA / "projects" / str(pid) / "source*") if False else
                                               sum(f.stat().st_size for f in (DATA / "projects" / str(pid)).glob("source*")) +
                                               dir_size(DATA / "cache")) / 1e6, 1),
           "candidates_examined": cands or None, "clips": len(clips), "real_moments_in_clips": found,
           "failed_clips": sum(1 for c in clips if c["status"] != "ready"), "failed_runs": fails,
           "asr_audio_seconds_by_model": secs}
    ing = json.loads(p.get("ingest") or "{}")
    res["method"] = ing.get("mode")
    return res


old = run("full_download")
new = run("stream_first")
rep = {"link_mbps": a.mbps, "recording_seconds": truth["duration"], "full_recording_MB": round(os.path.getsize(RIG / "full.mp4") / 1e6, 1),
       "old_full_download": old, "new_stream_first": new}
print(json.dumps(rep, indent=1))
if a.out:
    Path(a.out).write_text(json.dumps(rep, indent=1))
