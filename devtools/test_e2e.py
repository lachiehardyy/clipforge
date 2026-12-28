#!/usr/bin/env python3
"""End-to-end check of the stream-first pipeline against the local streaming rig (make_rig.py).

Everything is real except speech-to-text: the Whisper models can't be downloaded in the sandbox, so `engine.transcribe`
is replaced by a stand-in that returns the words the rig really spoke inside the audio window it is given. (That makes the
transcript perfect; it does NOT tell you how Whisper would do. Fetching, section scanning, scoring, the four analysts,
selective retrieval and ffmpeg rendering are the real code.)

Usage: test_e2e.py [RIGDIR]
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
RIG = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rig/r30")
os.environ["CLIPFORGE_NO_MONITOR"] = "1"

import db, engine, footage, orchestrator, pipeline  # noqa
import devtools.rig_server as rs  # noqa

truth = json.loads((RIG / "truth.json").read_text())
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


ASR_CALLS = []


def fake_transcribe(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    n = engine._wav_seconds(wav)
    ASR_CALLS.append((round(offset), round(n), model_size))
    ws = [dict(w) for w in truth["words"] if offset - 0.01 <= w["s"] and w["e"] <= offset + n + 0.01]
    return ws, "en"


engine.transcribe = fake_transcribe

DATA = Path(tempfile.mkdtemp(prefix="cf_e2e_"))
db.init(DATA / "clipforge.db")
pipeline.init(DATA)
uid = db.create_user("tester", "pw12345678")
srv, port = rs.start(RIG, 0, 0)
BASE = f"http://127.0.0.1:{port}"


# the rig's best moments rate 78 and 79: enough for a campaign's clip, not for one without a campaign (queuerules.GENERIC)
CAMPAIGN = db.x("INSERT INTO campaigns(user_id, name, active, created) VALUES(?,?,1,?)", (uid, "Rig", time.time()))


def new_project(url, **opts):
    o = {"count": 0, "target": 30, "layout": "auto", "captions": True, **opts}
    return db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, campaign_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (uid, "rig stream", url, "url", "queued", 0, "", json.dumps(o), time.time(), CAMPAIGN))


pid = new_project(BASE + "/hls/master.m3u8")
rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
t0 = time.time()
pipeline._run(pid)
took = time.time() - t0
p = db.get_project(pid)
st = orchestrator.state(pid)
print(json.dumps({k: st[k] for k in ("mode", "stage", "label", "duration")}), "status:", p["status"], p["message"])
check("project finished", p["status"] == "done", p["message"] + " " + (p["error"] or ""))
check("ran stream-first, not full download", st["mode"] == "stream_first", str(st["mode"]))
check("no full recording on disk", not p["src_path"])
s1 = st["stage1"]
check("stage 1 covered every section", s1["sections_total"] >= 3 and s1["sections_done"] == s1["sections_total"],
      f"{s1['sections_done']}/{s1['sections_total']}")
# ---- whole recording covered by the audio that was actually transcribed
cov = sorted(ASR_CALLS)
span = max(o + n for o, n, _ in cov) - min(o for o, n, _ in cov)
check("scan reached the end of the recording", max(o + n for o, n, _ in cov) >= truth["duration"] - 5, f"last audio ends {max(o + n for o, n, _ in cov)}s of {truth['duration']}s")
fast = orchestrator.config(db.get_settings(uid))["stage1_model"]
n_fast = sum(1 for *_, m in cov if m == fast)
check("stage 1 used the fast model once per section; deeper model only for shortlisted stretches", n_fast == s1["sections_total"] and len(cov) > n_fast,
      f"{n_fast} fast calls, {len(cov) - n_fast} deeper calls")
# ---- candidates vs. the six real moments
moments = truth["moments"]
cands = st["stage2"]["candidates"]
acc = [c for c in cands if c["status"] == "accepted"]
print(f"candidates {len(cands)}, accepted {len(acc)}, rejected {st['stage2']['rejected']}")
for c in cands[:12]:
    print(f"   {c['status']:9s} {c['t0']:7.1f}-{c['t1']:7.1f} init {c['initial']} score {c['score']}  {c['why']}")


def hit(m, lst):
    return any(c["t0"] <= m["end"] and c["t1"] >= m["start"] for c in lst)


found = [m for m in moments if hit(m, cands)]
check("every real moment became a candidate", len(found) == len(moments), f"{len(found)}/{len(moments)}: missing {[m['kind'] for m in moments if m not in found]}")
got = [m for m in moments if hit(m, acc)]
cap_n = st["stage2"]["accepted"]
missed = [m for m in moments if m not in got]
why_missed = [next((c["why"] for c in cands if c["t0"] <= m["end"] and c["t1"] >= m["start"]), "?") for m in missed]
print("accepted real moments:", [m["kind"] for m in got], "| missed:", list(zip([m["kind"] for m in missed], why_missed)))
check("accepted clips are real moments, and any real moment left out was left out only by the per-stream cap or the quality bar",
      len(got) >= min(len(moments), cap_n) - 0 and all(w.startswith(("Not in the best", "Below the quality bar")) for w in why_missed),
      str(why_missed))
check("not mediocre filler: accepted clips overlap real moments", sum(1 for c in acc if any(c['t0'] <= m['end'] and c['t1'] >= m['start'] for m in moments)) >= len(acc) - 1,
      f"{len(acc)} accepted")
# ---- clips rendered 1080x1920 from selective footage
clips = db.clips_for(pid)
check("clips were rendered", clips and all(c["status"] == "ready" for c in clips), str([c["status"] for c in clips]))
bad = []
for c in clips:
    w, h, d = engine.probe(DATA / c["file"])
    if (w, h) != (1080, 1920):
        bad.append((c["id"], w, h))
check("every clip is 1080x1920", not bad, str(bad))
data = st["data"]
full = os.path.getsize(RIG / "full.mp4")
print(f"bytes retrieved {data['bytes'] / 1e6:.1f} MB; whole recording is {full / 1e6:.1f} MB; server sent {rs.STATS['bytes'] / 1e6:.1f} MB in {rs.STATS['requests']} requests")
print("   by kind (MB):", {k: round(v["bytes"] / 1e6, 1) for k, v in data["by_kind"].items()})
check("retrieved far less than the recording", rs.STATS["bytes"] < 0.45 * full, f"{rs.STATS['bytes'] / full:.0%}")
check("meter matches what the server sent (within 15%)", abs(data["bytes"] - rs.STATS["bytes"]) <= 0.15 * rs.STATS["bytes"], f"{data['bytes']} vs {rs.STATS['bytes']}")
cache = footage.disk_use()
print("footage cache:", cache)
tim = st["timings"] or {}
print("timings", tim, f"total {took:.1f}s")
check("analysis started within seconds", (tim.get("first_analysis") or 99) < 20, str(tim.get("first_analysis")))

# ---- re-render with a different watermark/title: no re-analysis, no re-scan
before = len(ASR_CALLS)
b0 = rs.STATS["bytes"]
c0 = clips[0]
t = time.time()
db.update("clips", c0["id"], title="A brand new title")
pipeline.render_clip_row(c0["id"])
c1 = db.get_clip(c0["id"])
check("re-render works from cached footage", c1["status"] == "ready" and c1["version"] > c0["version"], f"v{c0['version']}->v{c1['version']} {time.time() - t:.1f}s")
check("re-render did no transcription", len(ASR_CALLS) == before)
check("re-render fetched nothing new", rs.STATS["bytes"] == b0, f"{rs.STATS['bytes'] - b0} bytes")

# ---- same recording again as a new project: the section cache is reused
before = len(ASR_CALLS)
pid2 = new_project(BASE + "/hls/master.m3u8")
b0 = rs.STATS["bytes"]
t = time.time()
pipeline._run(pid2)
st2 = orchestrator.state(pid2)
print(f"second project: {time.time() - t:.1f}s; new audio transcribed in scan: {len(ASR_CALLS) - before} calls; bytes {(rs.STATS['bytes'] - b0) / 1e6:.1f} MB")
check("second project reused cached sections", st2["stage1"]["cached"] == st2["stage1"]["sections_total"], f"{st2['stage1']['cached']}/{st2['stage1']['sections_total']}")

# ---- a refind with a new brief re-uses the scan
before = len(ASR_CALLS)
pipeline.run_refind(pid, {"brief": "someone lying or getting scared"})
st3 = orchestrator.state(pid)
check("refind scanned from cache", st3["stage1"]["cached"] == st3["stage1"]["sections_total"])

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
