"""ClipForge installs its own new versions, at a quiet moment, so nobody has to press "Update now" (Lachie, 2026-12-23).

sweep() runs every minute from the monitor:

  1. A newer version is on GitHub: wait until no other version has followed it for SETTLE, so versions that arrive close
     together are installed in one go. Also at least GAP after the last update, so a restart never cuts off the work the
     last one started.
  2. Download it, then wait for a quiet moment. No new recordings are started meanwhile (`holding`); what is running
     finishes. Moments caught live still go through.
  3. Install and restart, through the same helper as the button (updater.launch -> run_update.sh).

Never interrupted: a post going up or about to, and you working in ClipForge. Recordings, renders and live streams being
watched are waited for too, but not for ever: a stream for LIVE_WAIT, everything else for MAX_WAIT. A restart loses a
minute or so of a live stream, and a recording starts again by itself.

If the new version doesn't start, run_update.sh puts the old one back and writes the version in data/bad_version. That one
is then skipped until a newer version comes out.

Setting: auto_update ("1"/"0"), Settings > Updates & app. No phone alerts: those are only for posts and submissions.
"""
import json
import re
import threading
import time
import traceback
from pathlib import Path

import db
import updater

SETTLE = 15 * 60          # no newer version for this long: nothing else is coming right behind it
SETTLE_MAX = 3600         # ...but versions that keep coming don't put it off longer than this
GAP = 2 * 3600            # between two updates at least
LIVE_WAIT = 3 * 3600      # how long a live stream being watched is waited for
MAX_WAIT = 8 * 3600       # how long recordings and renders are waited for
YOU = 10 * 60             # you did something in ClipForge this recently: leave it alone
POST_SOON = 5 * 60        # a clip you scheduled goes up within this time
POST_STUCK = 2 * 3600     # a post "uploading" for longer than this was cut off long ago
TRIES = 2                 # installs of one version that changed nothing
STARTED_FOR = 10 * 60     # an install that hasn't restarted ClipForge by now didn't work

PORT = 8765
DATA = None
_state = {}
_lock = threading.Lock()
_installing = 0.0         # when an install was started
_hold = False
_why = ""                 # what it is waiting for, in plain words, for Settings
_you = {"at": 0.0, "now": 0}


def init(data_dir, port):
    global DATA, PORT, _state
    DATA, PORT = Path(data_dir), port
    try:
        _state = json.loads((DATA / "autoupdate.json").read_text())
        if not isinstance(_state, dict):
            _state = {}
    except (OSError, ValueError):
        _state = {}


def _save(**kw):
    _state.update(kw)
    if DATA:
        tmp = DATA / "autoupdate.json.new"
        tmp.write_text(json.dumps(_state))
        tmp.replace(DATA / "autoupdate.json")


def _settings():
    u = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)
    return db.get_settings(u["id"]) if u else None


def on(st):
    return (st or {}).get("auto_update") != "0"


def bad_version():
    try:
        return int(re.sub(r"\D", "", (DATA / "bad_version").read_text())[:12] or 0)
    except (OSError, ValueError, TypeError):
        return 0


class Activity:
    """ASGI middleware: notes when you change something in the dashboard (it only reads by itself), and uploads."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        _you["at"] = time.time()
        _you["now"] += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _you["now"] -= 1
            _you["at"] = time.time()


# ---------------------------------------------------------------- is now a good moment?

def holding():
    """An update is waiting for the running work to finish: don't start another recording."""
    return _hold


def installing():
    """The restart is seconds away: nothing may start posting."""
    return bool(_installing) and time.time() - _installing < STARTED_FOR


def posting(now):
    return db.q("SELECT 1 FROM publishes WHERE status IN ('queued','uploading') AND COALESCE(updated, created)>? LIMIT 1",
                (now - POST_STUCK,), one=True) is not None


def must_wait(now):
    """What an update never interrupts, or ''."""
    if posting(now):
        return "a clip is being posted"
    if db.q("SELECT 1 FROM scheduled_posts WHERE status='waiting' AND at BETWEEN ? AND ? LIMIT 1",
            (now - POST_SOON, now + POST_SOON), one=True):
        return "a scheduled clip is about to be posted"
    if _you["now"] > 0 or now - _you["at"] < YOU:
        return "you're using ClipForge"
    return ""


def live_now():
    import live
    with live._lock:
        return bool(live._sessions)


def working():
    """Work that would have to start again after a restart, or ''."""
    import autopost
    import pipeline
    if pipeline.busy() or db.q("SELECT 1 FROM projects WHERE status NOT IN ('done','error','queued') LIMIT 1", one=True):
        return "a recording or clip is being worked on"
    if autopost._running.is_set():
        return "a clip's caption is being checked"
    return ""


# ---------------------------------------------------------------- every minute

def sweep(now=None):
    """-> True when an install was started (the caller should start nothing else)."""
    global _hold, _why
    if not _lock.acquire(blocking=False):
        return installing()
    try:
        if installing():
            return True
        hold, why, go = _step(now or time.time())
        _hold, _why = hold, why
        if not hold:
            _let_go()
        return go
    except Exception as e:
        traceback.print_exc()
        _hold, _why = False, f"it didn't work this time ({str(e)[:150]})"
        _let_go()
        return False
    finally:
        _lock.release()


def _let_go():
    import pipeline
    pipeline.start_held()


def _step(now):
    """-> (hold new recordings, what it is waiting for, install started)"""
    global _installing
    cur = updater.current_version()
    if _state.get("current") != cur:                 # just updated, by itself or by hand (or the first start with this)
        _save(current=cur, updated=now, target=None, ready=None, tries=0)
    st = _settings()
    if not st and st != {}:
        return False, "", False
    if not on(st):
        return False, "", False
    info = updater.check(st)
    if info.get("error") or not info.get("available") or not info["can_apply"]:
        return False, "", False
    new = info["latest"]
    if new == bad_version():
        return False, "that version didn't start on this Mac, so it is skipped until a newer one is out", False
    if _state.get("target") != new:
        # `first` stays when a newer version replaces one that was still waiting
        _save(first=_state.get("first") if _state.get("target") else now, target=new, seen=now, tries=0)
    if _state.get("tries", 0) >= TRIES:
        return False, "installing it didn't work. Press Update now to try again", False
    if now - _state["seen"] < SETTLE and now - _state["first"] < SETTLE_MAX:
        return False, "checking that no other version follows it", False
    if now - _state.get("updated", 0) < GAP:
        return False, "it was updated less than 2 hours ago", False
    if not _state.get("ready"):
        _save(ready=now)
    waited = now - _state["ready"]
    if live_now() and waited < LIVE_WAIT:            # may take hours, so other work goes on meanwhile
        return False, "a live stream is being watched", False
    why = must_wait(now) or (working() if waited < MAX_WAIT else "")
    if why:
        return waited < MAX_WAIT, why, False
    dest = updater.download(st, info)
    _installing = time.time()                        # from here publishing.start refuses, so no post can slip in
    try:
        time.sleep(2)                                # one that was just being started is in the list by now
        why = must_wait(time.time())
        if why:
            _installing = 0.0
            return True, why, False
        _save(tries=_state.get("tries", 0) + 1)
        print(f"Installing version {new} by itself ({dest.name})", flush=True)
        updater.launch(PORT, auto=True)
    except BaseException:
        _installing = 0.0
        raise
    return True, "", True


def status(st):
    """For the dashboard."""
    return {"on": on(st), "waiting": _why if on(st) else "", "installing": installing(), "skipped": bad_version() or None}
