"""Background jobs: turn a source video into scored, rendered 9:16 clips."""
import itertools
import json
import queue
import re
import shutil
import tempfile
import threading
import time
import traceback
from pathlib import Path

import db
import captions
import censor
import engine
import clip_profiles
import cutpoints
import editstyle
import judge
import localai
import rules
import scoring

DATA = None
_q = queue.PriorityQueue()
_seq = itertools.count()


def init(data_dir):
    global DATA
    DATA = Path(data_dir)
    (DATA / "projects").mkdir(parents=True, exist_ok=True)
    rules.init(DATA)
    # cancelled before the app closed: finish throwing it away (and mark its stream skipped) instead of retrying it
    for p in db.q("SELECT id FROM projects WHERE status='cancelling'"):
        try:
            _discard(p["id"])
        except Exception:
            traceback.print_exc()
    _resume_interrupted()
    import footage
    footage.init(DATA)
    # several recordings can be worked on at once (stream-first projects share the speech and render limits);
    # the older full-download path still runs one at a time
    n = 2
    try:
        first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
        if first:
            import orchestrator
            n = orchestrator.config(db.get_settings(first["id"]))["project_workers"]
    except Exception:
        traceback.print_exc()
    _requeue_renders()       # before the workers start, or they would pick up a whole recording first
    for _ in range(n):
        threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_worker, args=(True,), daemon=True, name="urgent-worker").start()
    REDO_HOLD.set()          # creators aren't checked until the Review Queue redo below has finished
    threading.Thread(target=_startup_jobs, daemon=True).start()


MAX_RESUMES = 5         # a recording that was being worked on at this many closes may be what is closing the app


def _resume_interrupted():
    """Recordings that were waiting or being worked on when the app closed (every update restarts it) go back in line by
    themselves. It isn't a failed try, so it doesn't use up a stream's retries. Returns the project ids put back."""
    import monitor
    back = []
    for p in db.q("SELECT * FROM projects WHERE status NOT IN ('done','error') ORDER BY id"):
        try:
            n = db.q("SELECT COUNT(*) AS n FROM clips WHERE project_id=?", (p["id"],), one=True)["n"]
            if n:            # its clips were already picked: only their videos are left, and _requeue_renders makes those
                db.update("projects", p["id"], status="done", progress=1.0, message=f"{n} clips ready", error=None)
                continue
            stream = db.q("SELECT s.*, c.found_by FROM streams s LEFT JOIN creators c ON c.id=s.creator_id "
                          "WHERE s.project_id=? ORDER BY s.id LIMIT 1", (p["id"],), one=True)
            tries = (p["resumes"] or 0) + (1 if p["progress"] else 0)
            gone = p["live_session"] and not Path(p["source"]).exists()        # a live cut whose file was cleared away
            if gone or tries > MAX_RESUMES or (stream and monitor.too_old(stream, db.get_settings(p["user_id"]))):
                db.update("projects", p["id"], status="error", error="The app was closed while this was processing.",
                          message="Interrupted")
                continue
            db.update("projects", p["id"], status="queued", progress=0, error=None, resumes=tries,
                      message="ClipForge restarted. Starting again by itself…")
            # the same order as when they were first queued: live cuts, then your picks, then automatic finds
            prio = 0 if p["live_session"] else 1 if not stream else 7 if stream["found_by"] == "rising" else 5
            submit(run_project, p["id"], prio=prio)
            back.append(p["id"])
        except Exception:
            traceback.print_exc()
    return back


def _requeue_renders():
    """Clips that were waiting to render, or rendering, when the app closed (an update restarts it) would stay
    "queued" for ever: the render line lives in memory. Put them back in line; a clip whose project didn't finish
    goes back to its last good video, or is marked failed if it never had one."""
    for c in db.q("SELECT c.id, c.file, p.status AS pstatus FROM clips c JOIN projects p ON p.id=c.project_id "
                  "WHERE c.status IN ('queued','rendering')"):
        try:
            if c["pstatus"] == "done":
                db.update("clips", c["id"], status="queued")
                submit(render_clip_row, c["id"], prio=0)
            elif c["file"]:
                db.update("clips", c["id"], status="ready")
            else:
                db.update("clips", c["id"], status="error", error="The app was closed before this clip was made.")
        except Exception:
            traceback.print_exc()


_cancelled = set()


def cancel(pid):
    """Stop a project that is downloading, transcribing or rendering. It is discarded once the running step stops."""
    _cancelled.add(pid)


def is_cancelled(pid):
    return pid in _cancelled


def _discard(pid):
    try:
        import monitor
        monitor.project_removed(pid)
    except Exception:
        traceback.print_exc()
    db.x("DELETE FROM feedback WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM clip_versions WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM publishes WHERE clip_id IN (SELECT id FROM clips WHERE project_id=?)", (pid,))
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    db.x("DELETE FROM candidates WHERE project_id=?", (pid,))
    db.x("DELETE FROM jobs WHERE project_id=?", (pid,))
    db.x("DELETE FROM projects WHERE id=?", (pid,))
    shutil.rmtree(project_dir(pid), ignore_errors=True)
    try:
        import footage
        footage.forget(pid)
    except Exception:
        pass
    _cancelled.discard(pid)


_active = set()                 # project ids queued or running, so a project is never analysed twice at once
_active_lock = threading.Lock()


def submit(fn, *args, prio=1):
    """Queue a job. Lower prio runs first: 0 re-renders, 1 things you started, 5 things found by the automatic scan.
    A project that is already queued or running is not queued again (a retry and an automatic retry can't both run)."""
    if fn is run_project and args:
        with _active_lock:
            if args[0] in _active:
                return False
            _active.add(args[0])
    _q.put((prio, next(_seq), fn, args))
    return True


_doing = {}                     # what each worker is on right now
_held = []                      # recordings put aside until a waiting update is installed (autoupdate.py)


def busy():
    return bool(_doing)


def _hold_back(job):
    """Put a recording aside while an update waits for the running work to finish. Moments caught live (prio 0) go on."""
    import autoupdate
    if job[2] is not run_project or job[0] == 0:
        return False
    with _active_lock:
        if not autoupdate.holding():
            return False
        _held.append(job)
    return True


def start_held():
    """No update is waiting any more: the recordings put aside go back in line, in their old order."""
    with _active_lock:
        back, _held[:] = _held[:], []
    for job in back:
        _q.put(job)


def _next_urgent():
    """The next prio 0 job (a moment caught live, a render something waits for), leaving everything else in line."""
    q = _q
    with q.not_empty:
        while not (q.queue and q.queue[0][0] == 0):
            q.not_empty.notify()           # woken for a job that isn't urgent: pass it on to an ordinary worker
            q.not_empty.wait(5)
        return q._get()


def _worker(urgent=False):
    """urgent: only does prio 0 jobs. Without it a live moment waited 20 to 150 minutes whenever long recordings kept every
    worker busy. Speech-to-text and rendering are still shared (orchestrator.Limits), so the Mac does no more at once."""
    import claudeplan
    while True:
        job = _next_urgent() if urgent else _q.get()
        if _hold_back(job):
            _q.task_done()
            continue
        _p, _n, fn, args = job
        _doing[threading.get_ident()] = fn.__name__
        claudeplan.urgent(False)
        try:
            fn(*args)
        except Exception:
            traceback.print_exc()
        finally:
            _doing.pop(threading.get_ident(), None)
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

def _save_energy(pdir, wav, r0):
    """Loudness over time (for finding shouting, screaming and sudden loud laughs). Best effort."""
    try:
        (pdir / "energy.json").write_text(json.dumps(engine.audio_energy(wav, r0)))
    except Exception:
        traceback.print_exc()


def _load_energy(pdir):
    try:
        return json.loads((pdir / "energy.json").read_text())
    except Exception:
        return None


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
    finally:
        with _active_lock:
            _active.discard(pid)
    _tell_monitor()


def _tell_monitor():
    try:
        import monitor
        monitor.reconcile()
    except Exception:
        traceback.print_exc()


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

        import orchestrator
        with orchestrator.Limits.asr:
            words, _lang = engine.transcribe(wav, st.get("whisper_model") or None, opts.get("language") or None,
                                             offset=r0, total=r1 - r0, progress=on_tr, english=engine.wants_english(st))
        _save_energy(pdir, wav, r0)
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
    """Stream-first when the recording allows it (and the settings allow it); otherwise the original full-download flow."""
    import orchestrator
    p = db.get_project(pid)
    st = db.get_settings(p["user_id"])
    cfg = orchestrator.config(st)
    pdir = project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    if p["kind"] == "url" and cfg["ingest_mode"] != "full_download" and _existing_source(pdir) is None:
        lock = threading.Lock()
        top = [0.0]

        def stop():
            return pid in _cancelled

        def setp(status, prog, msg):
            if stop():
                raise engine.Cancelled()
            with lock:
                top[0] = max(top[0], prog)
                db.update("projects", pid, status=status, progress=round(top[0], 3), message=msg)
        try:
            orchestrator.run_stream(pid, setp, stop)
            return
        except orchestrator.NotStreamable as e:
            err = e.err
            if cfg["ingest_mode"] == "auto" and cfg["allow_fallback"] and e.kind not in ("drm", "login", "live"):
                why = str(err)[:240]
                ing = json.loads(db.get_project(pid).get("ingest") or "{}")
                ing.update(mode="full_download", fallback={"reason": why, "kind": e.kind})
                db.update("projects", pid, ingest=json.dumps(ing), stage="download")
                setp("downloading", 0.02, "This recording can't be read part by part, so it is being downloaded in full…")
            else:
                raise RuntimeError(str(err) + ((" " + err.advice) if getattr(err, "advice", "") else "") +
                                   ("" if e.kind in ("drm", "login", "live") else
                                    " (The full-download fallback is switched off in Settings.)" if cfg["ingest_mode"] == "stream_first" or
                                    not cfg["allow_fallback"] else ""))
    if p["kind"] == "url":
        ing = json.loads(db.get_project(pid).get("ingest") or "{}")
        if not ing.get("mode"):
            ing["mode"] = "full_download"
            db.update("projects", pid, ingest=json.dumps(ing))
    with orchestrator.Limits.legacy:
        _run_legacy(pid)


