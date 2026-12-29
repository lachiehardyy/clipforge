"""Keeps ClipForge's own storage small and tidy by itself, and keeps the Mac responsive while it works.

What is kept, and for how long (each one can be changed in Settings > Storage & speed):
  * Footage pieces: the short stretches of a stream fetched to make clips. Deleted a few hours after they were last
    used (6 by default). If a clip is re-rendered later, its piece is fetched again from the same link.
  * Rejected clips: their video is deleted 15 minutes after you reject them (so a mis-click can still be undone). The title, score, thumbnail and transcript
    stay, so ClipForge keeps learning from your decision, and the clip can be rendered again if you change your mind.
  * Posted clips: their video is deleted 14 days after it was last posted (and nothing is still waiting to post).
    The post link, views and earnings records stay.
  * A size limit (10 GB by default): when ClipForge's clips and footage go over it, the oldest footage goes first,
    then the oldest posted and rejected clip videos. Clips you haven't reviewed yet, and approved clips that aren't
    posted, are never deleted.
  * The built-in AI's engine and models are not counted or touched: they are needed for every clip.

Speed:
  * ClipForge runs at low priority, so anything you are doing on the Mac comes first (it only uses spare power).
  * On battery it works with fewer helpers at once, so it is gentler on the battery and the fans.
"""
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

import db

DATA = None
KEEP_WAITING = 8 * 86400      # footage of clips not posted yet is kept this long at most
DEFAULTS = {"storage_cap_gb": "10", "footage_keep_hours": "6", "rejected_keep_minutes": "15", "posted_keep_days": "now",
            "gentle_mode": "1"}
KEYS = tuple(DEFAULTS)
POSTED_NOW = "now"         # posted_keep_days: a clip's video goes as soon as it's posted everywhere
POSTED_KEPT = 7            # ...except the ones posted_everywhere() holds back: those go after this many days
POSTED_HOLD = 86400        # a copy that failed, or a video you made again after posting: time to do something with it
EVERY = 5 * 60           # tidy up every 5 minutes
_lock = threading.Lock()
_last = {"at": None, "freed": 0, "removed": {}}
_started = False


# ---------------------------------------------------------------- settings

def settings():
    """ClipForge has one storage folder, so the first account's settings apply to it."""
    st = {}
    try:
        first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
        if first:
            st = db.get_settings(first["id"])
    except Exception:
        pass
    out = {}
    for k, d in DEFAULTS.items():
        v = str(st.get(k) or "").strip()
        out[k] = v if v != "" else d
    return out


def _num(st, k, lo=0.0, hi=1e9):
    try:
        return max(lo, min(hi, float(st.get(k))))
    except (TypeError, ValueError):
        return float(DEFAULTS[k]) if k != "posted_keep_days" else POSTED_KEPT


# ---------------------------------------------------------------- speed

def be_gentle():
    """Run the whole app (and every ffmpeg / AI helper it starts, which inherit this) at low priority. The Mac gives
    ClipForge only the power nothing else wants, so the apps you're using stay fast. Can't be undone without a
    restart, so it is applied once at start."""
    if os.environ.get("CLIPFORGE_NICE") == "0" or settings().get("gentle_mode") == "0":
        return False
    try:
        if os.getpriority(os.PRIO_PROCESS, 0) < 10:
            os.nice(10 - os.getpriority(os.PRIO_PROCESS, 0))
        return True
    except Exception:
        return False


_batt = {"at": 0.0, "v": None}


def on_battery():
    """True when a Mac is running on battery (checked at most once a minute). False otherwise or when it can't tell."""
    if sys.platform != "darwin":
        return False
    now = time.time()
    if now - _batt["at"] > 60:
        try:
            import keepawake
            ac = keepawake.on_charger()
            _batt["v"] = (ac is False)
        except Exception:
            _batt["v"] = False
        _batt["at"] = now
    return bool(_batt["v"])


_ram = {"gb": None}


def ram_gb():
    """The Mac's memory in GB (read once)."""
    if _ram["gb"] is None:
        try:
            import localai
            _ram["gb"] = float(localai._ram_gb())
        except Exception:
            _ram["gb"] = 8.0
    return _ram["gb"]


def small_mac():
    """True on a Mac with 8 GB of memory (or less). Speech-to-text, the built-in AI and video work all share that memory,
    so doing several heavy things at once makes the Mac swap to disk and everything (not only ClipForge) slows to a
    crawl."""
    return ram_gb() <= 9


