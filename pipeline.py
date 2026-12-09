"""Background jobs: turn a source video into scored, rendered 9:16 clips."""
import json
import queue
import shutil
import threading
import time
import traceback
from pathlib import Path

import db
import captions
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
    threading.Thread(target=lambda: (audit_clips(), backfill_captions()), daemon=True).start()


_cancelled = set()


def cancel(pid):
    """Stop a project that is downloading, transcribing or rendering. It is discarded once the running step stops."""
    _cancelled.add(pid)


def is_cancelled(pid):
    return pid in _cancelled


def _discard(pid):
    db.x("DELETE FROM publishes WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    db.x("DELETE FROM projects WHERE id=?", (pid,))
    shutil.rmtree(project_dir(pid), ignore_errors=True)
    _cancelled.discard(pid)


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


def fmt_dur(sec):
    sec = max(0, int(round(sec)))
    if sec < 60:
        return f"{sec} sec"
    if sec < 3600:
        return f"{round(sec / 60)} min"
    return f"{sec // 3600} h {round(sec % 3600 / 60)} min"


def with_eta(text, frac, began):
    """'Transcribing… 34%' -> 'Transcribing… 34% · about 6 min left' once there's enough to go on."""
    el = time.time() - began
    if frac >= 0.03 and el >= 20:
        return f"{text} · about {fmt_dur(el * (1 - frac) / frac)} left"
    return text


# ---------------------------------------------------------------- main job

def auto_select(picks, seconds):
    """Auto clip count: keep the strong ones. About one clip per 5 minutes of video (3 to 12), and only those
    scoring close to the best one. Three genuinely good clips beat ten average ones."""
    if not picks:
        return picks
    picks = sorted(picks, key=lambda c: c["total"], reverse=True)
    cap = max(3, min(12, round(seconds / 300)))
    top = picks[0]["total"]
    keep = [c for c in picks if c["total"] >= max(45, top * 0.8)][:cap]
    return keep if len(keep) >= min(3, len(picks)) else picks[:min(3, len(picks))]


def run_project(pid):
    try:
        if pid in _cancelled:
            raise engine.Cancelled()
        _run(pid)
    except engine.Cancelled:
        _discard(pid)
    except Exception as e:
        traceback.print_exc()
        db.update("projects", pid, status="error", error=str(e)[:600], message="Failed")


def _existing_source(pdir):
    for f in sorted(pdir.glob("source.*"), key=lambda p: (p.suffix != ".mp4", -p.stat().st_size)):
        if f.suffix not in (".part", ".ytdl", ".json") and f.stat().st_size > 100_000:
            try:
                engine.probe(f)
                return f
            except Exception:
                pass
    return None


def _download_and_transcribe_together(p, info, pdir, r0, r_opt, st, opts, setp, T):
    """The video (big) downloads while the speech is transcribed from a tiny audio-only copy.
    Returns (video_path, video_info, words). words is None if the audio route failed (caller transcribes later)."""
    url = p["source"]
    dur = float(info["duration"])
    r1 = min(r_opt or dur, dur)
    state = {"dl": 0.0, "tr": 0.0, "trmsg": "Getting the audio…", "t_tr": None}
    box = {}

    def show():
        overall = 0.03 + 0.62 * (0.8 * state["tr"] + 0.2 * state["dl"])
        parts = [state["trmsg"]]
        if state["dl"] < 1.0:
            parts.append(f"video download {int(state['dl'] * 100)}%")
        setp("transcribing", overall, " · ".join(parts))

    def on_dl(f, _m=None):
        state["dl"] = max(state["dl"], min(f, 1.0))
        show()

    def video_job():
        t = time.time()
        try:
            box["src"], box["info"] = engine.download(url, pdir, on_dl)
        except BaseException as e:  # reported after the transcription step (also Cancel)
            box["err"] = e
        finally:
            box["t"] = time.time() - t
            state["dl"] = 1.0

    th = threading.Thread(target=video_job, daemon=True)
    th.start()
    words = None
    try:
        audio = engine.download_audio(url, pdir, lambda f, m: None)
        wav = pdir / "audio.wav"
        engine.extract_audio(audio, wav, r0, r1, cancel=lambda: p['id'] in _cancelled)
        audio.unlink(missing_ok=True)
        state["t_tr"] = time.time()

        def on_tr(f, m):
            state["tr"] = f
            state["trmsg"] = with_eta(m, f, state["t_tr"])
            show()

        words, _lang = engine.transcribe(wav, st.get("whisper_model") or None, opts.get("language") or None,
                                         offset=r0, total=r1 - r0, progress=on_tr)
        wav.unlink(missing_ok=True)
        T["transcribe"] = time.time() - state["t_tr"]
    except Exception:
        traceback.print_exc()   # not fatal: we transcribe from the downloaded video instead
        words = None
    except engine.Cancelled:
        th.join()
        raise
    th.join()
    if "err" in box:
        raise box["err"]
    T["download"] = box.get("t", 0)
    T["overlapped"] = words is not None
    return box["src"], box["info"], words


def _run(pid):
    p = db.get_project(pid)
    opts = json.loads(p["options"] or "{}")
    st = db.get_settings(p["user_id"])
    pdir = project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    T = {}
    t_all = time.time()
    lock = threading.Lock()
    top = [0.0]

    def stop():
        return pid in _cancelled

    def setp(status, prog, msg):
        if stop():
            raise engine.Cancelled()
        with lock:      # progress only ever moves forward, even with two things running at once
            top[0] = max(top[0], prog)
            prog = top[0]
            db.update("projects", pid, status=status, progress=round(prog, 3), message=msg)

    r0 = max(float(opts.get("range_start") or 0), 0.0)
    r_opt = float(opts.get("range_end") or 0)
    tpath = pdir / "transcript.json"
    words = None

    # 1. get the video (and, for links, transcribe while it downloads)
    if p["kind"] == "url":
        src = _existing_source(pdir)          # "Try again" doesn't re-download
        if src is None:
            setp("downloading", 0.01, "Checking the link…")
            info = engine.probe_url(p["source"])
            if info and info.get("title"):
                db.update("projects", pid, title=info["title"])
            together = bool(info and info.get("audio_only") and info.get("duration") and not info.get("is_live")
                            and not tpath.exists())
            if together:
                src, vinfo, words = _download_and_transcribe_together(p, info, pdir, r0, r_opt, st, opts, setp, T)
            else:
                t = time.time()
                setp("downloading", 0.02, "Downloading video…")
                src, vinfo = engine.download(p["source"], pdir, lambda f, m: setp("downloading", 0.02 + 0.13 * f, m))
                T["download"] = time.time() - t
            if vinfo.get("title"):
                db.update("projects", pid, title=vinfo["title"])
        db.update("projects", pid, src_path=str(src.relative_to(DATA)))
    else:
        src = DATA / p["src_path"]
    duration = engine.probe(src)[2]
    db.update("projects", pid, duration=duration)
    try:
        engine.thumbnail(src, min(duration * 0.1, 30), pdir / "thumb.jpg")
        db.update("projects", pid, thumb=str((pdir / "thumb.jpg").relative_to(DATA)))
    except Exception:
        pass

    # 2. transcribe (skipped if it already happened alongside the download, or on a retry)
    r1 = min(r_opt or duration, duration)
    if r1 - r0 < 10:
        raise RuntimeError("The selected time range is too short to analyze.")
    if words is None:
        if tpath.exists():
            words = json.loads(tpath.read_text())
        else:
            setp("transcribing", 0.16, "Extracting audio…")
            wav = pdir / "audio.wav"
            engine.extract_audio(src, wav, r0, r1, cancel=stop)
            began = time.time()

            def on_tr(f, m):
                setp("transcribing", 0.18 + 0.47 * f, with_eta(m, f, began))

            words, _lang = engine.transcribe(wav, st.get("whisper_model") or None, opts.get("language") or None,
                                             offset=r0, total=r1 - r0, progress=on_tr)
            wav.unlink(missing_ok=True)
            T["transcribe"] = time.time() - began
    tpath.write_text(json.dumps(words))
    db.update("projects", pid, a0=r0, a1=r1)
    for f in pdir.glob("audio_src.*"):
        f.unlink(missing_ok=True)
    if len(words) < 20:
        raise RuntimeError("Not enough speech was found in this video to make clips.")
    T["audio_seconds"] = round(r1 - r0)

    # 3. find + score moments
    t = time.time()
    setp("analyzing", 0.66, "Finding the best moments…")
    target = float(opts.get("target") or 30)
    cands = scoring.build_candidates(words, max(10.0, target * 0.6), target * 1.5)
    if not cands:
        raise RuntimeError("No usable moments were found. Try a longer clip length.")
    trends = scoring.get_trends(DATA, st.get("trends_geo") or "US")
    scoring.score_all(cands, target, scoring.trend_regex(trends))
    n = int(opts.get("count") or 0)          # 0 = Auto: only the clips that are clearly worth posting
    llm_model = st.get("ollama_model")
    if llm_model and scoring.ollama_available("http://localhost:11434"):
        short = scoring.pick(cands, n * 3)
        setp("analyzing", 0.68, "Getting a second opinion from your local AI…")
        scoring.llm_refine(short, "http://localhost:11434", llm_model,
                           lambda f: setp("analyzing", 0.68 + 0.03 * f, "Getting a second opinion from your local AI…"))
        picks = scoring.pick(short, n or 12)
    else:
        picks = scoring.pick(cands, n or 12)
    if not n:
        picks = auto_select(picks, r1 - r0)
    picks.sort(key=lambda c: c["total"], reverse=True)
    T["analyze"] = time.time() - t

    # 4. create clip rows, then render (each clip appears as soon as it is ready)
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    ids = []
    layout = opts.get("layout") if opts.get("layout") in engine.LAYOUTS else "auto"
    for i, c in enumerate(picks, 1):
        ids.append(db.x(
            "INSERT INTO clips(project_id, idx, t0, t1, title, score, subs, reasons, transcript, layout, "
            "captions, status, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, i, c["start"], c["end"], c["auto_title"], c["total"], json.dumps(c["subs"]),
             json.dumps(c["reasons"] + [("⚠ " + f) for f in c.get("flags", [])]), c["text"],
             layout, 1 if opts.get("captions", True) else 0, "queued", time.time())))
    t = time.time()
    for k, cid in enumerate(ids):
        msg = f"Rendering clip {k + 1} of {len(ids)}…"
        if k:
            msg += f" · about {fmt_dur((time.time() - t) / k * (len(ids) - k))} left"
        setp("rendering", 0.72 + 0.27 * k / len(ids), msg)
        render_clip_row(cid)
        write_captions(cid)
    T["render"] = time.time() - t
    T["total"] = time.time() - t_all
    db.update("projects", pid, timings=json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in T.items()}))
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
        used = engine.render_clip(src, c["t0"], c["t1"], words, out, c["layout"], bool(c["captions"]),
                                  cancel=lambda: p["id"] in _cancelled)
        w, h, _ = engine.probe(out)
        thumb = cdir / f"{cid}.jpg"
        try:
            engine.thumbnail(out, (c["t1"] - c["t0"]) * 0.3, thumb)
        except Exception:
            pass
        db.update("clips", cid, status="ready", file=str(out.relative_to(DATA)), w=w, h=h, used=used,
                  thumb=str(thumb.relative_to(DATA)) if thumb.exists() else None, version=(c["version"] or 0) + 1)
    except Exception as e:
        traceback.print_exc()
        db.update("clips", cid, status="error", error=str(e)[:400])


