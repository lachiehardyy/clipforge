"""The central orchestrator for stream-first processing.

One recording goes through three stages:

    Stage 1  fast discovery scan   (stage1.py)   whole recording, small audio-only fetches, overlapping sections in parallel
    Stage 2  deep analysis         (stage2.py)   only the shortlist; four specialists share a case file (agents.py)
    Final    selective production  (footage.py)  fetch only the chosen footage, edit and render, save to the library

This module assigns the sections, keeps the shared limits (one speech-to-text at a time, one render at a time, a few fetches),
records every unit of work as a row in `jobs` (so the dashboard, retries and "what is happening" all read the same truth),
avoids duplicate work through the caches, decides what goes from one stage to the next, and falls back to the old
full-download method only when the person's settings allow it and the recording genuinely can't be read part by part.
"""
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import db
import engine
import footage
import localai
import scoring
import source as srcmod
import stage1
import stage2


class Limits:
    """Shared by every project that is running, so several streamers can be processed at once without the machine drowning."""
    asr = threading.Semaphore(1)          # speech-to-text already uses every core
    render = threading.Semaphore(1)       # so does the video encoder
    legacy = threading.Lock()             # the older full-download path stays one-at-a-time, exactly as before


class NotStreamable(Exception):
    """This recording can't be analysed part by part. `err` is a SourceError saying why (kind: drm, login, live, …)."""

    def __init__(self, err):
        super().__init__(str(err))
        self.err = err
        self.kind = getattr(err, "kind", "unsupported")


MODES = ("auto", "stream_first", "full_download")


def config(st):
    st = st or {}

    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, float(st.get(k) or d)))
        except (TypeError, ValueError):
            return d
    dm, dev = engine.default_model()
    mode = st.get("ingest_mode") if st.get("ingest_mode") in MODES else "auto"
    import queuerules
    import storage
    return storage.limit_workers({"ingest_mode": mode, "allow_fallback": st.get("allow_fallback", "0") == "1",
            "section_len": num("section_len", 600, 120, 1800), "section_overlap": num("section_overlap", 45, 10, 120),
            "section_workers": int(num("section_workers", 3, 1, 8)), "stage2_workers": int(num("stage2_workers", 2, 1, 4)),
            "frame_every": num("frame_every", 60, 0, 600),
            "stage1_model": st.get("stage1_model") or ("small" if dev == "cuda" else "tiny"),
            "stage2_model": st.get("stage2_model") or st.get("whisper_model") or dm,
            "quality_threshold": num("quality_threshold", queuerules.LOWEST, queuerules.LOWEST, 95),
            "max_per_stream": int(num("max_clips_per_stream", 3, 0, 40)), "ctx_before": num("ctx_before", 12, 0, 60),
            "ctx_after": num("ctx_after", 10, 0, 60), "visual": st.get("visual_check", "1") != "0",
            "vision_model": st.get("vision_model") or "", "max_height": int(num("max_height", 1080, 360, 2160)),
            "retries": 3, "retry_pause": 1.0, "pool": int(num("stage2_pool", 0, 0, 200)), "stage1_floor": 30,
            "project_workers": int(num("project_workers", 2, 1, 4))})


