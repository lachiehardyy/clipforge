"""A standout moment from a live stream is posted straight away (Lachie, 2026-12-22).

Posting times (posttimes.py), the day's sharing and the 15 minutes between posts are for ordinary clips. A clip skips
them when it is rated `instant_score` (93) or more here and happened less than MAX_AGE ago. Its rating here is:

    the clip's score, plus up to 15 points for how hard live chat reacted at that moment (livewatch.chat_boost)

Chat is what tells a really funny moment from one that only reads well. It also makes 93 reachable: of the 46 clips caught
live in the week before this was built none scored over 89 on its own, and two got to 93 with chat added. Without chat
(YouTube, or a stream's replay) the score alone has to reach it.

Only the waiting is skipped. The gambling check, the 20-second minimum, the hook and caption check, a campaign's rules
and the most posts a day all still apply. Such a clip also goes first everywhere on the way: it is checked, given a new hook
and rendered before anything else, and a few of the day's Claude requests are kept for it (claudeplan.KEEP_FOR_LIVE).
Settings: instant ("1"/"0") and instant_score, on the Publishing page.
"""
import json
import threading
import time
import traceback

import db

MAX_AGE = 2 * 3600       # later than this it's old news: it waits for a posting time like any other clip
MAX_DAY = 5              # more than this in a day aren't standouts; the rest wait for a posting time
MIN_SCORE = 85


def on(cfg):
    return cfg.get("instant") != "0"


def bar(cfg):
    import autopost
    return autopost._num(cfg, "instant_score", MIN_SCORE, 100)


def _options(p):
    try:
        return json.loads(p.get("options") or "{}") or {}
    except ValueError:
        return {}


def happened(c, p=None):
    """When the clip's moment was live (epoch seconds), or None when it isn't from a live stream or that isn't known."""
    p = p or db.get_project(c["project_id"]) or {}
    o = _options(p)
    if p.get("live_session"):
        return o["live_wall0"] + (o.get("live_t0") or 0) + (c.get("t1") or 0) if o.get("live_wall0") else None
    s = db.q("SELECT started FROM streams WHERE project_id=? AND COALESCE(kind,'stream')='stream' LIMIT 1", (c["project_id"],), one=True)
    return s["started"] + (c.get("t1") or 0) if s and s["started"] else None


def rating(c, p=None, score=None):
    """The clip's score with live chat's reaction added, 100 at most."""
    import livewatch
    p = p or db.get_project(c["project_id"]) or {}
    score = c.get("score") if score is None else score
    return min(100.0, (score or 0) + (livewatch.chat_boost(_options(p).get("live_chat")) if p.get("live_session") else 0))


def hot(c, cfg, now=None, score=None):
    """Does this clip skip the line? score: the verdict, for a moment that has no clip row yet."""
    if not on(cfg):
        return False
    now = now or time.time()
    p = db.get_project(c["project_id"]) or {}
    if rating(c, p, score) < bar(cfg):
        return False
    t = happened(c, p)
    return t is not None and now - t <= MAX_AGE


def is_hot(cid):
    """The same, for a clip id."""
    import autopost
    c = db.get_clip(cid)
    if not c:
        return False
    cfg = autopost.settings(autopost._owner(c))
    return autopost.on(cfg) and hot(c, cfg)


def first(clips, cfg, now=None):
    """The same clips with the ones that skip the line in front; otherwise in the order they came."""
    return sorted(clips, key=lambda c: not hot(c, cfg, now))


def left_today(user_id, now=None):
    import publishing
    r = db.q("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.instant>=?",
             (user_id, publishing._midnight(now or time.time())), one=True)
    return MAX_DAY - r["n"]


def soon(cid):
    """A step on the way to posting this clip is done. If it skips the line, take the next step now instead of at the
    monitor's next minute."""
    try:
        if is_hot(cid):
            threading.Thread(target=_step, daemon=True, name="instant").start()
    except Exception:
        traceback.print_exc()


def _step():
    import autopost
    import triage
    try:
        autopost.sweep()
        triage.sweep()
    except Exception:
        traceback.print_exc()


def after(c):
    """"12 min" from the moment to the post, for a clip that was posted straight away; otherwise ''."""
    t = happened(c) if c.get("instant") else None
    return f"{max(1, round((c['instant'] - t) / 60))} min" if t else ""