def write_captions(cid, force=False):
    """Main caption, two alternatives, hashtags and an on-screen title for one clip (kept if already there)."""
    try:
        c = db.get_clip(cid)
        if not c or (c.get("cap") and not force):
            return
        st = db.get_settings(db.get_project(c["project_id"])["user_id"])
        model = st.get("ollama_model")
        host = "http://localhost:11434" if model and scoring.ollama_available("http://localhost:11434") else None
        cap = captions.generate(c["transcript"] or "", c["title"] or "", host, model if host else None)
        db.update("clips", cid, cap=json.dumps(cap))
    except Exception:
        traceback.print_exc()


def audit_clips():
    """Older versions could produce non-vertical clips. Record every clip's real size, and re-render any that
    are not 9:16 so nothing in the library is the wrong shape."""
    for c in db.q("SELECT id, file, layout FROM clips WHERE status='ready' AND w IS NULL"):
        try:
            w, h, _ = engine.probe(DATA / c["file"])
        except Exception:
            db.update("clips", c["id"], w=0, h=0)
            continue
        db.update("clips", c["id"], w=w, h=h)
        if (w, h) != (engine.OUT_W, engine.OUT_H):
            db.update("clips", c["id"], layout="blur" if c["layout"] == "blur" else "crop", status="queued")
            submit(render_clip_row, c["id"])


def delete_project_files(pid):
    shutil.rmtree(project_dir(pid), ignore_errors=True)


def backfill_captions():
    for c in db.q("SELECT id FROM clips WHERE status='ready' AND cap IS NULL"):
        write_captions(c["id"])