def _hms(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


class Run:
    """One project's stream-first run: its source, settings and the helpers every stage uses."""

    def __init__(self, pid, p, opts, st, cfg, data, cancel):
        self.pid, self.p, self.opts, self.st, self.cfg = pid, p, opts, st, cfg
        self.data = Path(data)
        self.pdir = self.data / "projects" / str(pid)
        self._cancel = cancel
        self.src = None
        self.words, self.energy, self.activity = [], None, []
        self.used_captions = False
        self._word_ctx = None
        self.captions_cache = {}
        self.better = []
        self.t_first = None
        self.t_start = time.time()
        self.events = []
        self._jl = threading.Lock()

    def cancelled(self):
        return bool(self._cancel())

    def log(self, msg):
        self.events.append((time.time(), msg))

    def job(self, kind, key, label, status, info=None, err=None, attempts=None):
        now = time.time()
        with self._jl:
            row = db.q("SELECT id, attempts, started FROM jobs WHERE project_id=? AND kind=? AND key=?",
                       (self.pid, kind, key), one=True)
            f = {"label": label, "status": status, "error": err}
            if info is not None:
                f["info"] = json.dumps(info)
            if attempts is not None:
                f["attempts"] = attempts
            if status == "running":
                f["started"] = now
                f["finished"] = None
                if self.t_first is None and kind == "section":
                    self.t_first = now - self.t_start
            if status in ("done", "cached", "failed"):
                f["finished"] = now
            if row:
                db.update("jobs", row["id"], **f)
            else:
                db.x("INSERT INTO jobs(project_id, kind, key, label, status, attempts, error, info, started, finished) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (self.pid, kind, key, label, status, attempts or 0, err, f.get("info"), f.get("started"), f.get("finished")))

    def transcribe(self, wav, offset, total, model, hints=""):
        with Limits.asr:
            if self.cancelled():
                raise engine.Cancelled()
            words, _lang = engine.transcribe(wav, model or None, self.opts.get("language") or None, offset=offset, total=total,
                                           english=engine.wants_english(self.st), hints=hints)
        return words

    def hints(self, a, b):
        """Names and game words the good speech model should expect around [a, b] (see proofread.hints)."""
        try:
            import proofread
            import rules
            if self._word_ctx is None:
                ctx = rules.context_for_project(self.p)
                self._word_ctx = proofread.context(self.words, ctx.get("who"), self.src.info.get("title") or self.p.get("title") or "",
                                                   self.src.info.get("chapters"))
            return proofread.hints(self.words, self._word_ctx, a, b)
        except Exception:
            traceback.print_exc()
            return ""

    def set_stage(self, stage):
        db.update("projects", self.pid, stage=stage)

    def ingest(self, **kw):
        cur = json.loads(db.get_project(self.pid).get("ingest") or "{}")
        cur.update(kw)
        db.update("projects", self.pid, ingest=json.dumps(cur))
        return cur


# ---------------------------------------------------------------- the run

def _verify(run, src):
    """Before committing to the stream-first path, really listen to a few seconds from the middle. A recording that only
    gave us a web page and some metadata is never treated as analysed."""
    import tempfile
    mid = max(0.0, min(src.duration * 0.5, max(0.0, src.duration - 12)))
    t = time.time()
    before = src.meter.total()
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "v.wav"
        got = src.audio_wav(mid, min(src.duration, mid + 8), wav, kind="probe", cancel=run.cancelled)
        n = engine._wav_seconds(wav)
    if n < min(6.0, src.duration * 0.5):
        raise NotStreamable(srcmod.SourceError(f"Only {n:.1f} s of audio could be read from the recording.", "unsupported",
                                               "Upload the file instead."))
    return {"at": round(mid, 1), "seconds": round(n, 1), "method": got.get("method"), "bytes": src.meter.total() - before,
            "took": round(time.time() - t, 2)}


def _creator_name(p):
    return p.get("creator_name") or (json.loads(p.get("ingest") or "{}").get("uploader")) or ""


def run_stream(pid, setp, cancel):
    """Full stream-first run for a new project. Raises NotStreamable when the recording can't be read part by part."""
    import pipeline
    p = db.get_project(pid)
    opts = json.loads(p["options"] or "{}")
    st = db.get_settings(p["user_id"])
    cfg = config(st)
    run = Run(pid, p, opts, st, cfg, pipeline.DATA, cancel)
    T = {}
    setp("downloading", 0.01, "Looking up the recording…")
    db.x("DELETE FROM jobs WHERE project_id=?", (pid,))
    db.x("DELETE FROM candidates WHERE project_id=?", (pid,))
    run.set_stage("probe")
    for attempt in range(3):
        try:
            src = srcmod.resolve(p["source"], cfg["max_height"])
            break
        except srcmod.SourceError as e:
            # a stalled or dropped look-up is worth another go; a refusal (DRM, sign-in, live, ...) is not
            if e.kind != "network" or attempt == 2:
                raise NotStreamable(e)
            setp("downloading", 0.01, "The site was slow to answer. Trying the look-up again…")
            for _ in range(10 * (attempt + 1)):
                if cancel():
                    raise engine.Cancelled()
                time.sleep(0.5)
    run.src = src
    if not src.duration:
        raise NotStreamable(srcmod.SourceError("The recording's length couldn't be found.", "unsupported"))
    setp("downloading", 0.02, "Checking that the video can be read part by part…")
    try:
        ver = _verify(run, src)
    except srcmod.SourceError as e:
        raise NotStreamable(e)
    footage.save_source(pid, src)
    full_mb = None
    if src.fmt("final") and src.fmt("final").get("tbr"):
        full_mb = round(src.duration * src.fmt("final")["tbr"] * 1000 / 8 / 1e6)
    run.ingest(mode="stream_first", platform=src.info.get("platform"), title=src.info.get("title"), uploader=src.info.get("uploader"),
               released=src.info.get("released"), chapters=src.info.get("chapters") or [],
               duration=src.duration, methods=src.describe(), label=srcmod.METHOD_LABEL.get(ver["method"]),
               verified=ver, full_download_estimate_mb=full_mb, cfg={k: cfg[k] for k in ("stage1_model", "stage2_model", "section_len",
                                                                                         "quality_threshold", "ctx_before", "ctx_after")},
               formats={k: ({"id": v["id"], "protocol": v["protocol"], "height": v.get("height")} if v else None)
                        for k, v in src.info["fmts"].items()}, fallback=None)
    if src.info.get("title") and not opts.get("live"):       # a live cut keeps its "Creator live, 21:04" title
        db.update("projects", pid, title=src.info["title"])
    db.update("projects", pid, duration=src.duration, creator_name=p.get("creator_name") or src.info.get("uploader"))
    try:        # card picture from one small piece of the recording
        if src.fmt("preview"):
            path, off = footage.ensure(pid, src.duration * 0.1, src.duration * 0.1 + 4, "preview", cancel=cancel)
            engine.thumbnail(path, src.duration * 0.1 - off + 1, run.pdir / "thumb.jpg")
            db.update("projects", pid, thumb=str((run.pdir / "thumb.jpg").relative_to(run.data)))
    except engine.Cancelled:
        raise
    except Exception:
        pass
    r0 = max(float(opts.get("range_start") or 0), 0.0)
    r1 = min(float(opts.get("range_end") or 0) or src.duration, src.duration)
    if r1 - r0 < 10:
        raise RuntimeError("The selected time range is too short to analyze.")
    _scan(run, r0, r1, setp, T)
    items = _decide(run, r0, r1, setp, T, exclude=())
    _produce(run, items, setp, T, base_idx=0)
    T["total"] = time.time() - run.t_start
    T["first_analysis"] = run.t_first
    T["bytes"] = src.meter.total()
    T["audio_seconds"] = round(r1 - r0)
    footage.persist_meter(pid)
    db.update("projects", pid, timings=json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in T.items()}))
    run.set_stage("done")
    n = db.q("SELECT COUNT(*) AS n FROM clips WHERE project_id=?", (pid,), one=True)["n"]
    if n:
        setp("done", 1.0, f"{n} clips ready")
    else:
        best = db.q("SELECT MAX(score) AS s FROM candidates WHERE project_id=?", (pid,), one=True)["s"]
        setp("done", 1.0, "No moment cleared the quality bar" + (f" (the best scored {best})" if best is not None else "") +
             ". You can lower the bar in Settings, or open the rejected moments and make one anyway.")


