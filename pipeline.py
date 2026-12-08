"""Background jobs: turn a source video into scored, rendered clips."""
import json
import queue
import shutil
import threading
import time
import traceback
from pathlib import Path

import db
import engine
import scoring

DATA = None
_q = queue.Queue()


def init(data_dir):
    global DATA
    DATA = Path(data_dir)
    (DATA / "projects").mkdir(parents=True, exist_ok=True)
    # anything that was mid-flight when the app closed can't resume
    for p in db.q("SELECT id FROM projects WHERE status NOT IN ('done','error')"):
        db.update("projects", p["id"], status="error", error="The app was closed while this was processing.",
                  message="Interrupted")
    threading.Thread(target=_worker, daemon=True).start()


def submit(fn, *args):
    _q.put((fn, args))


def _worker():
    while True:
        fn, args = _q.get()
        try:
            fn(*args)
        except Exception:
            traceback.print_exc()
        finally:
            _q.task_done()


def project_dir(pid):
    return DATA / "projects" / str(pid)


# ---------------------------------------------------------------- main job

def run_project(pid):
    try:
        _run(pid)
    except Exception as e:
        traceback.print_exc()
        db.update("projects", pid, status="error", error=str(e)[:600], message="Failed")


def _run(pid):
    p = db.get_project(pid)
    opts = json.loads(p["options"] or "{}")
    st = db.get_settings(p["user_id"])
    pdir = project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)

    def setp(status, prog, msg):
        db.update("projects", pid, status=status, progress=round(prog, 3), message=msg)

    # 1. get the video
    if p["kind"] == "url":
        setp("downloading", 0.01, "Downloading video…")
        src, info = engine.download(p["source"], pdir, lambda f, m: setp("downloading", 0.01 + 0.14 * f, m))
        db.update("projects", pid, title=info.get("title") or p["title"], src_path=str(src.relative_to(DATA)))
    else:
        src = DATA / p["src_path"]
    _, _, duration = engine.probe(src)
    db.update("projects", pid, duration=duration)
    try:
        engine.thumbnail(src, min(duration * 0.1, 30), pdir / "thumb.jpg")
        db.update("projects", pid, thumb=str((pdir / "thumb.jpg").relative_to(DATA)))
    except Exception:
        pass

    # 2. transcribe (optionally only a time range, so long VODs don't take hours)
    r0 = max(float(opts.get("range_start") or 0), 0.0)
    r1 = float(opts.get("range_end") or 0) or duration
    r1 = min(r1, duration)
    if r1 - r0 < 10:
        raise RuntimeError("The selected time range is too short to analyze.")
    tpath = pdir / "transcript.json"
    if tpath.exists():
        words = json.loads(tpath.read_text())
    else:
        setp("transcribing", 0.16, "Extracting audio…")
        wav = pdir / "audio.wav"
        engine.extract_audio(src, wav, r0, r1)
        words, _lang = engine.transcribe(
            wav, st.get("whisper_model") or None, opts.get("language") or None, offset=r0, total=r1 - r0,
            progress=lambda f, m: setp("transcribing", 0.18 + 0.47 * f, m))
        wav.unlink(missing_ok=True)
        tpath.write_text(json.dumps(words))
    if len(words) < 20:
        raise RuntimeError("Not enough speech was found in this video to make clips.")

    # 3. find + score moments
    setp("analyzing", 0.66, "Finding the best moments…")
    target = float(opts.get("target") or 30)
    cands = scoring.build_candidates(words, max(10.0, target * 0.6), target * 1.5)
    if not cands:
        raise RuntimeError("No usable moments were found. Try a longer clip length.")
    trends = scoring.get_trends(DATA, st.get("trends_geo") or "US")
    scoring.score_all(cands, target, scoring.trend_regex(trends))
    n = int(opts.get("count") or 8)
    llm_model = st.get("ollama_model")
    if llm_model and scoring.ollama_available("http://localhost:11434"):
        short = scoring.pick(cands, n * 3)
        setp("analyzing", 0.68, "Getting a second opinion from your local AI…")
        scoring.llm_refine(short, "http://localhost:11434", llm_model,
                           lambda f: setp("analyzing", 0.68 + 0.03 * f, "Getting a second opinion from your local AI…"))
        picks = scoring.pick(short, n)
    else:
        picks = scoring.pick(cands, n)
    picks.sort(key=lambda c: c["total"], reverse=True)

    # 4. create clip rows, then render
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    ids = []
    for i, c in enumerate(picks, 1):
        ids.append(db.x(
            "INSERT INTO clips(project_id, idx, t0, t1, title, score, subs, reasons, transcript, layout, "
            "captions, status, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, i, c["start"], c["end"], c["auto_title"], c["total"], json.dumps(c["subs"]),
             json.dumps(c["reasons"] + [("⚠ " + f) for f in c.get("flags", [])]), c["text"],
             opts.get("layout") or "crop", 1 if opts.get("captions", True) else 0, "queued", time.time())))
    for k, cid in enumerate(ids):
        setp("rendering", 0.72 + 0.27 * k / len(ids), f"Rendering clip {k + 1} of {len(ids)}…")
        render_clip_row(cid)
    setp("done", 1.0, f"{len(ids)} clips ready")


# ---------------------------------------------------------------- clip rendering

def render_clip_row(cid):
    c = db.get_clip(cid)
    p = db.get_project(c["project_id"])
    pdir = project_dir(p["id"])
    src = DATA / p["src_path"]
    db.update("clips", cid, status="rendering", error=None)
    try:
        words = []
        tp = pdir / "transcript.json"
        if tp.exists():
            words = [w for w in json.loads(tp.read_text()) if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1]
        cdir = pdir / "clips"
        cdir.mkdir(exist_ok=True)
        out = cdir / f"{cid}.mp4"
        engine.render_clip(src, c["t0"], c["t1"], words, out, c["layout"], bool(c["captions"]))
        thumb = cdir / f"{cid}.jpg"
        try:
            engine.thumbnail(out, (c["t1"] - c["t0"]) * 0.3, thumb)
        except Exception:
            pass
        db.update("clips", cid, status="ready", file=str(out.relative_to(DATA)),
                  thumb=str(thumb.relative_to(DATA)) if thumb.exists() else None, version=(c["version"] or 0) + 1)
    except Exception as e:
        traceback.print_exc()
        db.update("clips", cid, status="error", error=str(e)[:400])


def delete_project_files(pid):
    shutil.rmtree(project_dir(pid), ignore_errors=True)