def _run_legacy(pid):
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
            if info and (info.get("released") or info.get("uploader")):     # for grouping the Review Queue by video
                ing = json.loads(db.get_project(pid).get("ingest") or "{}")
                ing.update(released=info.get("released") or ing.get("released"),
                           uploader=info.get("uploader") or ing.get("uploader"))
                db.update("projects", pid, ingest=json.dumps(ing))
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

            import orchestrator
            with orchestrator.Limits.asr:
                words, _lang = engine.transcribe(wav, st.get("whisper_model") or None, opts.get("language") or None,
                                                 offset=r0, total=r1 - r0, progress=on_tr, english=engine.wants_english(st))
            _save_energy(pdir, wav, r0)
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
    picks = _pick_clips(pid, pdir, words, opts, st, r0, r1, setp)
    T["analyze"] = time.time() - t

    # 4. create clip rows, then render (each clip appears as soon as it is ready)
    db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    ids = _create_clips(pid, picks, opts, 0)
    t = time.time()
    _render_all(pid, ids, setp, t, 0.72, 0.27)
    T["render"] = time.time() - t
    T["total"] = time.time() - t_all
    db.update("projects", pid, timings=json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in T.items()}))
    setp("done", 1.0, f"{len(ids)} clips ready")


def score_pool(pid, words, energy, opts, st, r0, r1, exclude=()):
    """Every plausible moment, scored by the scoring engine: what is said, how loud it is, what the creator asked for.
    Shared by the original flow and by Stage 1 of the stream-first flow. -> (cands, timeline, brief, lo_len, hi_len)"""
    target = float(opts.get("target") or 30)
    brief = scoring.parse_brief(opts.get("brief") or "")
    prow = db.get_project(pid) or {}
    for k, lvl in (opts.get("priorities") or {}).items():       # priorities from the instruction profile
        if k in brief["style"] and str(lvl).isdigit():
            brief["style"][k] *= rules.PRIORITY_MULT.get(int(lvl), 1.0)
    import queuerules
    # a word that is often in clips you reject rules a moment out, which is too strict when one video is all there is
    brief = rules.apply_learning(brief, prow.get("user_id") or 0, prow.get("creator_id"),
                                 avoid=not queuerules.one_video(pid, st))
    ctx = rules.context_for_project(prow) if prow else {}
    # every clip profile looks at every moment; the one picked (video -> creator -> campaign) decides the score,
    # otherwise each moment's best fit does
    camp = ctx.get("campaign")
    pkey = clip_profiles.resolve(opts, ctx.get("creator"), camp)
    briefs = clip_profiles.briefs_for(brief, camp, clip_profiles.notes_for(prow.get("user_id") or 0))
    primary = pkey if pkey in briefs else None
    base_tl = scoring.build_timeline(words, energy, {}, t_end=r1, signals=clip_profiles.ALL_SIGNALS)
    if primary:
        brief = dict(briefs[primary], _by_profile=briefs)
        tl = scoring.derive_timeline(base_tl, brief["style"], brief.get("_signals"))
    else:
        brief = dict(briefs[clip_profiles.DEFAULT], profile_key=clip_profiles.AUTO, _by_profile=briefs)
        tl = clip_profiles.union_timeline(base_tl, briefs)
    lo, hi = clip_length_limits(opts, st)          # default 20–60 s, from Settings or the campaign
    # the minimum is a hard rule: a length picked for one video can make clips longer, never shorter than it
    lo_len, hi_len = lo, hi - 0.6                    # (the render adds a half-second tail)
    if opts.get("target") and not opts.get("max_len"):   # a length picked for this video
        hi_len = min(hi_len, max(lo_len + 5, target * 1.7))
    cands = scoring.build_candidates(words, lo_len, hi_len, tl)
    if not cands and (r1 - r0) < lo * 1.5:          # a video barely longer than one clip: let it be one shorter clip
        lo_len = max(8.0, min(lo_len, (r1 - r0) * 0.6))
        cands = scoring.build_candidates(words, lo_len, hi_len, tl)
    if exclude:
        cands = [c for c in cands if all(c["end"] + 2 <= a or c["start"] >= b + 2 for a, b in exclude)]
    if cands:
        trends = scoring.get_trends(DATA, st.get("trends_geo") or "US")
        try:          # keep a dated record of what was trending, and add the trends you entered yourself
            import intel
            intel.sync_google(prow.get("user_id") or 0, DATA, st.get("trends_geo") or "US")
            trends = sorted(set(trends) | set(intel.active_terms(prow.get("user_id") or 0)))
        except Exception:
            traceback.print_exc()
        clip_profiles.score_everywhere(cands, target, scoring.trend_regex(trends), base_tl, briefs, primary)
    return cands, tl, brief, lo_len, hi_len


def _pick_clips(pid, pdir, words, opts, st, r0, r1, setp, exclude=()):
    """Find the moments worth clipping. Uses what is said, how loud it is, and what the creator asked for."""
    target = float(opts.get("target") or 30)
    cands, tl, brief, lo_len, hi_len = score_pool(pid, words, _load_energy(pdir), opts, st, r0, r1, exclude)
    if not cands:
        raise RuntimeError("No usable moments were found. Try a longer clip length.")
    n = int(opts.get("count") or 0)          # 0 = Auto: only the clips that are clearly worth posting
    limit = n or scoring.auto_count(r1 - r0) * 2
    llm_host, llm_model = localai.pick(st, "text")
    if llm_host:
        short = scoring.pick(cands, min(limit * 2, 24))
        setp("analyzing", 0.68, "Getting a second opinion from your local AI…")
        scoring.llm_refine(short, llm_host, llm_model,
                           lambda f: setp("analyzing", 0.68 + 0.03 * f, "Getting a second opinion from your local AI…"),
                           brief.get("text") or opts.get("brief") or "", brief.get("profile_key"), brief.get("weights"),
                           briefs=brief.get("_by_profile"))
        picks = scoring.pick(short, limit)
    else:
        picks = scoring.pick(cands, limit)
    if not n:
        picks = scoring.auto_select(picks, r1 - r0)
    picks.sort(key=lambda c: c["total"], reverse=True)
    if not n:          # only the very best of each video, as for streams (Settings > Clip production)
        import queuerules
        cap = queuerules.limits(st, pid)[1]
        kept = []
        for c in picks:
            if not queuerules.over_cap(len(kept), c["total"], cap):
                kept.append(c)
        picks = kept
    return picks


def clip_length_limits(opts, st):
    """The shortest and longest clip wanted, in seconds. A campaign's limits win; otherwise Settings (default 20–60 s).
    0 means the campaign has no limit of its own (read as a real maximum, it kept those clips to 20-25 seconds)."""
    def num(v, d):
        try:
            return float(v) or d if v not in (None, "") else d
        except (TypeError, ValueError):
            return d
    lo = num(opts.get("min_len"), num(st.get("clip_min_sec"), 20.0))
    hi = num(opts.get("max_len"), num(st.get("clip_max_sec"), 60.0))
    if hi < lo + 5:
        hi = lo + 5
    return lo, hi


def _create_clips(pid, picks, opts, base_idx, gate=True):
    """Clip rows for the picked moments. With gate (always, unless you made the clip yourself from a rejected moment),
    a moment whose verdict after the final cut is under your quality bar is not made at all: that verdict is the score
    you see, so nothing under the bar reaches the Review Queue."""
    ids = []
    prow = db.get_project(pid) or {}
    uid = prow.get("user_id") or 0
    st = db.get_settings(uid)
    import queuerules
    bar = queuerules.limits(st, pid)[0] if gate else None
    ctx = rules.context_for_project(prow) if prow else {}
    pkey = clip_profiles.resolve(opts, ctx.get("creator"), ctx.get("campaign"))
    lo, hi = clip_length_limits(opts, st)
    try:
        import intel
        weights, wver = intel.active_weights(uid)
    except Exception:
        weights, wver = None, None
    want_style = opts.get("cap_style") or st.get("cap_style_default")
    try:
        cap_size = int(opts.get("cap_size") or st.get("cap_size_default") or 0) or None
    except (TypeError, ValueError):
        cap_size = None
    layout = opts.get("layout") if opts.get("layout") in engine.LAYOUTS else "auto"
    ai_host, ai_model = localai.pick(st, "writer")
    allw = None
    import trimlearn
    ask = cut_ask(st)
    kept = []
    import gambling
    import guidelines
    import triage
    no = gambling.why_stream(prow) if gate else None
    for c in picks:
        if gate:          # it can't be posted, so no time is spent making the clip
            bad = f"Gambling: {no}" if no else guidelines.reason({"id": 0, "project_id": pid, "transcript": c.get("text"), "t0": c["start"], "t1": c["end"]}, prow)
            if bad:
                if c.get("candidate_id"):
                    db.update("candidates", c["candidate_id"], status="rejected", reason=bad[:300])
                continue
        # where it starts and ends: a clean sentence start, and after the payoff on a finished sentence; the minimum
        # length is a hard rule (widened in whole sentences, never shipped short)
        if allw is None:
            allw = _transcript_of(pid) or list(c.get("words") or [])
        try:          # start and end where you usually trim them to (learned from your hand trims), then snapped below
            c, tnote = trimlearn.adjust_pick(c, uid, ctx.get("creator_id"), pkey, allw, 0.0, _source_end(prow, allw))
            if tnote:
                c = dict(c, reasons=list(c.get("reasons") or []) + [tnote])
        except Exception:
            traceback.print_exc()
        cut = None
        try:
            c, cut = _final_cut(c, lo, hi, allw, prow, ask)
        except Exception:
            traceback.print_exc()
            if c["end"] - c["start"] < lo - 0.3:
                c = _widened(c, lo, hi, allw, prow)
        try:
            jd = judge.evaluate_all(c, None if layout == "auto" else layout, int(lo), int(hi), weights, wver,
                                    primary=pkey, campaign=ctx.get("campaign"), creator_id=ctx.get("creator_id"))
        except Exception:
            traceback.print_exc()
            jd = None
        final = jd["total"] if jd else c["total"]
        if bar is not None and final is not None and final < bar:
            if c.get("candidate_id"):
                db.update("candidates", c["candidate_id"], status="rejected",
                          reason=f"Rated {final} after the final cut, under your quality bar ({bar})")
            continue
        q = (jd or {}).get("quality") or {}
        if bar is not None and q and q.get("pass") is False:
            # boring, confusing or no real payoff: a few excellent clips beat a queue full of average ones
            if c.get("candidate_id"):
                miss = ", ".join(x["label"].lower() for x in q.get("checks", []) if x.get("ok") is False)
                db.update("candidates", c["candidate_id"], status="rejected",
                          reason=f"Misses the quality standard: {miss}"[:300])
            continue
        kept.append((c, cut, jd, final))
    # a standout moment that is live right now may use the Claude requests kept for it
    import autopost
    import claudeplan
    import instant
    acfg = autopost.settings(st=st)
    claudeplan.urgent(any(instant.hot({"project_id": pid, "t1": c["end"]}, acfg, score=final) for c, _cut, _jd, final in kept))
    # misheard words are put right before anything is written from them: the captions, the hook, the title
    kept = _proofread_picks(pid, prow, ctx, st, kept, allw)
    import seeing
    goes = [bool(gate and triage.goes_anyway(pid, final, st, uid)) for *_, final in kept]
    looks = [None if g or not ai_host else seeing.coming(prow, k[0], st) for g, k in zip(goes, kept)]
    if not claude_ready({**(ctx or {}), "user_id": uid}):
        for k in filter(None, looks):     # the built-in AI looks at every clip first, so it doesn't swap models for each one
            k.text()
    for i, (c, cut, jd, final) in enumerate(kept, base_idx + 1):
        # the on-screen hook and the post caption are written together, by the local AI when there is one
        cap = clip_hook_and_caption(c["text"], c["auto_title"], ai_host, ai_model, jd, pkey, opts.get("brief"), ctx,
                                    claude=not goes[i - base_idx - 1], look=looks[i - base_idx - 1])
        cap["read"] = WORDS_READ
        cards = []
        if opts.get("cards", True) and cap.get("title"):
            cards = [{"text": cap["title"], "start": 0.3, "end": round(min(4.0, max(2.0, (c["end"] - c["start"]) * 0.3)), 1)}]
        title = cap["title"] if cap.get("writer") == "ai" else c["auto_title"]
        if jd is not None and cut:
            jd["cut"] = cut
        style = want_style if want_style in engine.CAPTION_STYLES else None
        if style is None:          # the look that suits the creator (streamer, podcast, IRL), else the judge's pick
            try:
                cat = edit_category(prow, ctx, pkey if pkey != "auto" else (jd or {}).get("best_fit"), c.get("text") or "")
            except Exception:
                traceback.print_exc()
                cat = None
            style = editstyle.recipe(cat)["caption"] if cat else ((jd or {}).get("caption_style") or "bold")
        ids.append(db.x(
            "INSERT INTO clips(project_id, idx, t0, t1, title, score, subs, reasons, transcript, layout, "
            "captions, status, created, cards, judge, cap_style, cap_size, dead_air) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, i, c["start"], c["end"], title, final, json.dumps(c["subs"]),
             json.dumps(c["reasons"] + [("⚠ " + f) for f in c.get("flags", [])]), c["text"],
             layout, 1 if opts.get("captions", True) else 0, "queued", time.time(), json.dumps(cards),
             json.dumps(jd) if jd else None, style, cap_size, 1 if opts.get("dead_air", True) else 0)))
        db.update("clips", ids[-1], cap=json.dumps(cap))
        if c.get("candidate_id"):
            db.update("clips", ids[-1], candidate_id=c["candidate_id"])
            db.update("candidates", c["candidate_id"], clip_id=ids[-1])
    return ids