def _scan(run, r0, r1, setp, T):
    """Stage 1."""
    cfg, src, pid = run.cfg, run.src, run.pid
    t = time.time()
    run.set_stage("stage1")
    secs = stage1.plan_sections(r0, r1, cfg["section_len"], cfg["section_overlap"])
    run.sections = secs
    for s in secs:
        run.job("section", str(s["i"]), f"{_hms(s['a'])}–{_hms(s['b'])}", "queued")
    moments = [0]

    def on_section(i, r, done):
        if isinstance(r, dict):
            moments[0] += r.get("moments", 0)
        setp("transcribing", 0.04 + 0.40 * done / len(secs),
             f"Scanning the recording: {done} of {len(secs)} sections · {moments[0]} promising spots so far")
    try:
        results, errors = stage1.scan(run, secs, on_section)
    except srcmod.SourceError as e:          # DRM / sign-in discovered while reading a section: stop, don't work around it
        raise NotStreamable(e)
    if run.cancelled():
        raise engine.Cancelled()
    bad = len(errors)
    if bad and (bad == len(secs) or bad > 0.3 * len(secs)):
        first = next(iter(errors.values()))
        raise NotStreamable(first if isinstance(first, srcmod.SourceError) else srcmod.SourceError(
            f"{bad} of {len(secs)} sections of the recording could not be read ({first}).", "network",
            "Check your connection and press Try again (the sections that worked are kept), or allow the full-download fallback."))
    words, energy, activity, gaps = stage1.stitch(secs, results, r0, r1)
    run.words, run.energy, run.activity, run.gaps = words, energy, activity, gaps
    run.used_captions = bool(results) and all(r.get("asr") == "captions" for r in results.values())
    (run.pdir).mkdir(parents=True, exist_ok=True)
    (run.pdir / "transcript.json").write_text(json.dumps(words))
    (run.pdir / "energy.json").write_text(json.dumps(energy))
    db.update("projects", pid, a0=r0, a1=r1)
    T["scan"] = time.time() - t
    cached = sum(1 for r in results.values() if r.get("cached"))
    run.ingest(stage1={"sections": len(secs), "cached": cached, "failed": bad, "gaps": gaps, "asr": stage1_asr(results),
                       "frames": sum(len(r["activity"]) for r in results.values()), "seconds": round(T["scan"], 1)})
    if len(words) < 20:
        raise RuntimeError("Not enough speech was found in this video to make clips.")