def limit_workers(cfg):
    """On an 8 GB Mac, one recording at a time and fewer helpers, so the Mac never runs out of memory. On battery, do one
    thing at a time (slower, but cool and quiet)."""
    if small_mac():
        cfg = dict(cfg)
        cfg["project_workers"] = 1
        cfg["section_workers"] = min(cfg.get("section_workers", 2), 2)
        cfg["stage2_workers"] = 1
        cfg["small_mac"] = True
    if settings().get("gentle_mode") != "0" and on_battery():
        cfg = dict(cfg)
        cfg["section_workers"] = 1
        cfg["stage2_workers"] = 1
        cfg["on_battery"] = True
    return cfg


# ---------------------------------------------------------------- measuring

def _size(p):
    p = Path(p)
    try:
        if p.is_file():
            return p.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(p):
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
        return total
    except OSError:
        return 0


def usage():
    """-> how much space ClipForge uses, by kind, in bytes."""
    d = Path(DATA)
    projects = d / "projects"
    clips = sum(_size(p / "clips") for p in projects.iterdir() if p.is_dir()) if projects.exists() else 0
    project_other = _size(projects) - clips
    footage = _size(d / "cache" / "footage")
    cache_other = _size(d / "cache") - footage + _size(d / "live")
    ai = _size(d / "ai")
    other = max(0, _size(d) - clips - project_other - footage - cache_other - ai)
    st = settings()
    cap = _num(st, "storage_cap_gb", 0, 10000) * 1e9
    managed = clips + footage + cache_other + project_other
    free = None
    try:
        free = shutil.disk_usage(str(d)).free
    except Exception:
        pass
    return {"clips": clips, "footage": footage, "working": cache_other + project_other + other, "ai": ai,
            "managed": managed, "total": managed + ai, "cap": int(cap), "disk_free": free,
            "last_tidy": _last["at"], "last_freed": _last["freed"], "last_removed": _last["removed"],
            "on_battery": on_battery(), "gentle": st.get("gentle_mode") != "0"}


# ---------------------------------------------------------------- tidying

def _busy():
    """True while anything is being fetched or rendered, so footage in use is never pulled out from under it."""
    try:
        if db.q("SELECT id FROM projects WHERE status NOT IN ('done','error') LIMIT 1", one=True):
            return True
        if db.q("SELECT id FROM clips WHERE status IN ('queued','rendering') LIMIT 1", one=True):
            return True
        import pipeline
        if pipeline._q.unfinished_tasks:
            return True
    except Exception:
        return True
    return False


def _drop_footage(row):
    (Path(DATA) / row["file"]).unlink(missing_ok=True)
    db.x("DELETE FROM segments WHERE id=?", (row["id"],))
    return row["bytes"] or 0


def _needed_footage(now=None):
    """Footage a clip still waiting to be posted may be made again from (a new hook is burned into the video): the ids of
    those segments. Replays get taken down, so it can't count on fetching them again."""
    import footage
    out = set()
    for c in db.q("SELECT project_id, t0, t1 FROM clips WHERE decision IS NULL AND auto_posted IS NULL AND let_go IS NULL "
                  "AND cleared IS NULL AND status IN ('ready','queued','rendering') AND created>? "
                  "UNION SELECT c.project_id, c.t0, c.t1 FROM clips c JOIN scheduled_posts s ON s.clip_id=c.id "
                  "WHERE s.status='waiting'", ((now or time.time()) - KEEP_WAITING,)):
        try:
            key = footage.source_for(c["project_id"]).key
        except Exception:
            continue             # downloaded in full, or no saved source: nothing in segments
        out |= {r["id"] for r in db.q("SELECT id FROM segments WHERE source_key=? AND quality='final' AND t0<=? AND t1>=?",
                                      (key, c["t0"], c["t1"]))}
    return out


def _clear_clip(c, why):
    """Delete a clip's video files (current and older versions). Its details, thumbnail and transcript stay."""
    freed = 0
    vers = db.q("SELECT file, thumb FROM clip_versions WHERE clip_id=?", (c["id"],))
    files = [c["file"]] + [v["file"] for v in vers] + [v["thumb"] for v in vers if v["thumb"] != c["thumb"]]
    for f in {f for f in files if f}:
        p = Path(DATA) / f
        try:
            freed += p.stat().st_size
        except OSError:
            pass
        p.unlink(missing_ok=True)
    db.x("DELETE FROM clip_versions WHERE clip_id=?", (c["id"],))
    try:
        import wideview
        freed += wideview.drop(db.get_clip(c["id"]) or {})
    except Exception:
        pass
    db.update("clips", c["id"], file=None, cleared=time.time(), cleared_why=why)
    return freed


