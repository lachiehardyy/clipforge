"""Footage on demand: the pieces of a recording that clips and previews need, fetched once and kept.

A stream-first project has no copy of the whole recording. What it has instead is
  * source.json   where the recording lives (links, which parts can be read, what was already downloaded)
  * segments      small video files for the exact time ranges that were asked for, shared by every project of the same
                  recording (so a second project on the same stream, or a re-render, doesn't fetch anything again)

ensure(pid, t0, t1) -> (file, offset): `offset` is where, in the recording, the file's time 0 sits. Callers shift their
times by it. For a project that holds a whole file (upload or full download) the file is returned with offset 0.
"""
import json
import threading
import time
from pathlib import Path

import db
import engine
import source as srcmod

DATA = None
PAD = 3.0                  # a little extra either side so the render's pre-roll and tail never run off the piece
_locks = {}
_glock = threading.Lock()
_sources = {}
KEEP_DAYS = 14


def init(data_dir):
    global DATA
    DATA = Path(data_dir)
    (DATA / "cache" / "footage").mkdir(parents=True, exist_ok=True)
    try:
        prune()
    except Exception:
        pass


def _pdir(pid):
    return DATA / "projects" / str(pid)


def _lock_for(key):
    with _glock:
        return _locks.setdefault(key, threading.Lock())


# ---------------------------------------------------------------- the project's source

def save_source(pid, src):
    d = _pdir(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "source.json").write_text(json.dumps(src.to_json()))
    with _glock:
        _sources[pid] = src


def source_for(pid):
    with _glock:
        s = _sources.get(pid)
    if s:
        return s
    f = _pdir(pid) / "source.json"
    if not f.exists():
        raise srcmod.SourceError("This project has no saved source to fetch footage from.", "unsupported")
    info = json.loads(f.read_text())
    meter = info.pop("meter", {}) or {}
    s = srcmod.Source.from_json(info)
    s.meter.d.update(meter)
    with _glock:
        _sources[pid] = s
    return s


def is_stream_first(p):
    return not p.get("src_path") and (_pdir(p["id"]) / "source.json").exists()


def forget(pid):
    with _glock:
        _sources.pop(pid, None)


def persist_meter(pid):
    """Write what has been retrieved so far into the project's record (the dashboard and the comparison read it)."""
    try:
        s = source_for(pid)
        p = db.get_project(pid)
        ing = json.loads(p.get("ingest") or "{}")
        ing["meter"] = s.meter.snapshot()
        ing["bytes"] = s.meter.total()
        ing["order"] = s.describe()
        db.update("projects", pid, ingest=json.dumps(ing))
        (_pdir(pid) / "source.json").write_text(json.dumps(s.to_json()))
    except Exception:
        pass


# ---------------------------------------------------------------- segments

def _jobrow(pid, key, label, status, info=None, err=None):
    now = time.time()
    row = db.q("SELECT id FROM jobs WHERE project_id=? AND kind='segment' AND key=?", (pid, key), one=True)
    f = {"status": status, "label": label, "error": err, "info": json.dumps(info or {})}
    if status == "running":
        f["started"] = now
    if status in ("done", "failed"):
        f["finished"] = now
    if row:
        db.update("jobs", row["id"], **f)
    else:
        db.x("INSERT INTO jobs(project_id, kind, key, label, status, error, info, started, finished) VALUES(?,?,?,?,?,?,?,?,?)",
             (pid, "segment", key, label, status, err, f["info"], f.get("started", now), f.get("finished")))


def _find(source_key, t0, t1, quality):
    for r in db.q("SELECT * FROM segments WHERE source_key=? AND quality=? AND t0<=? AND t1>=? ORDER BY (t1-t0)",
                  (source_key, quality, t0 + 0.01, t1 - 0.01)):
        if (DATA / r["file"]).exists():
            return r
    return None


def have(pid, t0, t1, quality="final"):
    """True when [t0, t1] of this project's recording is already on the Mac (no download needed to render it)."""
    try:
        p = db.get_project(pid)
        if p and p.get("src_path"):
            return True
        return _find(source_for(pid).key, max(0.0, t0), t1, quality) is not None
    except Exception:
        return False


def _hms(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}"