def stage1_asr(results):
    kinds = sorted({r.get("asr") for r in results.values() if r.get("asr")})
    return ", ".join(kinds)


WIDE_POOL = 60             # moments looked at closely in a one-video campaign's video


def _wide(run):
    """Is this the chosen video of a one-video campaign? Then as many good moments as possible are wanted from it."""
    import queuerules
    return queuerules.one_video(run.pid, run.st)


def _decide(run, r0, r1, setp, T, exclude=()):
    """Stage 1 shortlist, then Stage 2. -> items [{"row","sel","decision"}]"""
    import pipeline
    cfg, src, pid, opts = run.cfg, run.src, run.pid, run.opts
    p = db.get_project(pid)
    t = time.time()
    setp("analyzing", 0.45, "Picking the promising moments…")
    cands, tl, brief, lo, hi = pipeline.score_pool(pid, run.words, run.energy, opts, run.st, r0, r1)
    exclude = list(exclude) + [tuple(r) for r in opts.get("skip_ranges") or []]    # parts already clipped while live
    if exclude:
        cands = [c for c in cands if all(c["end"] + 2 <= a or c["start"] >= b + 2 for a, b in exclude)]
    if not cands:
        raise RuntimeError("No usable moments were found. Try a longer clip length.")
    n = int(opts.get("count") or 0)
    pool = cfg["pool"] or int(max(12, min(80, scoring.auto_count(r1 - r0) * 3)))
    if n:
        pool = max(pool, n * 3)
    wide = _wide(run)
    if wide and not cfg["pool"]:
        pool = max(pool, WIDE_POOL)
    short = stage1.shortlist(cands, pool, run.sections, cfg["stage1_floor"])
    if not short:
        raise RuntimeError("No moment looked promising enough to examine. Try a different brief.")
    buf = {"before": 8.0, "after": 6.0}
    recs = stage1.to_records(short, tl, run.activity, src.info, _creator_name(p), buf)
    db.x("DELETE FROM candidates WHERE project_id=? AND clip_id IS NULL", (pid,))
    base = (db.q("SELECT MAX(idx) AS m FROM candidates WHERE project_id=?", (pid,), one=True)["m"] or 0)
    rows = []
    for k, r in enumerate(sorted(recs, key=lambda r: -r["initial"]), base + 1):
        cid = db.x("INSERT INTO candidates(project_id, idx, t0, t1, status, initial, subs, s1, reason, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (pid, k, r["start"], r["end"], "found", r["initial"], json.dumps(r["subs"]), json.dumps(r),
                    r["description"], time.time()))
        # the picture is only fetched for the strongest ones (the rest can't make the cut: the cap is applied after ranking)
        rows.append({"id": cid, "idx": k, "t0": r["start"], "t1": r["end"], "s1": r,
                     "look": (k - base) <= max(6, 2 * (n or scoring.auto_count(r1 - r0)))})
    run.ingest(stage1_candidates=len(rows))
    run.set_stage("stage2")
    # ---- Stage 2
    setp("analyzing", 0.47, f"Looking closely at {len(rows)} moments…")
    host, model = localai.pick(run.st, "text")
    vhost, vmodel = localai.pick(run.st, "vision")
    trends = scoring.get_trends(run.data, run.st.get("trends_geo") or "US")
    try:              # the trends you added yourself in Social Intelligence count here too
        import intel
        trends = sorted(set(trends) | set(intel.active_terms(p["user_id"])))
    except Exception:
        pass
    ctx = {"brief": brief, "target": float(opts.get("target") or 30), "trend_re": scoring.trend_regex(trends), "lo": lo, "hi": hi, "host": host,
        "model": model, "vision_host": vhost, "vision_model": vmodel}
    groups = stage2.build_groups(rows, cfg, r1)
    for r in rows:
        db.update("candidates", r["id"], status="reviewing")
    results = []
    done = [0]

    def work(g):
        out = stage2.analyse_group(run, g, ctx)
        done[0] += len(out)
        setp("analyzing", 0.47 + 0.15 * done[0] / len(rows), f"Reviewing moments: {done[0]} of {len(rows)} done")
        return out
    with ThreadPoolExecutor(cfg["stage2_workers"]) as ex:
        futs = [ex.submit(work, g) for g in groups]
        for f in futs:
            results.extend(f.result())
    items = []
    for row, board in results:
        sel = board.get("selector") or {}
        if not sel or "total" not in sel:
            db.update("candidates", row["id"], status="failed", reason="Deep analysis failed for this moment")
            continue
        items.append({"row": row, "sel": sel, "board": board})
    import queuerules
    bar, most = queuerules.limits(run.st, pid)       # a one-video campaign has easier ones
    cap = n or scoring.auto_count(r1 - r0) * (2 if wide else 1)
    if not n and most:
        cap = min(cap, most)                         # only the very best of each stream (Settings > Clip production)
    if wide and not n:
        cap = max(0, cap - len(exclude))             # looking again at a video: its clips so far count
    if opts.get("cap_left") is not None:
        cap = min(cap, int(opts["cap_left"]))        # what is left of this stream's limit after clipping it live
    stage2.select(items, bar, cap, relative=0 if n or wide else 10,
                  exceptional=not n and opts.get("cap_left") is None)
    for it in items:
        row, sel, board = it["row"], it["sel"], it["board"]
        status, why = it["decision"]
        s2 = {"agents": {k: ({kk: vv for kk, vv in v.items() if kk not in ("words", "rescored")} if v else None)
                         for k, v in board.items()},
              "criteria": sel["criteria"], "start": sel["start"], "end": sel["end"], "decision": status, "why": why,
              "how": next((g.get("how") for g in groups if row in g["rows"]), None)}
        db.update("candidates", row["id"], status=status, score=sel["total"], subs=json.dumps(sel["criteria"]),
                  s2=json.dumps(s2), reason=why, t0=sel["start"], t1=sel["end"])
    _merge_better_words(run, groups)
    _listen_to_picks(run, items, setp)
    T["deep"] = time.time() - t
    run.ingest(stage2={"reviewed": len(items), "accepted": sum(1 for i in items if i["decision"][0] == "accepted"),
                       "threshold": bar, "seconds": round(T["deep"], 1)})
    return items