def _posted_clips():
    """Clips posted somewhere with nothing still waiting to post, oldest post first: [(clip, last_posted)]."""
    import autopost
    import channel
    import queuerules
    away = {pid for u in db.q("SELECT id FROM users") for pid in channel.elsewhere(u["id"])}      # never go on YouTube
    videos = {pid for u in db.q("SELECT id FROM users") for pid in queuerules.video_projects(u["id"])}
    rows = db.q("SELECT c.*, MAX(COALESCE(p.updated, p.created)) AS last_posted FROM clips c "
                "JOIN publishes p ON p.clip_id=c.id AND p.status='done' "
                "WHERE c.file IS NOT NULL AND c.cleared IS NULL AND NOT EXISTS (SELECT 1 FROM publishes q WHERE "
                "q.clip_id=c.id AND q.status NOT IN ('done','skipped','failed','error','cancelled')) "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id AND s.status IN ('waiting','posting')) "
                # only on TikTok so far, because YouTube took no clips then (bufferpost.without_youtube): it still goes there
                "AND NOT (c.project_id NOT IN ({}) AND c.created>=CASE WHEN c.project_id IN ({}) THEN ? ELSE ? END AND c.let_go IS NULL AND COALESCE(c.decision,'')<>'rejected' AND NOT EXISTS (SELECT 1 FROM "
                "publishes y WHERE y.clip_id=c.id AND y.status='done' AND COALESCE(y.mode,'')<>'auto_tt')) "
                "GROUP BY c.id ORDER BY last_posted".format(",".join(map(str, away)) or "-1", ",".join(map(str, videos)) or "NULL"),
                (time.time() - autopost.VIDEO_FRESH, time.time() - autopost.FRESH))
    return rows


def _tiktok_waits(c, now):
    """Is this clip still to go to TikTok (at the next posting time, or once TikTok takes posts again; a day at most)?"""
    import bufferpost
    return bufferpost.waiting(db.get_project(c["project_id"])["user_id"], c["id"], now)


def posted_everywhere(c, now=None):
    """Is this posted clip (from _posted_clips) up everywhere it goes, so nothing needs its video any more? Nothing of it is
    uploading or scheduled then; this looks at what is still to come. "Keep in ClipForge" keeps it."""
    import channel
    now = now or time.time()
    if c.get("auto_keep") or c.get("status") != "ready":
        return False
    jobs = db.q("SELECT platform, status, COALESCE(updated, created) AS t FROM publishes WHERE clip_id=? ORDER BY id", (c["id"],))
    p = db.get_project(c["project_id"]) or {}
    home = "youtube" if channel.takes(c["project_id"], db.get_settings(p.get("user_id"))) else "tiktok"
    if not any(j["platform"] == home and j["status"] == "done" for j in jobs):
        return False                      # only ticked off by hand somewhere: YouTube may still come
    last = {j["platform"]: j for j in jobs}
    if any(j["status"] in ("error", "failed") and now - j["t"] < POSTED_HOLD for j in last.values()):
        return False                      # a copy that didn't go up: you may want to try it again
    try:
        made = (Path(DATA) / c["file"]).stat().st_mtime
    except OSError:
        made = 0
    if made > c["last_posted"] and now - made < POSTED_HOLD:
        return False                      # made again after it was posted: you're doing something with it
    return not _tiktok_waits(c, now)


def _clear_posted(st, now):
    """Delete the videos of posted clips from this Mac (never the posts themselves). -> (bytes, how many)"""
    keep = st.get("posted_keep_days")
    days = POSTED_KEPT if keep == POSTED_NOW else _num(st, "posted_keep_days", 0, 3650)
    freed = n = 0
    if days <= 0:
        return freed, n
    for c in _posted_clips():
        if (c["last_posted"] or now) < now - days * 86400 or (keep == POSTED_NOW and posted_everywhere(c, now)):
            freed += _clear_clip(c, "auto_posted" if c.get("auto_posted") else "posted")
            n += 1
    return freed, n


def posted_sweep(now=None):
    """Every minute, from the monitor: a clip's video goes as soon as it's posted everywhere."""
    if not _lock.acquire(blocking=False):
        return
    try:
        st = settings()
        if st.get("posted_keep_days") == POSTED_NOW:
            _clear_posted(st, now or time.time())
    except Exception:
        traceback.print_exc()
    finally:
        _lock.release()


def _rejected_clips():
    for c in db.q("SELECT id FROM clips WHERE decision='rejected' AND decided IS NULL"):
        db.update("clips", c["id"], decided=time.time())      # rejected before this existed: start the clock now
    return db.q("SELECT * FROM clips WHERE decision='rejected' AND file IS NOT NULL AND cleared IS NULL "
                "AND status NOT IN ('queued','rendering') ORDER BY decided")