def _proofread(pid, prow, ctx, st, spans, words):
    """The words of these stretches read again for misheard ones (see proofread.py) and saved in the project's
    transcript. -> (all the words, [[fix] per stretch], who read them)"""
    import proofread
    ingest = _json(prow.get("ingest"), {}) or {}
    try:
        second = json.loads((project_dir(pid) / "second.json").read_text())
    except (OSError, ValueError):
        second = None
    cat = edit_category(prow, ctx, ctx.get("clip_profile"))
    pctx = proofread.context(words, ctx.get("who"), ctx.get("source_title") or prow.get("title") or "",
                             ingest.get("chapters"), podcast=cat == "podcast")
    new, fixes, who = proofread.proofread(words, spans, pctx, claude_key_for(ctx), second)
    if new != words:
        (project_dir(pid) / "transcript.json").write_text(json.dumps(new))
    for f in (f for fx in fixes for f in fx):
        print(f"[clipforge] Misheard word fixed ({who}): \"{f['written']}\" -> \"{f['said']}\"")
    return new, fixes, who


def _proofread_picks(pid, prow, ctx, st, kept, allw):
    """Picked moments [(clip, cut, verdict, score)] with their misheard words put right. Never stops a clip being made."""
    if not kept or not allw:
        return kept
    try:
        import proofread
        new, fixes, _who = _proofread(pid, prow, ctx, st, [(c["start"], c["end"]) for c, *_ in kept], allw)
        out = []
        for (c, *rest), fx in zip(kept, fixes):
            ws = [w for w in new if w["s"] >= c["start"] - 0.05 and w["e"] <= c["end"] + 0.1]
            if ws:
                c = dict(c, words=ws, text=" ".join(w["w"] for w in ws), auto_title=proofread.fix_text(c["auto_title"], fx))
            out.append((c, *rest))
        return out
    except Exception:
        traceback.print_exc()
        return kept


WORDS_READ = 1             # a clip's cap["read"]: its words were read for mishearings. Bump to read waiting clips again


def _can_remake(p):
    """The recording is still there (or can be fetched again) to make a clip from."""
    if p.get("src_path"):
        return (DATA / p["src_path"]).exists()
    src = str(p.get("source") or "")
    return src.startswith(("http://", "https://")) or Path(src).exists()


def read_words(cid):
    """Before a waiting clip can post: read its words once for mishearings (clips made before proofreading existed).
    A wrong word means a new hook, caption and title from the right words, and a fresh render.
    -> "ok", "fixed" (being made again) or "stuck" (wrong, but the recording is gone)"""
    c = db.get_clip(cid)
    cap = _json(c.get("cap"), {}) or {}
    if (cap.get("read") or 0) >= WORDS_READ or c.get("mine"):
        return "ok"
    try:
        p = db.get_project(c["project_id"])
        st = db.get_settings(p["user_id"])
        ctx = rules.context_for_project(p)
        allw = _transcript_of(p["id"])
        if allw and ((_json(p.get("ingest"), {}) or {}).get("stage1") or {}).get("asr") == "captions" and _can_remake(p):
            _hear_clip(c, p, st, allw)
            allw = _transcript_of(p["id"])
        old = " ".join(w["w"] for w in allw if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1)
        new, fixes, _who = _proofread(p["id"], p, ctx, st, [(c["t0"], c["t1"])], allw) if allw else (allw, [[]], "")
        text = " ".join(w["w"] for w in new if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1)
        cap["read"] = WORDS_READ
        heard = [captions._norm(x).split() for x in (text, c.get("transcript") or "")]
        if not text or (heard[0] == heard[1] and text == old):
            db.update("clips", cid, cap=json.dumps(cap))
            return "ok"
        if not _can_remake(p):
            db.update("clips", cid, cap=json.dumps(cap))
            return "stuck"
        import proofread
        import seeing
        h, m = localai.pick(st, "writer")
        fresh = clip_hook_and_caption(text, proofread.fix_text(c["title"] or "", fixes[0]), h, m, _json(c.get("judge")), None, "", ctx,
                                      look=seeing.clip(c, st))
        if cap.get("attribution") and not fresh.get("attribution"):
            fresh["attribution"] = cap["attribution"]
        fresh.update(read=WORDS_READ, hooks=_hooks_label(fresh))
        upd = {"transcript": text, "cap": json.dumps(fresh), "autocheck": None, "status": "queued"}
        if fresh.get("writer") == "ai":
            upd["title"] = fresh["title"]
        cards = _json(c.get("cards"), []) or []
        if cards and fresh.get("title"):
            cards[0] = {**cards[0], "text": fresh["title"]}
            upd["cards"] = json.dumps(cards)
        snapshot_current(cid)
        db.update("clips", cid, **upd)
        submit(render_clip_row, cid, prio=3)
        return "fixed"
    except Exception:
        traceback.print_exc()
        return "ok"


def _hear_clip(c, p, st, allw):
    """Listen to a clip whose words are the platform's captions (made before picked moments were listened to)."""
    import footage
    import orchestrator
    import proofread
    a, b = max(0.0, c["t0"] - 3.0), c["t1"] + 3.0
    try:
        ctx = proofread.context(allw, rules.context_for_project(p).get("who"), p.get("title") or "",
                                (_json(p.get("ingest"), {}) or {}).get("chapters"))
        heard = [w for w in _listen_again(c, p, st, a, b, proofread.hints(allw, ctx, a, b)) if a <= w["s"] <= b]
        if orchestrator._captions_uploaded(footage.source_for(p["id"])):
            f = project_dir(p["id"]) / "second.json"
            have = json.loads(f.read_text()) if f.exists() else []
            f.write_text(json.dumps(proofread.splice(have, heard, a, b)))
            (project_dir(p["id"]) / "transcript.json").write_text(json.dumps(
                proofread.splice(allw, proofread.merge_heard(allw, heard, a, b), a - 0.05, b + 0.1)))
        elif len(heard) >= 0.5 * len(proofread.strip_marks([w for w in allw if a <= w["s"] <= b])):
            (project_dir(p["id"]) / "transcript.json").write_text(json.dumps(proofread.splice(allw, heard, a, b)))
    except Exception:
        traceback.print_exc()


def _source_end(prow, words):
    """Where the recording ends, as far as we know (its length, or just after the last word heard)."""
    ends = [w["e"] for w in (words or [])[-1:]]
    dur = prow.get("duration") or 0
    return float(dur) if dur else (ends[0] + 1.0 if ends else None)


def cut_ask(st):
    """The local AI, as finalize() wants it (prompt -> dict), or None to place cuts by the rules alone."""
    host, model = localai.pick(st, "writer")
    if not host:
        return None
    return lambda prompt: localai.ask(host, model, prompt, temperature=0.1, max_tokens=120, timeout=90)


def _final_cut(c, lo, hi, allw, prow, ask=None):
    """A picked moment moved to clean cut points (see cutpoints.py), with its transcript to match. -> (c, cut info)"""
    near = [w for w in allw if c["start"] - 60 <= w["s"] <= c["end"] + 60]
    res = cutpoints.finalize(c["start"], c["end"], near, lo, hi, c.get("peak_t"), 0.0, _source_end(prow, allw), ask)
    t0, t1 = res["start"], res["end"]
    ws = [w for w in allw if w["s"] >= t0 - 0.05 and w["e"] <= t1 + 0.1]
    c = dict(c, start=t0, end=t1, dur=t1 - t0)
    if ws:
        c["words"], c["text"] = ws, " ".join(w["w"] for w in ws)
    cut = {"v": CUT_VERSION, "setup_t": res["setup_t"], "payoff_t": res["payoff_t"], "by": res["by"], "notes": res["notes"][:4]}
    return c, cut


EDIT_KEY = "edit_version"
EDIT_VERSION = "1"         # bump when editing styles change: undecided Review Queue clips are restyled once