LISTEN_PAD = 20.0          # seconds either side of a picked moment that are listened to again (its cut can still move)


def _listen_to_picks(run, items, setp):
    """A stream read from the platform's captions was never really listened to, and those captions get names wrong. The
    picked moments (only those: a few minutes of sound, not the whole stream) are heard with the good speech model.
    Automatic captions are replaced by it. Captions the creator uploaded stay, with what was heard kept beside them
    (second.json) for proofread.py to compare."""
    if not run.used_captions:
        return
    import proofread
    import tempfile
    picks = [i for i in items if i["decision"][0] == "accepted"]
    uploaded = _captions_uploaded(run.src)
    second = []
    for k, (a, b) in enumerate(footage.plan_windows([(i["sel"]["start"] - LISTEN_PAD, i["sel"]["end"] + LISTEN_PAD) for i in picks])):
        setp("analyzing", 0.62, f"Listening closely to the picked moments ({k + 1})…")
        try:
            a, b = max(0.0, a), min(b, run.src.duration or b)
            with tempfile.TemporaryDirectory() as td:
                wav = Path(td) / "p.wav"
                got = run.src.audio_wav(a, b, wav, kind="stage2_audio", cancel=run.cancelled)
                start = got.get("start", a)
                heard = [w for w in run.transcribe(wav, start, b - start, run.cfg["stage2_model"], run.hints(a, b)) if a <= w["s"] <= b]
        except engine.Cancelled:
            raise
        except Exception as e:
            print(f"[clipforge] Couldn't listen to {_hms(a)} again, so its captions stay as they were ({e})")
            continue
        if uploaded:
            second += heard
            run.words = proofread.splice(run.words, proofread.merge_heard(run.words, heard, a, b), a - 0.05, b + 0.1)
        elif len(heard) >= 0.5 * len(proofread.strip_marks([w for w in run.words if a <= w["s"] <= b])):
            run.words = proofread.splice(run.words, heard, a, b)
    try:
        old = json.loads((run.pdir / "second.json").read_text())
    except (OSError, ValueError):
        old = []
    if second:
        (run.pdir / "second.json").write_text(json.dumps(sorted(old + second, key=lambda w: w["s"])))
    (run.pdir / "transcript.json").write_text(json.dumps(run.words))