def tidy(force=False):
    """One clean-up pass. -> {"freed": bytes, "removed": {kind: count}}"""
    if not _lock.acquire(blocking=False):
        return {"freed": 0, "removed": {}, "busy": True}
    try:
        st = settings()
        now = time.time()
        freed, removed = 0, {"footage": 0, "rejected": 0, "posted": 0}
        busy = _busy()
        needed = _needed_footage(now) if not busy else set()
        # 1. footage nobody has used for a few hours, unless a clip that isn't posted yet may need it
        if not busy:
            cut = now - _num(st, "footage_keep_hours", 0, 24 * 60) * 3600
            for r in db.q("SELECT * FROM segments WHERE COALESCE(used, created) < ?", (cut,)):
                if r["id"] in needed:
                    continue
                freed += _drop_footage(r)
                removed["footage"] += 1
        # 2. rejected clips' videos
        mins = _num(st, "rejected_keep_minutes", 0, 60 * 24 * 365)
        if mins > 0:
            for c in _rejected_clips():
                if (c["decided"] or now) < now - mins * 60:
                    freed += _clear_clip(c, "rejected")
                    removed["rejected"] += 1
        # 3. posted clips' videos
        b, n = _clear_posted(st, now)
        freed += b
        removed["posted"] += n
        # 4. the size limit
        cap = _num(st, "storage_cap_gb", 0, 10000) * 1e9
        if cap > 0:
            u = usage()["managed"]
            if u > cap and not busy:
                rows = db.q("SELECT * FROM segments ORDER BY COALESCE(used, created)")
                for r in sorted(rows, key=lambda r: r["id"] in needed):      # what a waiting clip needs goes last
                    if u <= cap:
                        break
                    b = _drop_footage(r)
                    u -= b
                    freed += b
                    removed["footage"] += 1
            if u > cap:
                olds = [(c["last_posted"], c, "posted") for c in _posted_clips()
                        if not _tiktok_waits(c, now)] + \
                       [(c["decided"] or now, c, "rejected") for c in _rejected_clips()]
                for _t, c, why in sorted(olds, key=lambda x: x[0]):
                    if u <= cap:
                        break
                    b = _clear_clip(c, why)
                    u -= b
                    freed += b
                    removed[why] += 1
        # 5. wide previews (the footage around a clip, for trimming) of clips you have decided on
        try:
            import wideview
            n, b = wideview.tidy(now)
            freed += b
            removed["previews"] = n
        except Exception:
            traceback.print_exc()
        # 6. live-stream recordings left behind when ClipForge was closed, restarted or updated mid-stream (a stream
        #    being watched right now is never touched)
        try:
            n, b = _tidy_live_leftovers()
            freed += b
            removed["live_leftovers"] = n
        except Exception:
            traceback.print_exc()
        _last.update(at=now, freed=freed, removed=removed)
        return {"freed": freed, "removed": removed}
    finally:
        _lock.release()


def _tidy_live_leftovers():
    """Delete the rolling recording folder (data/live/<number>) of every live session that isn't running any more.
    Normally a session deletes its own folder when the stream ends, but if ClipForge stops mid-stream (closed, updated,
    restarted, crashed) the folder stayed behind forever: about 200 MB each. -> (folders removed, bytes freed)"""
    import shutil
    root = Path(DATA) / "live"
    if not root.is_dir():
        return 0, 0
    try:
        import live
        with live._lock:
            running = {str(sid) for sid in live._sessions}
    except Exception:
        return 0, 0           # can't tell what is running: leave everything
    n = freed = 0
    for d in root.iterdir():
        if not d.is_dir() or not d.name.isdigit() or d.name in running:
            continue
        if time.time() - d.stat().st_mtime < 120:
            continue          # just created: its session may still be starting up
        b = _size(d)
        shutil.rmtree(d, ignore_errors=True)
        if not d.exists():
            n += 1
            freed += b
    return n, freed


def _loop():
    time.sleep(90)       # let ClipForge finish starting up first
    while True:
        try:
            tidy()
        except Exception:
            traceback.print_exc()
        time.sleep(EVERY)


def hide_in_finder():
    """The data folder is ClipForge's private storage: hide it in Finder so it doesn't clutter the ClipForge folder.
    (Nothing moves; it is only marked hidden. ClipForge reads it as before.)"""
    if sys.platform != "darwin":
        return
    try:
        import subprocess
        subprocess.run(["chflags", "hidden", str(DATA)], capture_output=True, timeout=5)
    except Exception:
        pass


def init(data_dir):
    global DATA, _started
    DATA = Path(data_dir)
    hide_in_finder()
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True).start()