def edit_category(p, ctx=None, pkey=None, text=""):
    """streamer / podcast / irl / other for a project's clips (Settings can force one, or turn styles off: None)."""
    st = db.get_settings(p["user_id"]) if p.get("user_id") is not None else {}
    mode = st.get("edit_style") or "auto"
    if mode == "off":
        return None
    if mode in editstyle.RECIPES:
        return mode
    ctx = ctx if ctx is not None else rules.context_for_project(p)
    cr = ctx.get("creator") or {}
    try:
        niche = creator_niche(ctx.get("creator_id"), ctx.get("campaign"))
    except Exception:
        niche = None
    return editstyle.category(pkey, cr.get("handle") or cr.get("name") or "", p.get("title") or "", niche, text)


def edit_for(c, p, off=0.0):
    """The editing style for one clip's render: its recipe (with what was learned from your results), where its payoff
    is and who is in it, in the footage's seconds. None when editing styles are off."""
    ctx = rules.context_for_project(p)
    jd = _json(c.get("judge"), {}) or {}
    pkey = ctx.get("clip_profile") if ctx.get("clip_profile") not in (None, "auto") else jd.get("best_fit")
    cat = edit_category(p, ctx, pkey, c.get("transcript") or "")
    if cat is None:
        return None
    try:
        import stylelearn
        over = stylelearn.overrides(p["user_id"], cat)
    except Exception:
        traceback.print_exc()
        over = {}
    r = editstyle.recipe(cat, over)
    ppl = captions.people(ctx.get("who"), p.get("title") or "", c.get("transcript") or "")
    names = [x for x in dict.fromkeys([q.get("call") for q in ppl] + [q.get("name") for q in ppl]) if x]
    cut = jd.get("cut") or {}
    pay, pk = cut.get("payoff_t"), jd.get("peak_t")
    return {"recipe": r, "names": names, "payoff_t": (pay - off) if pay is not None else None,
            "peak_t": (pk - off) if pk is not None else None}


def payoff_protect(c):
    """The stretches of a clip that jump cuts must leave alone: from just before the payoff to the end, and the loud
    beat. Source seconds, from the clip's verdict."""
    jd = _json(c.get("judge"), {}) or {}
    cut = jd.get("cut") or {}
    out = []
    pay = cut.get("payoff_t")
    if pay is not None and c["t0"] <= pay <= c["t1"]:
        out.append((max(c["t0"], pay - 1.5), c["t1"] + 0.5))
    pk = jd.get("peak_t")
    if pk is not None and c["t0"] <= pk <= c["t1"]:
        out.append((max(c["t0"], pk - 1.5), min(c["t1"] + 0.5, pk + 1.5)))
    return out


def _widened(c, lo, hi, allw, prow):
    """A picked moment grown to the minimum length, with its transcript to match."""
    t0, t1 = scoring.widen_to_min(c["start"], c["end"], lo, [w for w in allw if c["start"] - 30 <= w["s"] <= c["end"] + 30],
                                  0.0, _source_end(prow, allw), hi)
    ws = [w for w in allw if w["s"] >= t0 - 0.05 and w["e"] <= t1 + 0.1]
    c = dict(c, start=t0, end=t1, dur=t1 - t0)
    if ws:
        c["words"], c["text"] = ws, " ".join(w["w"] for w in ws)
    return c


def clip_min_len(p, st=None):
    """The shortest a finished clip of this project may be: its campaign's minimum (as it is now) or Settings."""
    try:
        opts = json.loads(p.get("options") or "{}")
    except Exception:
        opts = {}
    st = st if st is not None else db.get_settings(p["user_id"])
    try:
        camp = (rules.context_for_project(p) or {}).get("campaign") or {}
        if camp.get("min_len"):
            opts = {**opts, "min_len": camp["min_len"]}
        if camp.get("max_len"):
            opts = {**opts, "max_len": camp["max_len"]}
    except Exception:
        traceback.print_exc()
    return clip_length_limits(opts, st)


LENGTH_FIX_KEY = "length_fix_done"
_length_fixed = set()          # clips the length fix or reframe changed: if their new render fails they go back to the old one


def fix_short_review_clips(render=True):
    """Once: every clip waiting in the Review Queue that is (or plays) shorter than its minimum length is widened to it.
    With render, each is re-rendered here (pauses put back where needed so the finished clip is long enough);
    without, the widened clips are only snapshotted and their ids returned, for a caller that renders them itself.
    A clip that can't be rendered at its new length goes back to the render it had."""
    ids = []
    rows = db.q("SELECT * FROM clips WHERE status='ready' AND decision IS NULL AND cleared IS NULL ORDER BY project_id")
    memo, stc = {}, {}
    for c in rows:
        try:
            p = db.get_project(c["project_id"])
            if not p:
                continue
            uid = p["user_id"]
            if uid not in stc:
                stc[uid] = db.get_settings(uid)
            lo, hi = clip_min_len(p, stc[uid])
            try:
                played = (json.loads(c.get("jumpcut") or "null") or {}).get("length")
            except Exception:
                played = None
            span_short = (c["t1"] - c["t0"]) < lo - 0.3
            cut_short = played is not None and played < lo - 0.3
            if not (span_short or cut_short):
                continue
            if c["project_id"] not in memo:
                memo.clear()
                memo[c["project_id"]] = _transcript_of(c["project_id"])
            allw = memo[c["project_id"]]
            snapshot_current(c["id"])
            if span_short:
                w = _widened({"start": c["t0"], "end": c["t1"], "text": c.get("transcript") or ""}, lo, hi, allw, p)
                db.update("clips", c["id"], t0=w["start"], t1=w["end"], transcript=w["text"])
            ids.append(c["id"])
            _length_fixed.add(c["id"])
        except Exception:
            traceback.print_exc()
    if render:
        for cid in ids:
            submit(render_clip_row, cid, prio=3)
    return ids


FRAMING_KEY = "framing_version"
FRAMING_VERSION = "4"      # bump when auto framing changes: Review Queue clips on auto are framed again
FRAMING_ONLY = {"3": "split"}   # a version that only changes one kind of framing redoes only clips framed that way


def restyle_review_clips():
    """Once per editing-style version: undecided Review Queue clips get the look that suits their creator (caption
    style, zooms, sound effects, highlighted words, speaker colours). Their old render stays in Versions. A caption
    style you chose in Settings is kept."""
    users = db.q("SELECT id FROM users")
    if not users or all(db.get_settings(u["id"]).get(EDIT_KEY) == EDIT_VERSION for u in users):
        return []
    rows = db.q("SELECT * FROM clips WHERE status IN ('ready','queued','rendering') AND decision IS NULL "
                "AND cleared IS NULL ORDER BY score DESC, id DESC")
    ids, stc = [], {}
    for c in rows:
        try:
            p = db.get_project(c["project_id"])
            if not p:
                continue
            uid = p["user_id"]
            if uid not in stc:
                stc[uid] = db.get_settings(uid)
            if stc[uid].get("edit_style") == "off":
                continue
            upd = {}
            if not stc[uid].get("cap_style_default"):
                ctx = rules.context_for_project(p)
                jd = _json(c.get("judge"), {}) or {}
                pkey = ctx.get("clip_profile") if ctx.get("clip_profile") not in (None, "auto") else jd.get("best_fit")
                cat = edit_category(p, ctx, pkey, c.get("transcript") or "")
                if cat:
                    upd["cap_style"] = editstyle.recipe(cat)["caption"]
            snapshot_current(c["id"])          # the old look stays in Versions
            _length_fixed.add(c["id"])         # if the new render fails, the clip keeps the one it had
            if upd:
                db.update("clips", c["id"], **upd)
            ids.append(c["id"])
        except Exception:
            traceback.print_exc()
    return ids


def reframe_review_clips():
    """Review Queue clips on auto framing, to be rendered again so the new picker frames them (once per version)."""
    users = db.q("SELECT id FROM users")
    if users and all(db.get_settings(u["id"]).get(FRAMING_KEY) == FRAMING_VERSION for u in users):
        return []
    rows = db.q("SELECT id, used FROM clips WHERE status IN ('ready','queued','rendering') AND decision IS NULL "
                "AND cleared IS NULL AND (layout IS NULL OR layout='auto') ORDER BY score DESC, id DESC")
    have = {str(db.get_settings(u["id"]).get(FRAMING_KEY) or "") for u in users}
    only = FRAMING_ONLY.get(FRAMING_VERSION)
    if only and have == {str(int(FRAMING_VERSION) - 1)}:      # the last version's redo already ran: just these
        rows = [r for r in rows if r.get("used") in (None, only)]
    ids = []
    for r in rows:
        try:
            snapshot_current(r["id"])      # the old framing stays in Versions
            _length_fixed.add(r["id"])     # if the new render fails, the clip keeps the one it had
            ids.append(r["id"])
        except Exception:
            traceback.print_exc()
    return ids


CUT_KEY = "cut_version"
CUT_VERSION = "2"          # bump when the way cut points are placed changes: Review Queue clips are re-cut once


def recut_review_clips():
    """Once per CUT_VERSION: every clip waiting in the Review Queue gets clean cut points (a sentence start, and an end
    after the payoff on a finished sentence; see cutpoints.py). Clips whose start or end moves get the new span, the
    transcript to match, and are snapshotted so the old cut stays in Versions. Nothing is rendered here: the ids go to
    the Review Queue redo, which writes their hook and caption again from the new transcript (the payoff is in it now)
    and renders each one once."""
    users = db.q("SELECT id FROM users")
    if not users or all(db.get_settings(u["id"]).get(CUT_KEY) == CUT_VERSION for u in users):
        return []
    rows = db.q("SELECT * FROM clips WHERE status IN ('ready','queued','rendering') AND decision IS NULL "
                "AND cleared IS NULL ORDER BY project_id, score DESC")
    ids, memo, stc = [], {}, {}
    for c in rows:
        try:
            p = db.get_project(c["project_id"])
            if not p:
                continue
            uid = p["user_id"]
            if uid not in stc:
                stc[uid] = (db.get_settings(uid), cut_ask(db.get_settings(uid)))
            st, ask = stc[uid]
            if c["project_id"] not in memo:
                memo.clear()
                memo[c["project_id"]] = _transcript_of(c["project_id"])
            allw = memo[c["project_id"]]
            if not allw:
                continue
            lo, hi = clip_min_len(p, st)
            jd = _json(c.get("judge"), {}) or {}
            if (jd.get("cut") or {}).get("v") == CUT_VERSION:
                continue                              # already cut this way when it was made
            if (jd.get("cut") or {}).get("v") and cutpoints.is_clean(
                    [w for w in allw if c["t0"] - 60 <= w["s"] <= c["t1"] + 60], c["t0"], c["t1"]):
                jd["cut"]["v"] = CUT_VERSION          # cut by an earlier version and still clean: leave it alone
                db.update("clips", c["id"], judge=json.dumps(jd))
                continue
            pk = jd.get("peak_t")
            nc, cut = _final_cut({"start": c["t0"], "end": c["t1"], "text": c.get("transcript") or "", "peak_t": pk},
                                 lo, hi, allw, p, ask)
            jd["cut"] = cut
            if abs(nc["start"] - c["t0"]) < 0.25 and abs(nc["end"] - c["t1"]) < 0.25:
                db.update("clips", c["id"], judge=json.dumps(jd))
                continue
            snapshot_current(c["id"])                 # the old cut stays in Versions
            upd = {"t0": nc["start"], "t1": nc["end"], "transcript": nc.get("text") or c.get("transcript"),
                   "judge": json.dumps(jd)}
            db.update("clips", c["id"], **upd)
            _length_fixed.add(c["id"])                # if the new render fails, the clip keeps the one it had
            ids.append(c["id"])
        except Exception:
            traceback.print_exc()
    for u in users:
        db.set_setting(u["id"], CUT_KEY, CUT_VERSION)
    print(f"[clipforge] Re-cut {len(ids)} Review Queue clips to end after the payoff")
    return ids