def _captions_uploaded(src):
    """True when the captions used were uploaded by the creator, not made by YouTube's own speech-to-text."""
    caps = src.info.get("captions") or {}
    lang = next((k for k in caps if k.startswith("en")), next(iter(caps), None))
    return bool(lang) and not caps[lang].get("auto")


def _merge_better_words(run, groups):
    """Words from the closer listening replace the scan's words for those stretches, so captions are made from the better text."""
    for g in groups:
        w = g.get("words")
        if w:
            run.words = [x for x in run.words if not (g["w0"] <= x["s"] <= g["w1"])] + w
    run.words.sort(key=lambda x: x["s"])
    (run.pdir / "transcript.json").write_text(json.dumps(run.words))


def _produce(run, items, setp, T, base_idx=0):
    """Final stage: only the accepted moments. Fetch just that footage, then render and save to the library."""
    import pipeline
    cfg, pid, opts = run.cfg, run.pid, run.opts
    accepted = sorted([i for i in items if i["decision"][0] == "accepted"], key=lambda i: -i["sel"]["total"])
    run.set_stage("final")
    if not accepted:
        return
    t = time.time()
    picks = []
    for it in accepted:
        s = it["sel"]
        picks.append({"start": s["start"], "end": s["end"], "auto_title": s.get("title") or "Untitled clip", "total": s["total"],
                      "subs": s["criteria"], "reasons": s.get("reasons") or [], "flags": s.get("flags") or [],
                      "text": s.get("text") or it["row"]["s1"]["transcript"], "peak_t": s.get("peak_t"),
                      "candidate_id": it["row"]["id"]})
    if not base_idx:
        db.x("DELETE FROM clips WHERE project_id=?", (pid,))
    ids = pipeline._create_clips(pid, picks, opts, base_idx)     # links each clip to its moment; drops any under the bar
    pipeline.looked(pid)            # closed from here on, the clips picked are still made at the next start
    if not ids:
        return
    produce_clips(run, ids, setp, 0.64, 0.34)
    T["render"] = time.time() - t


def produce_clips(run, ids, setp, p0, span):
    """Retrieve (merged windows, a couple at a time) and render the given clip rows."""
    import pipeline
    cfg, pid = run.cfg, run.pid
    clips = [db.get_clip(i) for i in ids]
    wins = footage.plan_windows([(c["t0"] - cfg["ctx_before"], c["t1"] + cfg["ctx_after"]) for c in clips])
    futs = {}
    ex = ThreadPoolExecutor(2)
    try:
        for a, b in wins:
            futs[(a, b)] = ex.submit(footage.ensure, pid, a, b, "final", run.cancelled)
        for k, cid in enumerate(ids):
            c = clips[k]
            win = next(w for w in wins if w[0] <= c["t0"] - cfg["ctx_before"] + 1e-6 and w[1] >= c["t1"] + cfg["ctx_after"] - 1e-6)
            setp("rendering", p0 + span * k / len(ids), f"Retrieving footage and rendering clip {k + 1} of {len(ids)}…")
            db.update("clips", cid, status="queued")
            try:
                futs[win].result()
            except engine.Cancelled:
                raise
            except Exception as e:
                db.update("clips", cid, status="error", error=("Couldn't retrieve this part of the recording: " + str(e))[:300])
                continue
            with Limits.render:
                pipeline.render_clip_row(cid)
            pipeline.write_captions(cid)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
        footage.persist_meter(pid)


def refind_stream(pid, new_opts, setp, cancel):
    """New brief on an existing stream-first project: the scan is read back from the section cache (no fetching), and only
    moments that don't overlap existing clips go through Stage 2 and production."""
    import pipeline
    p = db.get_project(pid)
    opts = {**json.loads(p["options"] or "{}"), **new_opts}
    db.update("projects", pid, options=json.dumps(opts))
    st = db.get_settings(p["user_id"])
    cfg = config(st)
    run = Run(pid, p, opts, st, cfg, pipeline.DATA, cancel)
    run.src = footage.source_for(pid)
    T = {}
    r0, r1 = float(p["a0"] or 0), float(p["a1"] or p["duration"] or run.src.duration)
    _scan(run, r0, r1, setp, T)
    # a one-video campaign's clip that was deleted for its score alone may be good enough now
    wide = _wide(run)
    have = [(c["t0"], c["t1"]) for c in db.clips_for(pid)
            if not (wide and c.get("let_go") and (c.get("let_go_why") or "").startswith("Rated "))]
    try:
        items = _decide(run, r0, r1, setp, T, exclude=have)
    except RuntimeError as e:
        pipeline.looked(pid)
        setp("done", 1.0, str(e))
        return 0
    n0 = len(db.clips_for(pid))
    _produce(run, items, setp, T, base_idx=n0)
    pipeline.looked(pid)
    run.set_stage("done")
    n = len(db.clips_for(pid)) - n0
    setp("done", 1.0, f"{n} new clips added" if n else "No new clips cleared the quality bar.")
    return n


