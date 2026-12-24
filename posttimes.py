"""The hours of the week when ClipForge may post by itself (Publishing page, "Posting times").

You pick hours for each day, your Mac's local time. While this is on, every post ClipForge makes by itself only starts
inside those hours: top clips (autopost.py), scheduled and approved clips (postplan.py), Campaign automation
(publishing.py), TikTok through Buffer (bufferpost.py), and new tries of automatic posts that failed. What you do by
hand isn't held back: Publish, Post now, and a date and time you set on a scheduled clip.

Settings: post_times_on ("1"/"0") and post_times (JSON: {"mon": [3, 6, ...], ...}; 3 means 3:00 to 4:00 AM).
RECOMMENDED is the list Lachie was given for the channel (22 December 2026).
"""
import json
import math
import time

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")      # same order as time.struct_time.tm_wday
NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
RECOMMENDED = {
    "mon": [3, 6, 9, 13, 17, 21],
    "tue": [3, 6, 9, 14, 17, 22],
    "wed": [6, 10, 14, 17, 22],
    "thu": [6, 11, 14, 17, 22],
    "fri": [6, 10, 13, 16, 19, 22],
    "sat": [7, 10, 13, 17, 20, 23],
    "sun": [6, 9, 12, 15, 18, 21],
}
PER_HOUR = 4               # posts stay 15 minutes apart
# An upload takes a few minutes, so the last one starts before the hour ends. YouTube stops first: its clip then still
# has time to go on to TikTok in the same hour.
LAST_YOUTUBE, LAST_TIKTOK = 50 * 60, 56 * 60


def clean(hours):
    """{"mon": [3, 6]} with only real days and hours, sorted. Raises ValueError if it isn't that shape."""
    if not isinstance(hours, dict):
        raise ValueError("Pick the hours for each day.")
    out = {}
    for d in DAYS:
        v = hours.get(d) or []
        if not isinstance(v, list) or any(isinstance(h, bool) or not isinstance(h, int) or not 0 <= h <= 23 for h in v):
            raise ValueError("Pick the hours for each day.")
        out[d] = sorted(set(v))
    return out


def saved(st):
    """The chosen hours, whether or not they're switched on."""
    try:
        h = clean(json.loads(st.get("post_times") or ""))
    except ValueError:
        return clean(RECOMMENDED)
    return h if any(h.values()) else clean(RECOMMENDED)


def on(st):
    return st.get("post_times_on") == "1"


def save(user_id, hours=None, switch=None):
    import db
    if hours is not None:
        hours = clean(hours)
        if not any(hours.values()):
            raise ValueError("Pick at least one hour, or switch posting times off.")
        db.set_setting(user_id, "post_times", json.dumps(hours))
    if switch is not None:
        db.set_setting(user_id, "post_times_on", "1" if switch else "0")


def _hours_on(st, t):
    return saved(st)[DAYS[time.localtime(t).tm_wday]]


def _at(t, days, hour):
    """The moment `hour` o'clock, `days` days after the day of t."""
    lt = time.localtime(t)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + days, hour, 0, 0, 0, 0, -1))


def inside(st, t):
    """Is t in one of the chosen hours?"""
    return time.localtime(t).tm_hour in _hours_on(st, t)


def may_start(st, now, last=LAST_YOUTUBE):
    """May an automatic post start now? Always, when posting times are off."""
    if not on(st):
        return True
    if not inside(st, now):
        return False
    lt = time.localtime(now)
    return lt.tm_min * 60 + lt.tm_sec < last or inside(st, _at(now, 0, lt.tm_hour + 1))


def next_start(st, now):
    """When the next chosen hour starts (epoch seconds)."""
    for d in range(8):
        for h in saved(st)[DAYS[time.localtime(_at(now, d, 12)).tm_wday]]:
            t = _at(now, d, h)
            if t > now:
                return t
    return None


def slots(st, day, n):
    """n posting times on the day of `day`, shared evenly over its chosen hours (never more than 4 in one hour)."""
    hours = _hours_on(st, day)
    if not hours:
        return []
    n = min(n, PER_HOUR * len(hours))
    out = []
    for i, h in enumerate(hours):
        k = (i + 1) * n // len(hours) - i * n // len(hours)
        out += [_at(day, 0, h) + j * 3600 / k for j in range(k)]
    return out


def fits(st, now):
    """How many posts the chosen hours can hold: [today, the shortest day with any hours, the longest day]."""
    n = [PER_HOUR * len(h) for h in saved(st).values() if h]
    return [PER_HOUR * len(_hours_on(st, now)), min(n), max(n)]


def room(st, now, most, posted):
    """Is there room for another post in this hour? The day's `most` posts are shared over the hours that are left, so
    they don't all go up in the morning. `posted`: times of today's posts."""
    if not on(st):
        return True
    start = _at(now, 0, time.localtime(now).tm_hour)
    left = sum(1 for h in _hours_on(st, now) if _at(now, 0, h) >= start)
    before = sum(1 for t in posted if t < start)
    return len(posted) - before < math.ceil((most - before) / max(1, left))


def clock(t):
    lt = time.localtime(t)
    return f"{NAMES[lt.tm_wday]} {lt.tm_hour % 12 or 12} {'AM' if lt.tm_hour < 12 else 'PM'}"


def state(user_id, now=None):
    """For the dashboard."""
    import db
    now = now or time.time()
    st = db.get_settings(user_id)
    return {"on": on(st), "hours": saved(st), "recommended": RECOMMENDED, "open": on(st) and inside(st, now),
            "next": next_start(st, now)}