SPLIT_KEY = "split_words_fix"
SPLIT_VERSION = "1"        # bump to check the Review Queue for broken-up words again

_SHORT_OK = set("a i to of in on it is we he me my so no do go be up at an or if us by ok oh ah uh um hm ya yo ye "
                "na nah eh aw ow hi mm am as".split())


def looks_split(words):
    """True when a clip's words read like "W he re 's t he b ri de ?": Whisper's word pieces stored as words (some
    languages, see engine.join_pieces). Normal speech has few short non-words; broken-up text has lots."""
    ws = [str(w.get("w") if isinstance(w, dict) else w) for w in words or []]
    ws = [w for w in ws if w.strip()]
    if len(ws) < 6:
        return False
    odd = sum(1 for w in ws if (re.fullmatch(r"[A-Za-z]{1,2}", w) and w.lower() not in _SHORT_OK)
              or re.fullmatch(r"['’][a-z]{1,2}|[?!.,]+", w))
    return odd >= 3 and odd / len(ws) >= 0.2


def fix_split_word_clips():
    """Once per SPLIT_VERSION: clips waiting in the Review Queue whose words were stored in pieces get their speech
    transcribed again (now joined into whole words), their transcript replaced, and are handed to the Review Queue redo,
    which writes their hook and caption again and renders each one once. Returns the ids."""
    users = db.q("SELECT id FROM users")
    if not users or all(db.get_settings(u["id"]).get(SPLIT_KEY) == SPLIT_VERSION for u in users):
        return []
    rows = db.q("SELECT * FROM clips WHERE status IN ('ready','queued','rendering') AND decision IS NULL "
                "AND cleared IS NULL ORDER BY project_id")
    ids = []
    for c in rows:
        try:
            allw = _transcript_of(c["project_id"])
            inside = [w for w in allw if c["t0"] - 0.05 <= w["s"] <= c["t1"] + 0.1]
            if not looks_split(inside) and not looks_split((c.get("transcript") or "").split()):
                continue
            new = _retranscribe(c, allw)
            if new is None:
                continue
            snapshot_current(c["id"])
            _store_unsplit_text(c, new)
            _length_fixed.add(c["id"])                # if the new render fails, the clip keeps the one it had
            ids.append(c["id"])
        except Exception:
            traceback.print_exc()
    for u in users:
        db.set_setting(u["id"], SPLIT_KEY, SPLIT_VERSION)
    print(f"[clipforge] Re-transcribed {len(ids)} Review Queue clips whose words were broken up")
    return ids


def _store_unsplit_text(c, words):
    """Save a clip's transcript from its new whole words, and its title too if that was made of the broken pieces."""
    text = " ".join(w["w"] for w in words if c["t0"] - 0.05 <= w["s"] <= c["t1"] + 0.1)
    upd = {"transcript": text}
    if looks_split((c.get("title") or "").split() * 2):          # doubled: a short title is still judged by its share
        first = (captions._sentences(text) or [text])[0]
        upd["title"] = captions._words_trim(first, 10) or c.get("title")
    db.update("clips", c["id"], **upd)


def _retranscribe(c, allw):
    """Transcribe the clip (and a few seconds either side) again and put the new words into the project's
    transcript.json in place of the old ones: from the platform's captions where it has them (as the stream was read
    the first time), otherwise by listening. -> the project's new word list, or None if it couldn't be done."""
    pid = c["project_id"]
    p = db.get_project(pid)
    st = db.get_settings(p["user_id"])
    a, b = max(0.0, c["t0"] - 3.0), c["t1"] + 3.0
    got = _caption_words_again(pid, a, b)
    if got is None:
        got = _listen_again(c, p, st, a, b)
    if not got or looks_split([w for w in got if c["t0"] <= w["s"] <= c["t1"]]):
        return None
    new = sorted([w for w in allw if w["s"] < a or w["s"] > b] + got, key=lambda w: w["s"])
    (project_dir(pid) / "transcript.json").write_text(json.dumps(new))
    return new


def _caption_words_again(pid, a, b):
    """The platform's own captions (YouTube) for [a, b], read again with whole words. None if there are none."""
    import footage
    import source as srcmod
    try:
        src = footage.source_for(pid)
        caps = src.info.get("captions") or {}
        if not caps:
            return None
        lang = next((k for k in caps if k.startswith("en")), next(iter(caps)))
        r = src.http.get(caps[lang]["url"], timeout=30)
        r.raise_for_status()
        got = [w for w in srcmod.captions_to_words(r.json()) if a <= w["s"] <= b]
        return got or None
    except Exception:
        traceback.print_exc()
        return None


def _listen_again(c, p, st, a, b, hints=""):
    import footage
    pid = p["id"]
    src, off = footage.ensure(pid, a, b, "final")
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "clip.wav"
        engine.extract_audio(src, wav, max(0.0, a - off), b - off)
        opts = _json(p.get("options"), {}) or {}
        got, _lang = engine.transcribe(wav, st.get("whisper_model") or None, opts.get("language") or None,
                                       offset=max(0.0, a - off) + off, english=engine.wants_english(st), hints=hints)
    return got


def run_length_fix_once():
    """Startup: the one-time Review Queue length fix (remembered per user in Settings so it never repeats), and the
    reframe after an auto framing change. Both hand their clips to the hook refresh so each clip renders once."""
    users = db.q("SELECT id FROM users")
    done = bool(users) and all(db.get_settings(u["id"]).get(LENGTH_FIX_KEY) for u in users)
    hooks = globals().get("refresh_review_hooks")
    ids = [] if done else fix_short_review_clips(render=hooks is None)
    try:
        split = fix_split_word_clips()
    except Exception:
        traceback.print_exc()
        split = []
    if hooks is None:
        for cid in split:
            db.update("clips", cid, status="queued")
            submit(render_clip_row, cid, prio=3)
    try:
        reframe = reframe_review_clips()
    except Exception:
        traceback.print_exc()
        reframe = []
    try:
        recut = recut_review_clips()
    except Exception:
        traceback.print_exc()
        recut = []
    try:
        restyle = restyle_review_clips()
    except Exception:
        traceback.print_exc()
        restyle = []
    reframe = list(dict.fromkeys(reframe + [i for i in restyle if i not in recut]))
    ids = list(dict.fromkeys(list(ids) + split + reframe + recut))
    if hooks is None:
        for cid in recut:
            if cid not in reframe:
                db.update("clips", cid, status="queued")
                submit(render_clip_row, cid, prio=3)
    if hooks is None:
        for cid in reframe:
            db.update("clips", cid, status="queued")
            submit(render_clip_row, cid, prio=3)
    if hooks is not None:            # the hook refresh (once per hook version) renders these with the rest: one render each
        try:
            hooks(render_ids=ids)
        except Exception:
            traceback.print_exc()
    for u in users:
        db.set_setting(u["id"], LENGTH_FIX_KEY, "1")
        db.set_setting(u["id"], FRAMING_KEY, FRAMING_VERSION)
        db.set_setting(u["id"], EDIT_KEY, EDIT_VERSION)
    return ids


_niche_cache = {}


def creator_niche(creator_id, campaign=None):
    """The niche all of a creator's clips are clearly about (TJR -> trading), from every transcript of theirs plus their
    campaign's text. None when their clips are a mix. Cached for 10 minutes."""
    if not creator_id:
        return None
    hit = _niche_cache.get(creator_id)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    niche = None
    try:
        rows = db.q("SELECT c.transcript FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.creator_id=? "
                    "ORDER BY c.id DESC LIMIT 200", (creator_id,))
        text = " ".join(r["transcript"] or "" for r in rows)
        if campaign:
            text += " " + " ".join(str(campaign.get(k) or "") for k in ("name", "brief", "description", "notes")
                                   if isinstance(campaign, dict))
        niche = captions.niche_of_text(text)
    except Exception:
        traceback.print_exc()
    _niche_cache[creator_id] = (time.time(), niche)
    return niche


def claude_key_for(ctx):
    """How Claude is set to write hooks: claudeplan.PLAN (your Claude plan), an Anthropic API key, or '' when it isn't."""
    try:
        uid = (ctx or {}).get("user_id")
        if not uid:
            first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
            uid = first and first["id"]
        st = db.get_settings(uid) if uid else {}
        if st.get("claude_writer") == "off":
            return ""
        if st.get("claude_plan") == "on":
            import claudeplan
            return claudeplan.PLAN
        return (st.get("anthropic_api_key") or "").strip()
    except Exception:
        return ""


def claude_ready(ctx):
    """Claude is set up and can write right now (signed in, not paused, not at its daily share)."""
    import claudeplan
    import claudewriter
    key = claude_key_for(ctx)
    return bool(key) and (claudeplan if key == claudeplan.PLAN else claudewriter).usable()