def make_anyway(cid_candidate, user_id):
    """The person overrides the quality bar for one rejected moment. Creates the clip and renders it (no analysis repeated)."""
    import pipeline
    c = db.q("SELECT * FROM candidates WHERE id=?", (cid_candidate,), one=True)
    if not c or c.get("clip_id"):
        return None
    p = db.get_project(c["project_id"], user_id)
    if not p:
        return None
    s1 = json.loads(c["s1"] or "{}")
    s2 = json.loads(c["s2"] or "{}")
    opts = json.loads(p["options"] or "{}")
    crit = json.loads(c["subs"] or "{}")
    text = ""
    try:
        text = " ".join(w["w"] for w in json.loads((pipeline.project_dir(p["id"]) / "transcript.json").read_text())
                        if w["s"] >= c["t0"] - 0.05 and w["e"] <= c["t1"] + 0.1)
    except Exception:
        pass
    pick = {"start": c["t0"], "end": c["t1"], "auto_title": s1.get("title") or "Untitled clip", "total": c["score"] or c["initial"] or 0,
            "subs": crit or s1.get("subs") or {}, "reasons": ["Added by you (below the quality bar)"] + (s1.get("reasons") or []),
            "flags": [], "text": text or s1.get("transcript") or "", "peak_t": s1.get("peak_t")}
    base = db.q("SELECT COALESCE(MAX(idx),0) AS m FROM clips WHERE project_id=?", (p["id"],), one=True)["m"]
    ids = pipeline._create_clips(p["id"], [pick], opts, base, gate=False)     # you chose it: no quality bar
    db.update("clips", ids[0], candidate_id=c["id"], status="queued")
    db.update("candidates", c["id"], status="accepted", clip_id=ids[0], reason="Added by you")
    pipeline.submit(_produce_one, p["id"], ids[0])
    return ids[0]


def _produce_one(pid, clip_id):
    import pipeline
    p = db.get_project(pid)
    cfg = config(db.get_settings(p["user_id"]))
    c = db.get_clip(clip_id)
    try:
        footage.ensure(pid, c["t0"] - cfg["ctx_before"], c["t1"] + cfg["ctx_after"], "final", cancel=lambda: pid in pipeline._cancelled)
    except Exception as e:
        db.update("clips", clip_id, status="error", error=("Couldn't retrieve this part of the recording: " + str(e))[:300])
        return
    with Limits.render:
        pipeline.render_clip_row(clip_id)
    pipeline.write_captions(clip_id)
    import instant
    instant.soon(clip_id)


# ---------------------------------------------------------------- what the dashboard shows

def _j(s, d=None):
    try:
        return json.loads(s) if s else d
    except Exception:
        return d


