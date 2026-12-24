"""Wide previews: the footage around each clip waiting for review, so it can be trimmed by hand with an instant preview.

For every clip in the Review Queue, ClipForge keeps one small video of the clip plus 45 seconds either side (360p,
about 4-8 MB). The trim editor plays it straight away: moving the start or end just moves where it plays, nothing is
rendered until you approve. The whole stream is never downloaded, only that stretch.

It is deleted once the clip is decided (15 minutes after approving or rejecting, so an undo still works), or with the
clip. A clip trimmed later than that simply fetches its stretch again on demand.
Nothing is made for clips that were posted or deleted, or whose recording is gone (a live cut is cleared after 2 hours).
For uploaded videos and full downloads there is nothing to make: the trim editor plays the original file.
"""
import json
import queue
import threading
import time
import traceback
from pathlib import Path

import db
import engine

DATA = None
PAD = 45.0
HEIGHT = 360
KEEP_AFTER_DECISION = 15 * 60
_q = queue.Queue()
_pending = set()
_plock = threading.Lock()
_started = False
RETRY = 3600                  # a preview that couldn't be made is tried again after this long, then twice as long each time...
RETRY_MAX = 24 * 3600         # ...up to once a day
_failed = {}                  # clip id -> (how often it failed, when to try again)


def init(data_dir):
    global DATA, _started
    DATA = Path(data_dir)
    if not _started:
        _started = True
        threading.Thread(target=_worker, daemon=True).start()
        threading.Thread(target=_backfill_loop, daemon=True).start()


def _j(s):
    try:
        return json.loads(s) if s else None
    except Exception:
        return None


def info(c):
    """-> {"file", "t0", "t1"} when this clip's wide preview is on the Mac, else None."""
    w = _j(c.get("wide"))
    if w and w.get("file") and DATA and (DATA / w["file"]).exists():
        return w
    return None


def window(c, p):
    """The stretch of the recording a wide preview covers: the clip plus PAD either side, inside the analysed part."""
    a0 = p.get("a0") if p.get("a0") is not None else 0.0
    a1 = p.get("a1") if p.get("a1") is not None else (p.get("duration") or c["t1"] + PAD)
    return max(a0, c["t0"] - PAD), min(a1, c["t1"] + PAD)


def wanted(c):
    """Only clips still waiting for a decision, from stream-first projects (others play their original file)."""
    if not c or c.get("decision") or c.get("auto_posted") or c.get("let_go") or c.get("cleared") or c.get("status") not in ("ready", "queued", "rendering"):
        return False
    p = db.get_project(c["project_id"])
    if not p or p.get("src_path"):
        return False
    import footage
    return footage.is_stream_first(p)


def covers(c, p, w=None):
    w = w or info(c)
    if not w:
        return False
    lo, hi = window(c, p)
    return w["t0"] <= lo + 1.0 and w["t1"] >= hi - 1.0


def available(c, p):
    """The stretch around the clip is already on the Mac, or its recording is still there to get it from."""
    import footage
    import pipeline
    lo, hi = window(c, p)
    return pipeline._can_remake(p) or any(footage.have(p["id"], lo, hi, q) for q in ("final", "preview"))


def _note_failed(cid, now=None):
    n = _failed.get(cid, (0, 0))[0] + 1
    _failed[cid] = (n, (now or time.time()) + min(RETRY * 2 ** min(n - 1, 10), RETRY_MAX))


def submit(cid):
    with _plock:
        if cid in _pending:
            return
        _pending.add(cid)
    _q.put(cid)


def build(cid, force=False):
    """Make (or remake) the wide preview for one clip. -> info dict, or None when there is nothing to make."""
    c = db.get_clip(cid)
    if not c or (not force and not wanted(c)):
        return None
    p = db.get_project(c["project_id"])
    if not force and covers(c, p):
        return info(c)
    if not available(c, p):
        return None
    import footage
    lo, hi = window(c, p)
    try:
        src = footage.source_for(p["id"])
        quality = "preview" if src.fmt("preview") else "final"
    except Exception:
        quality = "final"
    if footage.have(p["id"], lo, hi, "final"):
        quality = "final"             # the clip's own footage is often already here: no download at all
    path, off = footage.ensure(p["id"], lo, hi, quality)
    out_dir = DATA / "projects" / str(p["id"]) / "clips"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{cid}_wide.mp4"
    tmp = out_dir / f"{cid}_wide.part.mp4"
    lo = max(lo, off)                 # the piece can start a little later than asked (a keyframe): label it truly
    start = lo - off
    engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", str(path), "-t", f"{hi - lo:.3f}",
                "-vf", f"scale=-2:{HEIGHT}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-g", "30",
                "-keyint_min", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-ac", "2",
                "-movflags", "+faststart", str(tmp)])
    if not tmp.exists() or tmp.stat().st_size < 1000:
        raise RuntimeError("The wide preview came out empty.")
    tmp.replace(out)
    real = engine.probe(out)[2] or (hi - lo)
    w = {"file": str(out.relative_to(DATA)), "t0": round(lo, 3), "t1": round(lo + real, 3), "bytes": out.stat().st_size,
         "made": time.time()}
    db.update("clips", cid, wide=json.dumps(w))
    return w


def _hold():
    try:
        import pipeline
        return pipeline.REDO_HOLD.is_set()
    except Exception:
        return False


def _worker():
    while True:
        cid = _q.get()
        try:
            while _hold():               # the Review Queue redo (new hooks, reframing) goes first
                time.sleep(30)
            build(cid)
            _failed.pop(cid, None)
        except Exception as e:
            _note_failed(cid)
            print(f"wide preview of clip {cid} not made: {str(e)[:300]}", flush=True)
        finally:
            with _plock:
                _pending.discard(cid)
            _q.task_done()


def backfill(now=None):
    """Queue a wide preview for every clip waiting for review that doesn't have one yet (newest first)."""
    now = now or time.time()
    n = 0
    for c in db.q("SELECT c.* FROM clips c JOIN projects p ON p.id=c.project_id WHERE c.decision IS NULL "
                  "AND c.auto_posted IS NULL AND c.let_go IS NULL AND c.cleared IS NULL "
                  "AND c.status='ready' AND p.src_path IS NULL ORDER BY c.id DESC LIMIT 300"):
        p = db.get_project(c["project_id"])
        if _failed.get(c["id"], (0, 0))[1] > now:
            continue
        if not covers(c, p) and wanted(c) and available(c, p):
            submit(c["id"])
            n += 1
    return n


def _backfill_loop():
    time.sleep(120)
    while True:
        try:
            if not _hold():
                backfill()
        except Exception:
            traceback.print_exc()
        time.sleep(600)


def drop(c):
    """Delete a clip's wide preview. -> bytes freed"""
    w = _j(c.get("wide"))
    if not w or not w.get("file"):
        return 0
    f = DATA / w["file"]
    freed = 0
    try:
        freed = f.stat().st_size
    except OSError:
        pass
    f.unlink(missing_ok=True)
    db.update("clips", c["id"], wide=None)
    return freed


def tidy(now=None):
    """Wide previews of decided clips go 15 minutes after the decision. -> (count, bytes)"""
    now = now or time.time()
    n, freed = 0, 0
    for c in db.q("SELECT id, wide, decision, decided FROM clips WHERE wide IS NOT NULL AND decision IS NOT NULL"):
        if (c["decided"] or 0) < now - KEEP_AFTER_DECISION:
            freed += drop(c)
            n += 1
    return n, freed