def clip_hook_and_caption(text, title, host, model, jd=None, pkey=None, brief="", ctx=None, note="", claude=True, look=None):
    """The hook burned onto the clip and the post caption, from one read of the clip's transcript.
    look: what is seen in the clip (seeing.py). claude=False: the built-in AI writes it, for a clip that isn't worth one of the day's Claude requests."""
    style, key = "", None
    try:
        key = (jd or {}).get("picked") or (jd or {}).get("best_fit") or pkey
        if key and key != clip_profiles.AUTO:
            style = clip_profiles.name(key)
    except Exception:
        pass
    niche = creator_niche((ctx or {}).get("creator_id"), (ctx or {}).get("campaign"))
    try:
        cap = captions.generate(text or "", title or "", host, model, brief=str(brief or ""), style=style, profile_key=key,
                                creator_niche=niche, creator=(ctx or {}).get("who") or (ctx or {}).get("creator"),
                                source_title=(ctx or {}).get("source_title") or "", claude_key=claude_key_for(ctx) if claude else "", note=note, look=look)
    except Exception:
        traceback.print_exc()
        cap = captions.heuristic(text or "", title or "", profile_key=key, creator_niche=niche)
    return rules.apply_campaign_to_caps(cap, ctx or {})


def _render_all(pid, ids, setp, t, p0, span):
    for k, cid in enumerate(ids):
        msg = f"Rendering clip {k + 1} of {len(ids)}…"
        if k:
            msg += f" · about {fmt_dur((time.time() - t) / k * (len(ids) - k))} left"
        setp("rendering", p0 + span * k / len(ids), msg)
        render_clip_row(cid)
        write_captions(cid)
        import instant
        instant.soon(cid)


def run_refind(pid, new_opts):
    """'Find more with a new brief': re-scores the same transcript (seconds, no download) and adds clips that do not
    overlap the ones already there."""
    try:
        p = db.get_project(pid)
        pdir = project_dir(pid)
        tpath = pdir / "transcript.json"
        if pid in _cancelled:
            raise engine.Cancelled()
        import footage
        if not p["src_path"] and footage.is_stream_first(p):
            import orchestrator
            lk, top = threading.Lock(), [0.0]

            def setp2(status, prog, msg):
                if pid in _cancelled:
                    raise engine.Cancelled()
                with lk:
                    top[0] = max(top[0], prog)
                    db.update("projects", pid, status=status, progress=round(top[0], 3), message=msg)
            orchestrator.refind_stream(pid, new_opts, setp2, lambda: pid in _cancelled)
            return
        if not tpath.exists() or not p["src_path"]:
            raise RuntimeError("This project was made by an older version, so there is no saved transcript. Make it again to use this.")
        opts = {**json.loads(p["options"] or "{}"), **new_opts}
        db.update("projects", pid, options=json.dumps(opts))
        st = db.get_settings(p["user_id"])
        words = json.loads(tpath.read_text())
        r0, r1 = float(p["a0"] or 0), float(p["a1"] or p["duration"] or 0)
        lock = threading.Lock()

        def setp(status, prog, msg):
            if pid in _cancelled:
                raise engine.Cancelled()
            with lock:
                db.update("projects", pid, status=status, progress=prog, message=msg)
        setp("analyzing", 0.2, "Looking again with your notes…")
        have = [(c["t0"], c["t1"]) for c in db.clips_for(pid)]
        picks = _pick_clips(pid, pdir, words, opts, st, r0, r1, setp, exclude=have)
        if not picks:
            setp("done", 1.0, "No new clips found that don't overlap the ones you have.")
            return
        ids = _create_clips(pid, picks, opts, len(have))
        _render_all(pid, ids, setp, time.time(), 0.35, 0.6)
        setp("done", 1.0, f"{len(ids)} new clips added")
    except engine.Cancelled:
        _discard(pid)
    except Exception as e:
        traceback.print_exc()
        db.update("projects", pid, status="error", error=str(e)[:600], message="Failed")


# ---------------------------------------------------------------- clip rendering

KEEP_VERSIONS = 3       # each version is a whole video, so only the last few are kept


def _settings_of(c):
    return {"t0": c["t0"], "t1": c["t1"], "layout": c["layout"], "captions": c["captions"], "cards": c.get("cards"),
            "wm": c.get("wm"), "cap_pos": c.get("cap_pos"), "used": c.get("used"),
            "cap_style": c.get("cap_style"), "cap_size": c.get("cap_size"), "dead_air": c.get("dead_air"),
            "jumpcut": c.get("jumpcut"), "uncensored": c.get("uncensored"), "muted": not c.get("uncensored")}


def snapshot_current(cid):
    """Record the render a clip has right now as a version (once), before it is replaced."""
    c = db.get_clip(cid)
    if not c or not c["file"]:
        return
    if db.q("SELECT id FROM clip_versions WHERE clip_id=? AND file=?", (cid, c["file"]), one=True):
        return
    db.x("INSERT INTO clip_versions(clip_id, version, file, thumb, settings, created) VALUES(?,?,?,?,?,?)",
         (cid, c["version"] or 1, c["file"], c["thumb"], json.dumps(_settings_of(c)), time.time()))


def _prune_versions(cid):
    c = db.get_clip(cid)
    rows = db.q("SELECT * FROM clip_versions WHERE clip_id=? ORDER BY id DESC", (cid,))
    for r in rows[KEEP_VERSIONS:]:
        if r["file"] != c["file"]:
            for f in (r["file"], r["thumb"]):
                if f:
                    (DATA / f).unlink(missing_ok=True)
            db.x("DELETE FROM clip_versions WHERE id=?", (r["id"],))


def _unsplit_clip(c, allw):
    """A clip about to be rendered whose words are stored in pieces (made before the fix): transcribe it again, then
    write its hook and caption again from the whole words. -> (the project's words, the clip row)."""
    try:
        new = _retranscribe(c, allw)
        if new is None:
            return allw, c
        _store_unsplit_text(c, new)
        write_captions(c["id"], force=True)
        c = db.get_clip(c["id"])
        cap = _json(c.get("cap"), {}) or {}
        cards = _json(c.get("cards"), []) or []
        if cards and cap.get("title"):
            cards[0] = {**cards[0], "text": cap["title"]}
            db.update("clips", c["id"], cards=json.dumps(cards))
        return new, db.get_clip(c["id"])
    except Exception:
        traceback.print_exc()
        return allw, c


def render_clip_row(cid):
    snapshot_current(cid)
    c = db.get_clip(cid)
    prev_file = c.get("file") if c else None
    p = db.get_project(c["project_id"])
    pdir = project_dir(p["id"])
    db.update("clips", cid, status="rendering", error=None)
    try:
        off = 0.0
        if p["src_path"]:
            src = DATA / p["src_path"]
        else:       # stream-first: the footage for this clip (plus its context buffer) is fetched once and kept
            import footage
            import orchestrator
            cfg = orchestrator.config(db.get_settings(p["user_id"]))
            src, off = footage.ensure(p["id"], c["t0"] - cfg["ctx_before"], c["t1"] + cfg["ctx_after"], "final",
                                      cancel=lambda: p["id"] in _cancelled) \
                if not footage.have(p["id"], c["t0"] - 1.0, c["t1"] + 1.0) else \
                footage.ensure(p["id"], c["t0"] - 1.0, c["t1"] + 1.0, "final")      # already here: no new download
        words = []
        tp = pdir / "transcript.json"
        if tp.exists():
            allw = json.loads(tp.read_text())
            if looks_split([w for w in allw if c["t0"] - 0.05 <= w["s"] <= c["t1"] + 0.1]):
                allw, c = _unsplit_clip(c, allw)
            words = [{**w, "s": w["s"] - off, "e": w["e"] - off} for w in allw
                     if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1]
        if c["captions"]:          # each word at the moment it is said (the times from speech-to-text are only rough)
            import wordtimes
            words = wordtimes.refine(src, words, cancel=lambda: p["id"] in _cancelled)
        cdir = pdir / "clips"
        cdir.mkdir(exist_ok=True)
        top = db.q("SELECT MAX(version) AS v FROM clip_versions WHERE clip_id=?", (cid,), one=True)["v"] or 0
        ver = max(c["version"] or 0, top) + 1          # always a new number, even after going back to an older version
        out = cdir / f"{cid}_v{ver}.mp4"
        try:
            cards = json.loads(c.get("cards") or "[]")
        except Exception:
            cards = []
        wm = rules.watermark_spec(c, p)       # applied last, so changing it later only needs a re-render
        try:
            min_len = clip_min_len(p)[0]
        except Exception:
            traceback.print_exc()
            min_len = 0.0
        cut = {}
        try:
            import framing
            ctx = rules.context_for_project(p)       # a campaign's or creator's profile and name say "gaming" when the title doesn't
            hint = framing.hint_for(ctx.get("clip_profile"), p.get("title"),
                                    f'{p.get("creator_name") or ""} {ctx["who"].get("campaign_name") or ""}')
        except Exception:
            hint = None
        protect = [(a - off, b - off) for a, b in payoff_protect(c)]
        try:
            edit = edit_for(c, p, off)
        except Exception:
            traceback.print_exc()
            edit = None

        def do_render():
            cut.clear()
            return engine.render_clip(src, c["t0"] - off, c["t1"] - off, words, out, c["layout"], bool(c["captions"]),
                                      cancel=lambda: p["id"] in _cancelled, cards=cards, watermark=wm,
                                      cap_pct=c.get("cap_pos"), cap_style=c.get("cap_style") or "bold",
                                      cap_size=c.get("cap_size"), dead_air=bool(c.get("dead_air")), report=cut,
                                      min_len=min_len, hint=hint, protect=protect, edit=edit)
        used = do_render()
        qres = _quality_check(out, c, words, off)
        if qres and qres.get("fixable"):          # a technical fault (size, codec, length): one fresh render
            used = do_render()
            qres = _quality_check(out, c, words, off)
            if qres:
                qres["rerendered"] = True
        jumpcut = json.dumps({"cuts": cut["cuts"], "removed": cut["removed"], "length": cut["length"]}) if cut.get("cuts") else None
        w, h, _ = engine.probe(out)
        thumb = cdir / f"{cid}_v{ver}.jpg"
        try:
            engine.thumbnail(out, (cut.get("length") or (c["t1"] - c["t0"])) * 0.3, thumb)
        except Exception:
            pass
        db.update("clips", cid, status="ready", file=str(out.relative_to(DATA)), cleared=None, cleared_why=None, w=w, h=h, used=used,
                  thumb=str(thumb.relative_to(DATA)) if thumb.exists() else None, version=ver, uncensored=None,
                  qc=json.dumps(qres) if qres else None, jumpcut=jumpcut,
                  edit=json.dumps({**cut["edit"], "v": EDIT_VERSION}) if cut.get("edit") else None)
        try:          # the footage around it, small, so it can be trimmed by hand with an instant preview (in the background)
            import wideview
            if wideview.wanted(db.get_clip(cid)):
                wideview.submit(cid)
        except Exception:
            traceback.print_exc()
        c = db.get_clip(cid)
        db.x("INSERT INTO clip_versions(clip_id, version, file, thumb, settings, created) VALUES(?,?,?,?,?,?)",
             (cid, ver, c["file"], c["thumb"], json.dumps(_settings_of(c)), time.time()))
        _prune_versions(cid)
        try:          # trimmed since the verdict was made: judge the new cut
            span = (json.loads(c.get("judge") or "null") or {}).get("span")
            if c.get("judge") and span and (abs(span[0] - c["t0"]) > 0.05 or abs(span[1] - c["t1"]) > 0.05):
                jd = judge_row(c)
                db.update("clips", cid, judge=json.dumps(jd), score=jd["total"])
        except Exception:
            traceback.print_exc()
        run_checks(cid)
    except Exception as e:
        traceback.print_exc()
        db.update("clips", cid, status="error", error=str(e)[:400])
        if cid in _length_fixed and prev_file:      # a length fix that can't be rendered: keep the clip it had
            _length_fixed.discard(cid)
            v = db.q("SELECT id FROM clip_versions WHERE clip_id=? AND file=?", (cid, prev_file), one=True)
            if v:
                try:
                    revert_clip(cid, v["id"])
                except Exception:
                    traceback.print_exc()