def state(pid):
    """Everything the three stage panels show, read from the database (so it is always what really happened)."""
    p = db.get_project(pid)
    ing = _j(p.get("ingest"), {}) or {}
    jobs = db.q("SELECT * FROM jobs WHERE project_id=? ORDER BY id", (pid,))
    cands = db.q("SELECT * FROM candidates WHERE project_id=? ORDER BY COALESCE(score, initial) DESC", (pid,))
    clips = db.clips_for(pid)
    mode = ing.get("mode") or ("full_download" if p.get("src_path") else None)
    stage = p.get("stage") or ("done" if p["status"] == "done" else None)
    out = {"mode": mode, "stage": stage, "status": p["status"], "label": ing.get("label"), "platform": ing.get("platform") or p.get("platform"),
           "title": p["title"], "duration": p["duration"], "creator": p.get("creator_name"), "fallback": ing.get("fallback"),
           "verified": ing.get("verified"), "methods": ing.get("methods"), "cfg": ing.get("cfg"), "source": p["source"]}
    secs = [j for j in jobs if j["kind"] == "section"]
    sd = {"queued": 0, "running": 0, "retrying": 0, "done": 0, "cached": 0, "failed": 0}
    for j in secs:
        sd[j["status"]] = sd.get(j["status"], 0) + 1
    moments = 0
    cov = []
    for j in secs:
        inf = _j(j["info"], {}) or {}
        moments += inf.get("moments", 0) if j["status"] in ("done", "cached") else 0
        cov.append({"i": int(j["key"]), "label": j["label"], "status": j["status"], "moments": inf.get("moments"), "error": j["error"]})
    cov.sort(key=lambda x: x["i"])
    finished = sd["done"] + sd["cached"] + sd["failed"]
    s1i = ing.get("stage1") or {}
    out["stage1"] = {"sections_total": len(secs), "sections_done": sd["done"] + sd["cached"], "failed": sd["failed"], "cached": sd["cached"],
                     "running": sd["running"] + sd["retrying"], "progress": (finished / len(secs)) if secs else 0,
                     "moments": moments, "shortlist": ing.get("stage1_candidates"), "coverage": cov, "asr": s1i.get("asr"),
                     "frames": s1i.get("frames"), "seconds": s1i.get("seconds"), "gaps": s1i.get("gaps")}
    live = [{"kind": j["kind"], "label": j["label"], "since": j["started"]} for j in jobs if j["status"] in ("running", "retrying")]
    out["workers"] = live
    cl = []
    for c in cands:
        s1 = _j(c["s1"], {}) or {}
        s2 = _j(c["s2"], {}) or {}
        cl.append({"id": c["id"], "idx": c["idx"], "t0": c["t0"], "t1": c["t1"], "status": c["status"], "initial": c["initial"],
                   "score": c["score"], "criteria": _j(c["subs"], {}) if c["score"] is not None else None, "why": c["reason"],
                   "description": s1.get("description"), "transcript": (s1.get("transcript") or "")[:400],
                   "streamer": s1.get("streamer"), "audio": s1.get("audio"), "visual": s1.get("visual"), "buffer": s1.get("buffer"),
                   "reasons": s1.get("reasons"), "clip_id": c["clip_id"], "section": s1.get("section"),
                   "agents": {k: {"notes": (v or {}).get("notes"), "error": (v or {}).get("error")} for k, v in (s2.get("agents") or {}).items()},
                   "orig": [s1.get("start"), s1.get("end")], "how": s2.get("how")})
    st2 = {}
    for c in cands:
        st2[c["status"]] = st2.get(c["status"], 0) + 1
    ag = [j for j in jobs if j["kind"] == "agent"]
    out["stage2"] = {"total": len(cands), "reviewing": st2.get("reviewing", 0), "accepted": st2.get("accepted", 0),
                     "rejected": st2.get("rejected", 0), "failed": st2.get("failed", 0), "found": st2.get("found", 0),
                     "reviewed": st2.get("accepted", 0) + st2.get("rejected", 0), "threshold": (ing.get("stage2") or {}).get("threshold") or
                     (ing.get("cfg") or {}).get("quality_threshold"), "candidates": cl,
                     "agents_running": [{"label": j["label"]} for j in ag if j["status"] == "running"],
                     "agents_done": sum(1 for j in ag if j["status"] == "done"), "agents_total": len(ag),
                     "strongest": [x for x in cl if x["score"] is not None][:3]}
    segs = [j for j in jobs if j["kind"] == "segment"]
    cs = {"queued": 0, "rendering": 0, "ready": 0, "error": 0}
    for c in clips:
        cs[c["status"]] = cs.get(c["status"], 0) + 1
    seg_final = [dict(label=j["label"], status=j["status"], info=_j(j["info"], {}), error=j["error"]) for j in segs
                 if (j["key"] or "").startswith("final")]
    seg_prev = [j for j in segs if (j["key"] or "").startswith("preview")]
    out["final"] = {"clips": [{"id": c["id"], "title": c["title"], "t0": c["t0"], "t1": c["t1"], "status": c["status"],
                               "error": c["error"], "score": c["score"], "version": c["version"]} for c in clips],
                    "total": len(clips), "ready": cs.get("ready", 0), "rendering": cs.get("rendering", 0), "waiting": cs.get("queued", 0),
                    "failed": cs.get("error", 0), "segments": seg_final, "previews": len(seg_prev),
                    "retrieving": [x for x in seg_final if x["status"] == "running"]}
    meter = ing.get("meter") or {}
    out["data"] = {"bytes": ing.get("bytes") or sum(v.get("bytes", 0) for v in meter.values()), "by_kind": meter,
                   "full_download_estimate_mb": ing.get("full_download_estimate_mb"), "exact": all(v.get("exact", True) for v in meter.values())
                   if meter else True, "cache_bytes": sum(j["bytes"] or 0 for j in db.q("SELECT bytes FROM segments"))}
    out["timings"] = _j(p.get("timings"))
    return out