def ensure(pid, t0, t1, quality="final", cancel=None):
    """-> (path, offset). Fetches [t0, t1] of the recording (plus a few seconds either side) unless it is already here."""
    p = db.get_project(pid)
    if p and p.get("src_path"):
        return DATA / p["src_path"], 0.0
    src = source_for(pid)
    dur = src.duration or t1
    t0, t1 = max(0.0, t0), min(t1, dur)
    hit = _find(src.key, t0, t1, quality)
    if hit:
        db.update("segments", hit["id"], used=time.time())
        return DATA / hit["file"], hit["t0"]
    with _lock_for(src.key):
        hit = _find(src.key, t0, t1, quality)           # somebody else may have just fetched it
        if hit:
            db.update("segments", hit["id"], used=time.time())
            return DATA / hit["file"], hit["t0"]
        a, b = max(0.0, t0 - PAD), min(dur, t1 + PAD)
        key = f"{quality}:{a:.0f}-{b:.0f}"
        label = f"{'Preview' if quality == 'preview' else 'Footage'} {_hms(a)}–{_hms(b)}"
        _jobrow(pid, key, label, "running")
        d = DATA / "cache" / "footage" / src.key.replace(":", "_").replace("/", "_")[:60]
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"{quality}_{int(a)}_{int(b)}_{int(time.time())}.mp4"
        before = src.meter.total()
        try:
            r = src.video_segment(a, b, out, quality, cancel=cancel, kind=quality)
        except BaseException as e:
            _jobrow(pid, key, label, "failed", err=str(e)[:300])
            raise
        start = r["start"]
        if not r.get("exact", True):
            start = align_start(pid, out, start, r["end"] - r["start"])
        w, h, real = engine.probe(out)
        got = src.meter.total() - before
        db.x("INSERT INTO segments(source_key, t0, t1, file, bytes, method, quality, created, used) VALUES(?,?,?,?,?,?,?,?,?)",
             (src.key, start, start + real, str(out.relative_to(DATA)), out.stat().st_size, r["method"], quality, time.time(), time.time()))
        _jobrow(pid, key, label, "done", {"method": r["method"], "bytes": got, "file_bytes": out.stat().st_size,
                                          "seconds": round(real, 1), "size": f"{w}x{h}"})
        persist_meter(pid)
        return out, start


def align_start(pid, path, nominal, length):
    """Cuts that begin on a keyframe can start earlier than asked. Where the retrieval method can't say how much, listen:
    compare the loudness of the piece with the loudness of the same stretch measured during the scan, and take the
    shift that matches best. Falls back to the nominal start if nothing matches clearly."""
    import tempfile
    import numpy as np
    try:
        ej = json.loads((_pdir(pid) / "energy.json").read_text())
        ref = np.array(ej["db"], dtype=float)
        step, rt0 = float(ej["step"]), float(ej["t0"])
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "a.wav"
            engine.extract_audio(path, wav, 0, None)
            seg = np.array(engine.audio_energy(wav, 0.0, step)["db"], dtype=float)
        n = min(len(seg), int(length / step))
        if n < 20:
            return nominal
        seg = seg[:n] - seg[:n].mean()
        best, best_lag = -1.0, 0
        maxlag = int(20 / step)
        for lag in range(-maxlag, maxlag + 1):
            i0 = int((nominal - rt0) / step) + lag
            if i0 < 0 or i0 + n > len(ref):
                continue
            r = ref[i0:i0 + n] - ref[i0:i0 + n].mean()
            den = float(np.linalg.norm(seg) * np.linalg.norm(r))
            c = float(seg @ r) / den if den else 0.0
            if c > best:
                best, best_lag = c, lag
        if best >= 0.6:
            return nominal + best_lag * step
    except Exception:
        pass
    return nominal


def plan_windows(ranges, gap=25.0, max_len=900.0):
    """Merge nearby time ranges so neighbouring clips are fetched in one go. -> [(t0, t1)]"""
    out = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] <= gap and b - out[-1][0] <= max_len:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def prune(days=KEEP_DAYS):
    """Forget footage nobody has used for a while. Clips already made are not touched, and anything needed again is
    simply fetched again from the same link."""
    cut = time.time() - days * 86400
    for r in db.q("SELECT * FROM segments WHERE COALESCE(used, created) < ?", (cut,)):
        (DATA / r["file"]).unlink(missing_ok=True)
        db.x("DELETE FROM segments WHERE id=?", (r["id"],))


def disk_use():
    return sum(r["bytes"] or 0 for r in db.q("SELECT bytes FROM segments"))