def _quality_check(path, c, words, off):
    """Run the QC agent on a finished file. Never stops the render: a crash in QC is recorded as 'not checked'."""
    try:
        import qc
        clip = {**c, "t0": c["t0"] - off, "t1": c["t1"] - off}
        return qc.check(path, clip, words)
    except engine.Cancelled:
        raise
    except Exception as e:
        traceback.print_exc()
        return {"ok": None, "checks": [], "error": str(e)[:200]}


def revert_clip(cid, version_id):
    """Go back to an earlier render: the old file and the settings that made it. No re-render needed."""
    c = db.get_clip(cid)
    v = db.q("SELECT * FROM clip_versions WHERE id=? AND clip_id=?", (version_id, cid), one=True)
    if not v or not (DATA / v["file"]).exists():
        raise RuntimeError("That version's file is no longer there.")
    snapshot_current(cid)
    s = json.loads(v["settings"] or "{}")
    keep = {k: s[k] for k in ("t0", "t1", "layout", "captions", "cards", "wm", "cap_pos", "used", "cap_style", "cap_size",
                              "dead_air", "jumpcut") if k in s}
    if "dead_air" not in s:             # a render from before dead air removal existed: it has no cuts
        keep.update(dead_air=0, jumpcut=None)
    db.update("clips", cid, file=v["file"], thumb=v["thumb"], version=v["version"], status="ready", qc=None,
              uncensored=s["uncensored"] if s.get("muted") else 3 if "uncensored" in s and not s["uncensored"] else 1, **keep)
    if db.get_clip(cid).get("uncensored"):        # an older video may show a curse word
        _censor_clip(db.get_clip(cid), remake=False)
    try:
        w, h, _ = engine.probe(DATA / v["file"])
        db.update("clips", cid, w=w, h=h)
    except Exception:
        pass
    run_checks(cid)


def run_checks(cid):
    """Check the clip against its campaign rules. Records the result; the clip stays playable either way."""
    try:
        c = db.get_clip(cid)
        p = db.get_project(c["project_id"])
        qa, checks = rules.validate_clip(c, p)
        db.update("clips", cid, qa=qa, checks=json.dumps(checks))
    except Exception:
        traceback.print_exc()


def write_captions(cid, force=False):
    """Main caption, two alternatives, hashtags and an on-screen title for one clip (kept if already there)."""
    try:
        c = db.get_clip(cid)
        if not c or (c.get("cap") and not force):
            return
        p = db.get_project(c["project_id"])
        st = db.get_settings(p["user_id"])
        host, model = localai.pick(st, "writer")
        import seeing
        cap = clip_hook_and_caption(c["transcript"] or "", c["title"] or "", host, model, _json(c.get("judge")),
                                    None, "", rules.context_for_project(p), look=seeing.clip(c, st))
        db.update("clips", cid, cap=json.dumps(cap))
        run_checks(cid)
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
    db.x("DELETE FROM candidates WHERE project_id=?", (pid,))
    db.x("DELETE FROM jobs WHERE project_id=?", (pid,))
    shutil.rmtree(project_dir(pid), ignore_errors=True)
    try:
        import footage
        footage.forget(pid)
    except Exception:
        pass


def _json(v, default=None):
    try:
        return json.loads(v) if v else default
    except (TypeError, ValueError):
        return default


HOOKS_VERSION = "6"     # 6: a separate post title in the top clipping channels' style. 5: names of the streamer/guests, teasing the payoff, Claude when there is a key. Bump to rewrite the hooks and captions of clips still waiting in the Review Queue


# While clips already in the Review Queue are being redone (new hooks, captions, re-renders), ClipForge holds off
# checking creators and starting new streams, so the redo finishes first and nothing competes with it.
REDO_HOLD = threading.Event()
_redo_ids = set()


def _redo_submit(cid):
    _redo_ids.add(cid)
    submit(render_clip_row, cid, prio=0)


def _hooks_want(host, model, claude=False):
    """What a finished redo is recorded as: the hook version plus who wrote them (Claude, writer model, small model,
    rules)."""
    return HOOKS_VERSION + ":" + ("claude" if claude else "writer" if model == "writer" else "ai" if host else "rules")


def _best_hooks(want):
    """Hook records as good as `want` or better: Claude is the best there is, then the writer model."""
    best = {want, HOOKS_VERSION + ":claude"}
    if not want.endswith(":claude"):
        best.add(HOOKS_VERSION + ":writer")
    return best


def _hooks_done(c, want):
    """True if this clip already got hooks of this version from this writer (or a better one)."""
    got = str((_json(c.get("cap"), {}) or {}).get("hooks") or "")
    return got in _best_hooks(want)


def _hooks_label(cap):
    return HOOKS_VERSION + ":" + ("claude" if cap.get("model") == "claude" else "writer" if cap.get("model") == "writer"
                                  else "ai" if cap.get("writer") in ("ai", "mixed") else "rules")


def redo_status():
    """For the dashboard and checks: is the Review Queue redo still running, and how far along."""
    left = [i for i in list(_redo_ids) if (db.get_clip(i) or {}).get("status") in ("queued", "rendering")]
    return {"running": REDO_HOLD.is_set(), "renders_left": len(left), "renders_total": len(_redo_ids)}


def _release_redo_hold(max_wait=6 * 3600):
    """Keep the hold on until every re-render handed out by the redo has finished (or failed), then let go."""
    t0 = time.time()
    try:
        while _redo_ids and time.time() - t0 < max_wait:
            busy = db.q("SELECT COUNT(*) AS n FROM clips WHERE status IN ('queued','rendering') AND id IN (%s)"
                        % ",".join(str(i) for i in _redo_ids), one=True)["n"]
            if not busy:
                break
            time.sleep(10)
    finally:
        REDO_HOLD.clear()


def _shows_curse(c):
    """Does the clip's video have a curse word on it, in the hook card or the spoken-word captions?"""
    if any(censor.found(x.get("text")) for x in _json(c.get("cards"), []) or []):
        return True
    if not c.get("captions"):
        return False
    tp = project_dir(c["project_id"]) / "transcript.json"
    if not tp.exists():
        return censor.found(c.get("transcript"))
    return any(censor.found(w["w"]) for w in json.loads(tp.read_text()) if c["t0"] - 0.05 <= w["s"] <= c["t1"] + 0.1)


def _clip_words(c):
    tp = project_dir(c["project_id"]) / "transcript.json"
    if not tp.exists():
        return [{"w": w, "s": c["t0"] or 0, "e": c["t1"] or 0} for w in (c.get("transcript") or "").split()]      # no times
    return [w for w in json.loads(tp.read_text()) if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1]


def says_slur(c):
    """Is there a word in this clip whose sound has to be cut?"""
    return bool(censor.mute(_clip_words(c)))


def _mute_file(c):
    """Cut the slurs from the sound of a finished clip, without rendering it again. Only for one without jump cuts: there
    the times in the file are known. -> done?"""
    path = DATA / (c.get("file") or "-")
    if (_json(c.get("jumpcut"), {}) or {}).get("cuts") or not path.is_file() or \
            not (project_dir(c["project_id"]) / "transcript.json").exists():
        return False
    quiet = censor.mute_filter(censor.mute(_clip_words(c)), max(0.0, c["t0"] - 0.2))
    tmp = path.with_name(path.stem + ".mute.mp4")
    try:
        engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", str(path), "-map", "0", "-c:v", "copy", "-af", quiet,
                    "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(tmp)])
        tmp.replace(path)
        return True
    except Exception:
        traceback.print_exc()
        tmp.unlink(missing_ok=True)
        return False


def _censor_clip(c, remake=True):
    """Star out the curse words, and mute the slurs, of a clip made before that was done by itself. -> True when its video
    is made again."""
    import footage
    shows = c.get("uncensored") != 3 and _shows_curse(c)
    bad = shows or (says_slur(c) and not _mute_file(c))
    upd = {k: json.dumps(censor.deep(_json(c.get(k), None))) for k in ("cap", "cards", "hook_spare") if c.get(k)}
    p = db.get_project(c["project_id"]) or {}
    posted = c.get("auto_posted") or db.q("SELECT 1 FROM publishes WHERE clip_id=? AND platform='youtube' AND status IN "
                                          "('queued','uploading','processing','retrying','done') LIMIT 1", (c["id"],), one=True)
    if posted and db.q("SELECT 1 FROM scheduled_posts WHERE clip_id=? AND status='waiting' LIMIT 1", (c["id"],), one=True):
        posted = None                 # it goes up once more, in place of its old post
    live = p.get("live_session") and not p.get("src_path")          # a live recording can't be fetched again
    again = bool(bad and remake and not posted and p.get("status") == "done" and (
        footage.have(p["id"], c["t0"] - 1.0, c["t1"] + 1.0) or (_can_remake(p) and not live)))
    upd.update(title=censor.text(c.get("title")), uncensored=None if not bad else 1 if again else 2)
    if again:
        snapshot_current(c["id"])
        upd["status"] = "queued"
    db.update("clips", c["id"], **upd)
    if again:
        submit(_render_censored, c["id"], prio=1)
    return again


def _render_censored(cid):
    before = (db.get_clip(cid) or {}).get("version") or 0
    try:
        _length_fixed.add(cid)              # a render that fails goes back to the video it had
        render_clip_row(cid)
        c = db.get_clip(cid)
        if c and (c.get("version") or 0) <= before:
            db.update("clips", cid, uncensored=2)
    finally:
        _length_fixed.discard(cid)


