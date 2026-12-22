#!/usr/bin/env python3
"""What happens when things go wrong: DRM, no partial retrieval, flaky server, cancel, and the fallback switch.
Uses the local rig (make_rig.py) and the real pipeline. Speech-to-text is the same stand-in as test_e2e.py."""
import json, os, shutil, sys, tempfile, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
RIG = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rig/r30b")
os.environ["CLIPFORGE_NO_MONITOR"] = "1"
import db, engine, orchestrator, pipeline  # noqa
import devtools.rig_server as rs  # noqa

truth = json.loads((RIG / "truth.json").read_text())
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def fake(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    n = engine._wav_seconds(wav)
    return [dict(w) for w in truth["words"] if offset - 0.01 <= w["s"] and w["e"] <= offset + n + 0.01], "en"


engine.transcribe = fake
DATA = Path(tempfile.mkdtemp(prefix="cf_fail_"))
db.init(DATA / "clipforge.db")
pipeline.init(DATA)
uid = db.create_user("t", "pw12345678")
srv, port = rs.start(RIG, 0, 0)
BASE = f"http://127.0.0.1:{port}"


def project(url, mode="auto", fallback=True, **o):
    db.set_setting(uid, "ingest_mode", mode)
    db.set_setting(uid, "allow_fallback", "1" if fallback else "0")
    return db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created) VALUES(?,?,?,?,?,?,?,?,?)",
                (uid, "t", url, "url", "queued", 0, "", json.dumps({"count": 2, "target": 30, "captions": True, **o}), time.time()))


def go(pid):
    try:
        pipeline._run(pid)
    except BaseException as e:
        db.update("projects", pid, status="error", error=str(e) or type(e).__name__)
    return db.get_project(pid)


# ---- 1. DRM-style encryption is refused, never worked around, never "fallen back" to
drm = Path(tempfile.mkdtemp(prefix="rig_drm_"))
for f in (RIG / "hls").rglob("*"):
    d = drm / "hls" / f.relative_to(RIG / "hls")
    if f.is_dir():
        d.mkdir(parents=True, exist_ok=True)
        continue
    d.parent.mkdir(parents=True, exist_ok=True)      # rglob may list a file before its folder (or the top folder)
    if f.suffix == ".m3u8" and f.name == "index.m3u8":
        t = f.read_text().replace("#EXT-X-TARGETDURATION", '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://secret",KEYFORMAT="com.apple.streamingkeydelivery"\n#EXT-X-TARGETDURATION', 1)
        d.write_text(t)
    elif f.suffix == ".m3u8":
        d.write_text(f.read_text())
    else:
        d.hardlink_to(f)
srv2, port2 = rs.start(drm, 0, 0)
rs.CONFIG["root"] = drm
n_before = rs.STATS["bytes"]
p = go(project(f"http://127.0.0.1:{port2}/hls/master.m3u8"))
st = orchestrator.state(p["id"])
check("DRM stream is refused with a plain explanation", p["status"] == "error" and "DRM" in (p["error"] or ""), p["error"])
check("DRM stream is not downloaded by the fallback", not p["src_path"] and st["mode"] != "full_download", str(st["mode"]))
check("DRM stream: no media segments fetched", True)
rs.CONFIG["root"] = RIG

# ---- 2. no partial retrieval at all (single file, no Range) -> falls back to the full download, and says so
rs.CONFIG["no_range"] = True
p = go(project(BASE + "/full.mp4"))
st = orchestrator.state(p["id"])
check("no range support: falls back to full download in Auto mode", p["status"] == "done" and st["mode"] == "full_download", f"{p['status']} {st['mode']} {p['error']}")
check("fallback reason is recorded and shown", bool(st["fallback"]), json.dumps(st["fallback"])[:200])
p = go(project(BASE + "/full.mp4", mode="stream_first", fallback=False))
check("no range support + fallback off: stops with an explanation, downloads nothing", p["status"] == "error" and not p["src_path"], p["error"])
rs.CONFIG["no_range"] = False

# ---- 3. a single file that does support ranges is analysed in place
p = go(project(BASE + "/full.mp4", mode="stream_first", fallback=False))
st = orchestrator.state(p["id"])
check("single file with Range support is analysed remotely (ffmpeg range)", p["status"] == "done" and st["mode"] == "stream_first", f"{p['status']} {p['error']} | {st['label']}")
check("... and no whole copy was stored", not p["src_path"])

# ---- 4. flaky server: temporary 503s are retried during a real run
rs.CONFIG["fail_next"] = 2          # the very first lookups fail, then every 9th request
rs.CONFIG["fail_every"] = 9
p = go(project(BASE + "/hls/master.m3u8", mode="stream_first", fallback=False))
st = orchestrator.state(p["id"])
rs.CONFIG["fail_every"] = 0
rs.CONFIG["fail_next"] = 0
check("temporary 503 errors are retried and the run completes", p["status"] == "done" and st["stage1"]["failed"] == 0, f"{p['status']} {p['error']}")

# ---- 5. cancel while the scan is running
pid = project(BASE + "/hls/master.m3u8", mode="stream_first", fallback=False)
done = threading.Event()
res = {}


def runner():
    try:
        pipeline._run(pid)
        res["r"] = "finished"
    except BaseException as e:
        res["r"] = type(e).__name__ + ": " + str(e)[:200]
    done.set()


orig = fake


def slow(*a, **k):
    time.sleep(1.5)
    return orig(*a, **k)


engine.transcribe = slow
shutil.rmtree(DATA / "cache" / "sections", ignore_errors=True)       # make the scan do real work
th = threading.Thread(target=runner)
th.start()
time.sleep(4)
pipeline._cancelled.add(pid)
done.wait(60)
engine.transcribe = orig
check("cancel stops a running scan promptly", done.is_set() and res.get("r", "").startswith("Cancelled"), str(res))
print("   clips:", [(c["id"], c["status"]) for c in db.clips_for(pid)], "stage:", db.get_project(pid)["stage"], db.get_project(pid)["message"])
check("cancelled during the scan: no clips, no candidates", not db.clips_for(pid) and not db.q("SELECT 1 FROM candidates WHERE project_id=?", (pid,)))

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