def censor_waiting():
    """The clips made before curse words were starred out or slurs were muted: their text is put right, and a video that shows one is made
    again. Until then none of them is posted by itself. -> the ids of the clips being made again"""
    import triage
    for u in db.q("SELECT id FROM users"):          # clips that are about to be deleted as too old aren't made again first
        day = db.get_settings(u["id"]).get("clear_before")
        if day:
            triage.clear_old(u["id"], day)
    out = []
    for r in db.q("SELECT id FROM clips WHERE uncensored IN (1,3) AND status='ready' ORDER BY id DESC"):
        try:
            if _censor_clip(db.get_clip(r["id"])):
                out.append(r["id"])
        except Exception:
            traceback.print_exc()
    return out


def _startup_jobs():
    try:
        censor_waiting()
    except Exception:
        traceback.print_exc()
    try:
        audit_clips()
        backfill_judge()
        backfill_captions()
        try:      # the stronger model for hooks: downloaded by itself the first time, and the redo waits for it
            localai.ensure_writer(wait=True, timeout=45 * 60)
        except Exception:
            traceback.print_exc()
        if "run_length_fix_once" in globals():
            run_length_fix_once()           # it calls refresh_review_hooks with the clips it lengthened
        else:
            refresh_review_hooks()
    except Exception:
        traceback.print_exc()
    _release_redo_hold()
    try:
        look_again()
    except Exception:
        traceback.print_exc()


LOOKS = 12              # looking again takes up to an hour and every update cuts it off: started this many times at most


def look_again():
    """The chosen videos of one-video campaigns that were clipped with a higher bar than now are gone through again,
    for the clips that were left out. What was already read from the recording is reused. Returns the project ids."""
    import footage
    import queuerules
    out = []
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        for pid in sorted(queuerules.video_projects(u["id"], st)):
            p = db.get_project(pid)
            had = ((_json(p.get("ingest"), {}) or {}).get("stage2") or {}).get("threshold")
            bar = queuerules.limits(st, pid)[0]
            opts = _json(p.get("options"), {}) or {}
            seen = opts.get("looked_again") or {}
            if seen.get("bar") != bar:
                seen = {}
            tries = seen.get("tries", 0)
            # begun but cut off before its clips were picked: the bar is already noted then, so that alone says nothing.
            # (one that finished before this was kept track of says so in its message)
            cut_off = tries and not seen.get("done") and "new clips" not in (p.get("message") or "").lower()
            if p["status"] != "done" or had is None or seen.get("done") or not (had > bar or cut_off) or tries >= LOOKS \
                    or not footage.is_stream_first(p):
                continue
            opts["looked_again"] = {"bar": bar, "tries": tries + 1}
            db.update("projects", pid, options=json.dumps(opts), status="analyzing", progress=0.1, error=None,
                      message="Looking for more clips for the campaign…")
            submit(run_refind, pid, {}, prio=1)
            out.append(pid)
    return out


def looked(pid):
    """The second look at a campaign's video has picked its clips (or found none), so it isn't needed again."""
    opts = _json((db.get_project(pid) or {}).get("options"), {}) or {}
    if opts.get("looked_again"):
        opts["looked_again"]["done"] = True
        db.update("projects", pid, options=json.dumps(opts))


def refresh_review_hooks(render_ids=()):
    """Clips still waiting in the Review Queue get a new on-screen hook and caption (and are re-rendered, since the hook
    is burned into the video) whenever the way hooks are written changes. Done once per version; if the AI isn't
    downloaded yet it is done with the rules now and again once the AI is there.
    render_ids: clips another startup fix-up changed (e.g. new start/end) and left for this to render, so each clip
    is rendered once, with its new hook."""
    import triage
    render_ids = {int(i) for i in (render_ids or ())}
    try:
        first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
        if not first:
            for cid in render_ids:
                _redo_submit(cid)
            return
        st = db.get_settings(first["id"])
        host, model = localai.pick(st, "writer")
        want = _hooks_want(host, model, claude_ready({"user_id": first["id"]}))
        have = str(st.get("hooks_version") or "")
        if have in _best_hooks(want):
            for cid in render_ids:          # hooks are up to date: just render what was handed over
                write_captions(cid, force=True)
                c = db.get_clip(cid)
                if c and c.get("cards"):
                    cap = _json(c.get("cap"), {}) or {}
                    cards = _json(c["cards"], []) or []
                    if cards and cap.get("title"):
                        cards[0] = {**cards[0], "text": cap["title"]}
                        db.update("clips", cid, cards=json.dumps(cards))
                db.update("clips", cid, status="queued")
                _redo_submit(cid)
            return
        # best first, like the Review Queue, so the clips at the top change first. Clips left half-done when the app
        # was closed (status queued/rendering) are included; ones already redone are only re-rendered if needed.
        rows = db.q("SELECT * FROM clips WHERE (status IN ('ready','queued','rendering') AND decision IS NULL "
                    "AND cleared IS NULL) OR id IN (%s) ORDER BY score DESC, id DESC"
                    % ",".join(str(i) for i in render_ids or [0]))
        all_done = True
        for c in rows:
            try:
                p = db.get_project(c["project_id"])
                if not p:
                    continue
                if c["id"] not in render_ids and (c.get("mine") or _hooks_done(c, want)):      # mine: you wrote or chose its hook
                    if c["status"] != "ready":          # its new hook was written but the render was cut short
                        db.update("clips", c["id"], status="queued")
                        _redo_submit(c["id"])
                    continue
                ctx = rules.context_for_project(p)
                ust = db.get_settings(p["user_id"])
                h, m = localai.pick(ust, "writer")
                goes = triage.goes_anyway(c["project_id"], c.get("score"), ust, p["user_id"])
                if goes and c["id"] not in render_ids and c["status"] == "ready":
                    continue                # triage.py is about to delete it, so a new hook is wasted
                if want.endswith(":claude") and c["id"] not in render_ids and c["status"] == "ready" \
                        and _hooks_done(c, _hooks_want(h, m)) and not claude_ready(ctx):
                    all_done = False        # Claude has stopped for now: no point remaking it with the same writer as before
                    continue
                old = _json(c.get("cap"), {}) or {}
                import seeing
                cap = clip_hook_and_caption(c["transcript"] or "", c["title"] or "", h, m, _json(c.get("judge")),
                                            None, "", ctx, claude=not goes, look=seeing.clip(c, ust))
                if old.get("attribution") and not cap.get("attribution"):
                    cap["attribution"] = old["attribution"]
                cap["hooks"] = _hooks_label(cap)
                if cap["hooks"] not in _best_hooks(want):
                    all_done = False
                upd = {"cap": json.dumps(cap)}
                if cap.get("writer") == "ai":
                    upd["title"] = cap["title"]
                cards = _json(c.get("cards"), []) or []
                if cards and cap.get("title") and cards[0].get("text") != cap["title"]:
                    cards[0] = {**cards[0], "text": cap["title"]}
                    upd["cards"] = json.dumps(cards)
                if "cards" in upd or c["id"] in render_ids or c["status"] != "ready":
                    if c["id"] not in render_ids and c["status"] == "ready":
                        snapshot_current(c["id"])
                    upd["status"] = "queued"
                db.update("clips", c["id"], **upd)
                if upd.get("status") == "queued":
                    _redo_submit(c["id"])
            except Exception:
                all_done = False
                traceback.print_exc()
        if all_done:      # otherwise the clips that missed out are tried again at the next start
            for u in db.q("SELECT id FROM users"):
                db.set_setting(u["id"], "hooks_version", want)
    except Exception:
        traceback.print_exc()


def backfill_captions():
    for c in db.q("SELECT id FROM clips WHERE status='ready' AND cap IS NULL"):
        write_captions(c["id"])


def judge_row(c, transcripts=None):
    """Viral Judge verdict for a clip saved before the judge existed (no word timings: uses the saved transcript)."""
    try:
        subs = json.loads(c.get("subs") or "{}")
        notes = json.loads(c.get("reasons") or "[]")
    except Exception:
        subs, notes = {}, []
    cand = {"start": c["t0"], "end": c["t1"], "text": c.get("transcript") or "", "subs": subs,
            "flags": [n[2:] for n in notes if str(n).startswith("⚠ ")]}
    if transcripts is not None:
        if c["project_id"] not in transcripts:
            transcripts.clear()                      # keep only one project's words in memory at a time
            transcripts[c["project_id"]] = _transcript_of(c["project_id"])
        allw = transcripts[c["project_id"]]
    else:
        allw = _transcript_of(c["project_id"])
    words = [w for w in allw if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1]
    if words:
        cand["words"] = words
    try:
        prev = json.loads(c.get("judge") or "null") or {}
    except Exception:
        prev = {}
    if prev.get("peak_t") is not None and c["t0"] <= prev["peak_t"] <= c["t1"]:
        cand["peak_t"] = prev["peak_t"]
    cand["total"] = prev.get("finder_score", c.get("score"))      # the clip finder's own score, kept for comparison
    prow = db.get_project(c["project_id"]) or {}
    uid = prow.get("user_id") or 0
    try:
        import intel
        weights, wver = intel.active_weights(uid)
    except Exception:
        weights, wver = None, None
    lo, hi = clip_length_limits({}, db.get_settings(uid))
    ctx = rules.context_for_project(prow) if prow else {}
    jd = judge.evaluate_all(cand, c.get("layout") if c.get("layout") in ("crop", "blur", "split") else None,
                              int(lo), int(hi), weights, wver, primary=clip_profiles.for_project(prow) if prow else None,
                              campaign=ctx.get("campaign"), creator_id=ctx.get("creator_id"))
    if prev.get("cut") and isinstance(jd, dict):      # where the set-up and payoff are: kept for the jump cuts
        jd["cut"] = prev["cut"]
    return jd


def _transcript_of(pid):
    try:
        return json.loads((project_dir(pid) / "transcript.json").read_text())
    except Exception:
        return []


def backfill_judge():
    """Judge clips that have no verdict yet, and clips judged before every clip profile looked at each clip."""
    memo = {}
    for c in db.q("SELECT * FROM clips WHERE (judge IS NULL OR judge NOT LIKE '%\"fits\"%') "
                  "AND status IN ('ready','queued','rendering') ORDER BY project_id"):
        try:
            jd = judge_row(c, memo)
            db.update("clips", c["id"], judge=json.dumps(jd), score=jd["total"])
        except Exception:
            traceback.print_exc()
