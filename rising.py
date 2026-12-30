"""Trending streamers: finds creators who are blowing up on Kick, Twitch and YouTube, adds the best to Creator Management
and takes them off again when they cool down.

Where the numbers come from (official, free APIs only; a platform without a sign-in is skipped, never scraped):
  Kick     the 100 most-watched English streams, every 30 minutes (your Kick app keys). Kick has no history, so growth is
           measured against what ClipForge itself has seen: it needs about a week of samples first.
  Twitch   the 200 most-watched English streams (free Twitch app keys). Growth is how often the channel was clipped and
           watched in clips this week against the four weeks before, so it works from the first day.
  YouTube  the 50 most-watched English live streams, every 2 hours (your connected YouTube account or an API key). Growth
           is the views of the channel's last two weeks of streams against the six weeks before. Channels that stream nearly
           around the clock, reuse one title, get few views, jump from nowhere or don't say they are in English are left out.

A streamer is only picked when all of these hold: enough viewers, clearly growing, live on several different days (one
viral night isn't a trend), and suitable (no gambling, mature, sports, film or 24/7 channels).

Safety: at most `rising_max` are followed at a time and one is added a day, only when the Mac isn't already behind, and
only the channel the numbers came from, so there is never a guess about which account is theirs. Their streams wait behind
your own creators' streams. Being popular isn't permission to use someone's footage, so whether their clips post without a
campaign is its own switch, `rising_post`. Lachie chose on 2026-12-22 to let them post; off, they wait in the Review Queue.
"""

import math
import re
import statistics
import threading
import time
import traceback
from datetime import datetime

import requests

import db
import finder
import scout

DEFAULTS = {"rising_on": "1", "rising_max": "3", "rising_min_viewers": "5000", "rising_post": "1"}
KEYS = tuple(DEFAULTS)
PLATFORMS = ("kick", "twitch", "youtube")
LABEL = {"kick": "Kick", "twitch": "Twitch", "youtube": "YouTube"}
SAMPLE_EVERY = {"kick": 1800, "twitch": 1800, "youtube": 7200}    # YouTube allows 100 searches a day
MEASURE_EVERY = 20 * 3600     # a channel's growth is measured at most about once a day
MEASURE_AT_ONCE = 12          # channels measured per round, most-watched first
ADD_EVERY = 20 * 3600         # one new creator a day at most
BAR = 65                      # score a streamer needs to be added
MIN_GROWTH = 1.5
MIN_VIEWS = 30000             # YouTube: middle view count of their recent streams. Less than this and nobody is talking about them
MIN_CLIP_VIEWS = 30000        # Twitch: views on their 20 best clips of the week. Less, and their clips aren't being watched
MAX_GROWTH = 15               # YouTube: views don't multiply like this for real. It is a bought, hacked or repurposed channel
MAX_HOURS = 10                # YouTube: hours of video a day, on average. More is a loop or a channel left running
RULES = "4"                   # raised when the rules here change: everyone, followed ones included, is judged again
MIN_DAYS = 3                  # different days they must have been live
SILENT = 3                    # this many streams of a pick without speech, and none with, and they are dropped
BUSY = 8                      # streams already waiting to be clipped: nobody new is added until the Mac catches up
TRIAL = 14 * 86400            # how long a new pick is followed before it can be dropped
KEEP_SAMPLES = 45             # days
HELIX = "https://api.twitch.tv/helix"

# Not for clipping: gambling (YouTube limits it), mature, other people's footage (sports, films, TV), and no talking
BAD_CATEGORY = re.compile(r"slots|casino|gambl|poker|roulette|betting|asmr|hot tubs?|sleep|^music$|^dj|^sports?$|"
                          r"movies?\b|\btv\b|anime|watch part(y|ies)|animals|crypto", re.I)
BAD_TITLE = re.compile(r"\b(24/7|24-7|re-?run|re-?stream|re-?broadcast|slots?|casino|bonus (buy|hunt)|roulette|"
                       r"full (movie|episode)s?|watch ?party|nsfw|18\+|lo-?fi|sermon|prayers?|worship|"
                       r"(rain|sleep|relax\w*) (sounds?|music)|breaking news|live news)(?!\w)", re.I)
ENGLISH = {"US", "GB", "CA", "AU", "NZ", "IE"}     # a channel from elsewhere, or that doesn't say, must mark its videos as English
BAD_NAME = re.compile(r"asmr|\b(prophet|pastor|apostle|church|ministr\w+)\b|\bsounds?\b|^epl|_en\d*$|esports|league|tournament|championship|news\b|radio|casino|slots|\b(official channel|fc)\b", re.I)
YT_CATEGORIES = {"20", "22", "23", "24"}      # Gaming, People & Blogs, Comedy, Entertainment

_busy = threading.Lock()


class Unfit(Exception):
    """This channel isn't one to clip, whatever its numbers say. The message is the reason."""


# ---------------------------------------------------------------- settings

def settings(st):
    return {k: (st.get(k) if st.get(k) not in (None, "") else d) for k, d in DEFAULTS.items()}


def _int(cfg, k, lo, hi):
    try:
        return max(lo, min(hi, int(float(cfg[k]))))
    except (TypeError, ValueError):
        return int(DEFAULTS[k])


def sources(user_id, st):
    """Which platforms can be watched for trends with what is set up now."""
    s = scout.status(user_id, st)
    return {p: bool(s[p]) for p in PLATFORMS}


def before_pick(stream):
    """True for a stream from more than a day before ClipForge started following this trending creator: only what they
    stream from now on is clipped, not their back catalogue."""
    c = db.q("SELECT found_by, created FROM creators WHERE id=?", (stream.get("creator_id"),), one=True)
    return bool(c and c["found_by"] and stream.get("started") and stream["started"] < (c["created"] or 0) - 86400)


def held(clip, project=None):
    """True for a clip of a trending creator that must wait for you: no campaign, not approved, and posting for them is
    switched off."""
    if clip.get("decision") == "approved":
        return False
    p = project or db.get_project(clip["project_id"]) or {}
    if p.get("campaign_id") or not p.get("creator_id"):
        return False
    c = db.q("SELECT user_id, found_by, campaign_id FROM creators WHERE id=?", (p["creator_id"],), one=True)
    if not c or not c["found_by"] or c["campaign_id"]:
        return False
    return settings(db.get_settings(c["user_id"]))["rising_post"] != "1"


# ---------------------------------------------------------------- who is who

def norm(name):
    """The same person's names on different platforms, made comparable: 'KaiCenatLive', '@kaicenat', 'kaicenat - All
    Videos sorted by Date' -> 'kaicenat'."""
    return finder.core(str(name or "").split(" - ")[0])


def _tracked(user_id):
    out = set()
    for c in db.q("SELECT name, handle FROM creators WHERE user_id=?", (user_id,)):
        out |= {norm(c["name"]), norm(c["handle"])}
    return out - {""}


def suitable(s):
    """None if this live stream is the kind ClipForge can clip, else why not."""
    if s.get("mature"):
        return "marked as mature"
    if BAD_CATEGORY.search(s.get("category") or ""):
        return f"streams {s['category']}"
    if BAD_TITLE.search(s.get("title") or ""):
        return "not an ordinary stream"
    if BAD_NAME.search(s.get("name") or "") or BAD_NAME.search(s.get("handle") or ""):
        return "an organisation, not a person"
    if s["platform"] == "youtube" and s.get("started") and time.time() - s["started"] > 16 * 3600:
        return "a stream that never ends"
    return None


# ---------------------------------------------------------------- the most-watched streams right now

def _get(url, params, headers):
    r = requests.get(url, params=params, headers=headers, timeout=20)
    if r.status_code >= 400:
        raise scout.ScoutError(f"HTTP {r.status_code}")
    return r.json()


def top_kick(user_id, st):
    d = _get(f"{scout.KICK_API}/livestreams", {"language": "en", "sort": "viewer_count", "limit": 100},
             scout._kick_headers(st)).get("data") or []
    return [{"platform": "kick", "ext_id": str(x["broadcaster_user_id"]), "handle": x["slug"], "name": x["slug"],
             "viewers": x.get("viewer_count") or 0, "title": x.get("stream_title") or "",
             "category": (x.get("category") or {}).get("name") or "", "mature": bool(x.get("has_mature_content")),
             "started": scout._iso(x.get("started_at") or "")} for x in d]


def top_twitch(user_id, st):
    import monitor
    hd, out, cur = monitor._twitch_headers(st), [], None
    for _ in range(2):
        j = _get(f"{HELIX}/streams", {"language": "en", "first": 100, **({"after": cur} if cur else {})}, hd)
        out += j.get("data") or []
        cur = (j.get("pagination") or {}).get("cursor")
        if not cur:
            break
    return [{"platform": "twitch", "ext_id": str(x["user_id"]), "handle": x["user_login"], "name": x["user_name"],
             "viewers": x.get("viewer_count") or 0, "title": x.get("title") or "", "category": x.get("game_name") or "",
             "started": scout._iso(x.get("started_at") or "")} for x in out]


def top_youtube(user_id, st):
    auth = scout._yt_auth(user_id, st)
    if not auth:
        raise scout.ScoutError("YouTube is signed out")
    found = scout._yt_get("search", {"part": "id", "type": "video", "eventType": "live", "order": "viewCount",
                                     "relevanceLanguage": "en", "regionCode": "US", "maxResults": 50}, auth)
    ids = [x["id"]["videoId"] for x in found.get("items") or [] if (x.get("id") or {}).get("videoId")]
    if not ids:
        return []
    vids = scout._yt_get("videos", {"part": "snippet,liveStreamingDetails,status,contentDetails", "id": ",".join(ids)}, auth)
    out = []
    for v in vids.get("items") or []:
        sn, live = v["snippet"], v.get("liveStreamingDetails") or {}
        lang = (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower()
        if sn.get("categoryId") not in YT_CATEGORIES or (lang and not lang.startswith("en")) or not _latin(sn.get("title")):
            continue
        rating = (v.get("contentDetails") or {}).get("contentRating") or {}
        out.append({"platform": "youtube", "ext_id": sn["channelId"], "handle": "", "name": sn.get("channelTitle") or "",
                    "viewers": int(live.get("concurrentViewers") or 0), "title": sn.get("title") or "", "category": "",
                    "mature": bool((v.get("status") or {}).get("madeForKids")) or rating.get("ytRating") == "ytAgeRestricted",
                    "started": scout._iso(live.get("actualStartTime") or "")})
    return out


def _latin(t):
    letters = [ch for ch in t or "" if ch.isalpha()]
    return not letters or sum(ord(ch) < 0x250 for ch in letters) / len(letters) > 0.8


TOP = {"kick": top_kick, "twitch": top_twitch, "youtube": top_youtube}


# ---------------------------------------------------------------- ClipForge's own viewer history

def _day(ts):
    import monitor
    return datetime.fromtimestamp(ts, monitor.PERTH).strftime("%Y-%m-%d")


def _days_ago(ts, n):
    return _day(ts - n * 86400)


def record(user_id, plat, streams, now):
    """One look at the top list: each channel's average and peak viewers per day. Only suitable streams are kept."""
    day = _day(now)
    # one empty row per look, so "wasn't there" can be told apart from "ClipForge wasn't looking"
    floor = min((s["viewers"] for s in streams), default=0)
    for s in [{"ext_id": "", "handle": "", "name": "", "viewers": floor}] + [s for s in streams if not suitable(s)]:
        db.x("INSERT INTO rising_samples(user_id, platform, ext_id, day, handle, name, category, total, looks, peak, last) "
             "VALUES(?,?,?,?,?,?,?,?,1,?,?) ON CONFLICT(user_id, platform, ext_id, day) DO UPDATE SET total=total+excluded.total, "
             "looks=looks+1, peak=MAX(peak, excluded.peak), handle=excluded.handle, name=excluded.name, "
             "category=excluded.category, last=excluded.last",
             (user_id, plat, s["ext_id"], day, s["handle"], s["name"], s.get("category") or "", s["viewers"], s["viewers"], now))
    db.x("DELETE FROM rising_samples WHERE user_id=? AND day<?", (user_id, _days_ago(now, KEEP_SAMPLES)))


def _seen(user_id, plat, ext_id, since, before="9999"):
    """Average viewers on each day this channel was seen, since <= day < before."""
    return [r["total"] / r["looks"] for r in
            db.q("SELECT total, looks FROM rising_samples WHERE user_id=? AND platform=? AND ext_id=? AND day>=? AND day<?",
                 (user_id, plat, ext_id, since, before))]


def from_samples(user_id, plat, ext_id, now):
    """Growth from ClipForge's own history: this week against the weeks before. None while there isn't enough of it."""
    first = db.q("SELECT MIN(day) AS d FROM rising_samples WHERE user_id=? AND platform=? AND ext_id=''", (user_id, plat), one=True)["d"]
    if not first:
        return None
    # short history: the last 3 days against the days before, so the first picks come after about a week
    split = _days_ago(now, 6) if first <= _days_ago(now, 13) else _days_ago(now, 2)
    start = _days_ago(now, 35)
    looked = _seen(user_id, plat, "", start, split)
    recent = _seen(user_id, plat, ext_id, split)
    if len(looked) < 4 or len(recent) < MIN_DAYS:
        return None
    before = _seen(user_id, plat, ext_id, start, split)
    typical = statistics.median(recent)
    if len(before) >= 2:
        base, cap = statistics.median(before), 99
        why = f"about {_n(typical)} viewers, up from {_n(base)}"
    elif len(looked) >= 6:                      # wasn't in the top list at all before
        base, cap = max(statistics.median(looked), 1), 3
        why = f"about {_n(typical)} viewers and new to {LABEL[plat]}'s most-watched list"
    else:
        return None
    return {"viewers": typical, "growth": min(cap, typical / max(base, 1)), "days": len(recent), "why": why}


# ---------------------------------------------------------------- growth from each platform's own history

def from_twitch(ext_id, viewers, st, now):
    """This week's clips of the channel (how much they were watched) against the four weeks before."""
    import monitor
    hd = monitor._twitch_headers(st)
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    weeks = []
    for w in range(5):
        end = now - w * 7 * 86400
        d = _get(f"{HELIX}/clips", {"broadcaster_id": ext_id, "started_at": iso(end - 7 * 86400), "ended_at": iso(end),
                                    "first": 20}, hd).get("data") or []
        weeks.append(sum(x.get("view_count") or 0 for x in d))
    if weeks[0] < MIN_CLIP_VIEWS:
        raise Unfit(f"their top clips only got {_n(weeks[0])} views this week")
    vids = _get(f"{HELIX}/videos", {"user_id": ext_id, "type": "archive", "first": 30}, hd).get("data") or []
    times = [t for t in (scout._iso(v.get("created_at") or "") for v in vids) if t and now - t < 7 * 86400]
    base = max(statistics.mean(weeks[1:]), 2000)     # a tiny base would make any clip look like an explosion
    return {"viewers": viewers, "growth": weeks[0] / base, "days": len({_day(t) for t in times}), "clip_views": weeks[0],
            "why": f"about {_n(viewers)} viewers, and their top clips got {_n(weeks[0])} views this week against "
                   f"{_n(statistics.mean(weeks[1:]))} in a usual week"}


def from_youtube(user_id, ext_id, viewers, st, now):
    """The channel's last two weeks of long videos and streams against the six weeks before, by middle view count."""
    if len(_seen(user_id, "youtube", ext_id, _days_ago(now, 14))) < 2:
        raise Unfit("among the most-watched on one day only")
    auth = scout._yt_auth(user_id, st)
    if not auth:
        raise scout.ScoutError("YouTube is signed out")
    ch = (scout._yt_get("channels", {"part": "snippet,contentDetails", "id": ext_id}, auth).get("items") or [None])[0]
    if not ch:
        return None
    pl = scout._yt_get("playlistItems", {"part": "contentDetails", "maxResults": 50,
                                         "playlistId": ch["contentDetails"]["relatedPlaylists"]["uploads"]}, auth)
    ids = [x["contentDetails"]["videoId"] for x in pl.get("items") or []]
    vids = scout._yt_get("videos", {"part": "snippet,contentDetails,statistics", "id": ",".join(ids)}, auth) if ids else {}
    recent, before, days, titles, secs, langs = [], [], set(), [], 0, []
    for v in vids.get("items") or []:
        t, length = scout._iso(v["snippet"].get("publishedAt") or ""), scout._iso_dur(v["contentDetails"].get("duration"))
        views = int((v.get("statistics") or {}).get("viewCount") or 0)
        age = (now - t) / 86400 if t else 999
        if (length or 0) < 1200 or age < 1:          # Shorts, short videos and ones still collecting their first views
            continue
        if age <= 14:
            recent.append(views)
            titles.append(norm(v["snippet"].get("title")))
            secs += length
            langs.append((v["snippet"].get("defaultAudioLanguage") or "").lower()[:2])
            days.add(_day(t))
        elif age <= 56:
            before.append(views)
    known = [x for x in langs if x]
    if known and known.count("en") < len(known) / 2 or not known and ch["snippet"].get("country") not in ENGLISH:
        raise Unfit("doesn't seem to be in English")
    if secs / 3600 / 14 > MAX_HOURS:
        raise Unfit("streams nearly around the clock")
    if len(titles) >= 5 and titles.count(max(titles, key=titles.count)) / len(titles) >= 0.7:
        raise Unfit("puts the same title on every stream")
    if recent and statistics.median(recent) < MIN_VIEWS:
        raise Unfit(f"recent streams only get about {_n(statistics.median(recent))} views")
    if len(recent) < 2 or len(before) < 3:
        return None
    a, b = statistics.median(recent), statistics.median(before)
    if a / max(b, 10000) > MAX_GROWTH:
        raise Unfit(f"views jumped from {_n(b)} to {_n(a)}, which doesn't look real")
    return {"viewers": viewers, "growth": a / max(b, 10000), "days": len(days), "handle": ch["snippet"].get("customUrl") or "",
            "name": ch["snippet"].get("title"),
            "why": f"about {_n(viewers)} live viewers, and recent streams get {_n(a)} views against {_n(b)} before"}


def _n(v):
    v = float(v or 0)
    return f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.0f}K" if v >= 1e4 else f"{v / 1e3:.1f}K" if v >= 1000 else str(int(v))


def score(m):
    """0-100: 40 for how many watch (50K = full marks), 40 for how fast they are growing (4x or more), 20 for how
    regularly they are live."""
    grow = min(1, max(0, math.log2(max(m["growth"], 0.01)) / 2))
    reach = min(1, max(0, math.log10(max(m["viewers"], 1) / 1000) / math.log10(50)))
    return round(40 * grow + 40 * reach + 20 * min(1, m["days"] / 5))


# ---------------------------------------------------------------- one round

def sample(user_id, st, now):
    """Look at each connected platform's top list if it is time. -> platforms that were read."""
    done = []
    for plat, ready in sources(user_id, st).items():
        if not ready or now - float(st.get("rising_at_" + plat) or 0) < SAMPLE_EVERY[plat]:
            continue
        db.set_setting(user_id, "rising_at_" + plat, str(int(now)))
        try:
            streams = TOP[plat](user_id, st)
            if not streams:
                raise scout.ScoutError("the list of live streams was empty")
            record(user_id, plat, streams, now)
            db.set_setting(user_id, "rising_err_" + plat, "")
            done.append(plat)
        except Exception as e:
            traceback.print_exc()
            db.set_setting(user_id, "rising_err_" + plat, str(e)[:200] or "failed")
    return done


def measure(user_id, st, now):
    """Work out who of the channels seen lately is growing, and keep the result (rising table)."""
    cfg = settings(st)
    floor, tracked, on = _int(cfg, "rising_min_viewers", 200, 1000000), _tracked(user_id), sources(user_id, st)
    rows = db.q("SELECT platform, ext_id, handle, name, category, SUM(total)*1.0/SUM(looks) AS viewers FROM rising_samples "
                "WHERE user_id=? AND ext_id<>'' AND day>=? GROUP BY platform, ext_id HAVING viewers>=? ORDER BY viewers DESC",
                (user_id, _days_ago(now, 2), floor))
    old = {(r["platform"], r["ext_id"]): r for r in db.q("SELECT * FROM rising WHERE user_id=?", (user_id,))}
    no = {norm(r["name"]) for r in old.values() if r["status"] == "dismissed"} | \
         {norm(r["handle"]) for r in old.values() if r["status"] == "dismissed"}
    n = 0
    for r in rows:
        if n >= MEASURE_AT_ONCE:
            break
        o = old.get((r["platform"], r["ext_id"]))
        if not on[r["platform"]] or (o and (o["status"] in ("added", "kept", "dismissed") or now - (o["checked"] or 0) < MEASURE_EVERY)):
            continue
        names = {norm(r["name"]), norm(r["handle"])} - {""}
        if names & no or (names & tracked and not (o and o["status"] == "dropped")):
            continue
        if o and o["status"] == "dropped" and now - (o["ended"] or 0) < TRIAL:
            continue
        n += 1
        try:
            m = (from_samples(user_id, "kick", r["ext_id"], now) if r["platform"] == "kick" else
                 from_twitch(r["ext_id"], r["viewers"], st, now) if r["platform"] == "twitch" else
                 from_youtube(user_id, r["ext_id"], r["viewers"], st, now))
        except Unfit as e:
            m, unfit = None, str(e)
        except Exception as e:
            traceback.print_exc()
            db.set_setting(user_id, "rising_err_" + r["platform"], str(e)[:200])
            continue
        else:
            unfit = ""
        f = {"checked": now, "category": r["category"], "score": 0, "growth": None, "viewers": r["viewers"], "days": 0, "why": unfit}
        if m:
            f.update(score=score(m), growth=round(m["growth"], 2), viewers=m["viewers"], days=m["days"], why=m["why"])
        name, handle = (m or {}).get("name") or r["name"], (m or {}).get("handle") or r["handle"]
        if o:
            db.update("rising", o["id"], name=name, handle=handle or o["handle"], **f)
        else:
            db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, created, checked, category, score, growth, "
                 "viewers, days, why) VALUES(?,?,?,?,?,'watching',?,?,?,?,?,?,?,?)",
                 (user_id, r["platform"], r["ext_id"], handle, name, now, now, f["category"], f["score"], f["growth"],
                  f["viewers"], f["days"], f["why"]))
    db.x("DELETE FROM rising WHERE user_id=? AND status='watching' AND checked<?", (user_id, now - 5 * 86400))


def is_rising(r):
    return bool(r["handle"]) and (r["growth"] or 0) >= MIN_GROWTH and (r["days"] or 0) >= MIN_DAYS


def candidates(user_id, now=None):
    """Streamers who are clearly growing, best first, not yet added."""
    now = now or time.time()
    rows = db.q("SELECT * FROM rising WHERE user_id=? AND status IN ('watching','dropped') AND checked>=? ORDER BY score DESC, id",
                (user_id, now - 3 * 86400))
    tracked = _tracked(user_id)
    return [r for r in rows if is_rising(r) and (r["status"] == "dropped" and now - (r["ended"] or 0) >= TRIAL
                                                 or r["status"] == "watching" and not {norm(r["name"]), norm(r["handle"])} & tracked)]


def waiting_streams(user_id):
    return db.q("SELECT COUNT(*) AS n FROM projects WHERE user_id=? AND status IN ('queued','analyzing')", (user_id,), one=True)["n"]


def following(user_id):
    return db.q("SELECT r.* FROM rising r JOIN creators c ON c.id=r.creator_id WHERE r.user_id=? AND r.status='added'", (user_id,))


def blocked(user_id, st, now):
    """Why nobody can be added right now, in plain words, or None."""
    cfg = settings(st)
    n, most = len(following(user_id)), _int(cfg, "rising_max", 1, 10)
    if n >= most:
        return f"Following {n} trending creators, the most you allow at once."
    q = waiting_streams(user_id)
    if q >= BUSY:
        return f"{q} streams are waiting to be clipped, so nobody new is added until your Mac catches up."
    if now - float(st.get("rising_added_at") or 0) < ADD_EVERY:
        return "One was added in the last day. At most one is added a day."
    return None


def add(user_id, r, now=None):
    """Follow this streamer: a creator like any other, marked as found by ClipForge. -> creator id"""
    import monitor
    now = now or time.time()
    plat, handle, url = monitor.parse_creator(r["handle"], r["platform"])
    c = db.q("SELECT id, found_by FROM creators WHERE user_id=? AND platform=? AND LOWER(handle)=?", (user_id, plat, handle.lower()), one=True)
    if c:
        cid = c["id"]
        db.update("creators", cid, status="active", auto=1, **({"created": now} if c["found_by"] else {}))   # (see before_pick)
    else:
        cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, channel_id, status, permission, permission_note, "
                   "auto, instructions, verified, created, found_by, track, person) VALUES(?,?,?,?,?,?,'active',0,'',1,'',1,?,'rising',?,?)",
                   (user_id, r["name"] or handle.lstrip("@"), plat, handle, url,
                    r["ext_id"] if plat != "kick" else None, now, "streams" if plat == "youtube" else None,
                    finder.norm(r["name"] or handle)))
    db.update("rising", r["id"], status="added", creator_id=cid, added=now, added_viewers=r["viewers"], ended=None, ended_why=None)
    monitor.notify(user_id, f"{r['name'] or r['handle']} is blowing up on {LABEL[plat]} ({r['why']}). ClipForge now clips them.", "#/creators")
    threading.Thread(target=monitor.scan_creator, args=(cid, True), daemon=True).start()
    return cid


def cooled(user_id, r, now):
    """Why a followed creator should go, or None: their streams have no speech to clip, or (judged after two weeks, and only
    on days ClipForge was really looking) they aren't trending any more."""
    p = db.q("SELECT SUM(status='done') AS ok, SUM(status='error' AND error LIKE 'Not enough speech%') AS silent FROM projects "
             "WHERE creator_id=? AND created>=?", (r["creator_id"], r["added"] or now), one=True)
    if (p["silent"] or 0) >= SILENT and not p["ok"]:
        return "their streams have too little speech to clip"
    if now - (r["added"] or now) < TRIAL:
        return None
    since = _days_ago(now, 13)
    if len(_seen(user_id, r["platform"], "", since)) < 7:
        return None
    seen = _seen(user_id, r["platform"], r["ext_id"], since)
    if not seen:
        return f"not among the most-watched on {LABEL[r['platform']]} for two weeks"
    if statistics.median(seen) < 0.5 * (r["added_viewers"] or 0):
        return f"down to about {_n(statistics.median(seen))} viewers from {_n(r['added_viewers'])}"
    return None


def drop(user_id, r, why, now, status="dropped"):
    """Stop following (monitoring is paused; the creator and their clips stay)."""
    db.update("rising", r["id"], status=status, ended=now, ended_why=why[:200])
    if r["creator_id"]:
        db.update("creators", r["creator_id"], status="paused")
    if status == "dismissed":                    # the same person on another platform isn't suggested either
        me = {norm(r["name"]), norm(r["handle"])} - {""}
        for o in db.q("SELECT id, name, handle FROM rising WHERE user_id=? AND status IN ('watching','dropped')", (user_id,)):
            if me & {norm(o["name"]), norm(o["handle"])}:
                db.update("rising", o["id"], status="dismissed", ended=now, ended_why=why[:200])


def creator_removed(c):
    """You removed a creator: a trending pick with that name is never added again."""
    now = time.time()
    hit = False
    for r in db.q("SELECT * FROM rising WHERE user_id=?", (c["user_id"],)):
        if r["creator_id"] == c["id"] or {norm(r["name"]), norm(r["handle"])} & ({norm(c["name"]), norm(c["handle"])} - {""}):
            db.update("rising", r["id"], status="dismissed", ended=now, ended_why="You removed them.", creator_id=None)
            hit = True
    if not hit:
        db.x("INSERT INTO rising(user_id, platform, ext_id, handle, name, status, created, checked, score, ended, ended_why) "
             "VALUES(?,?,?,?,?,'dismissed',?,?,0,?,'You removed them.')",
             (c["user_id"], c["platform"], f"removed-{c['id']}", c["handle"], c["name"], now, now, now))


def recheck(user_id, st, now):
    """The rules got stricter: stop following YouTube and Twitch picks that wouldn't be made today. Kept ones are yours and stay."""
    import monitor
    for r in following(user_id):
        try:
            if r["platform"] == "youtube":
                from_youtube(user_id, r["ext_id"], r["viewers"], st, now)
            elif r["platform"] == "twitch":
                from_twitch(r["ext_id"], r["viewers"], st, now)
        except Unfit as e:
            drop(user_id, r, str(e), now)
            monitor.notify(user_id, f"Stopped following {r['name'] or r['handle']}: {e}. Clips already made are kept.", "#/creators")


def round_for(user_id, now=None):
    now = now or time.time()
    st = db.get_settings(user_id)
    if settings(st)["rising_on"] != "1":
        return
    read = sample(user_id, st, now)
    if not read:
        return
    if st.get("rising_rules") != RULES:
        db.x("UPDATE rising SET checked=0, score=0, growth=NULL WHERE user_id=? AND status IN ('watching','dropped')", (user_id,))
        recheck(user_id, st, now)
        db.set_setting(user_id, "rising_rules", RULES)
    measure(user_id, st, now)
    import monitor
    for r in following(user_id):
        why = cooled(user_id, r, now)
        if why:
            drop(user_id, r, why, now)
            monitor.notify(user_id, f"Stopped following {r['name'] or r['handle']}: {why}. Clips already made are kept.", "#/creators")
    st = db.get_settings(user_id)
    if not blocked(user_id, st, now):
        best = next((r for r in candidates(user_id, now) if r["score"] >= BAR), None)
        if best:
            add(user_id, best, now)
            db.set_setting(user_id, "rising_added_at", str(int(now)))


def sweep(now=None):
    """Called every minute by the monitor, in the background. Cheap: it only does something when a look is due."""
    if not _busy.acquire(blocking=False):
        return
    try:
        for u in db.q("SELECT id FROM users"):
            try:
                round_for(u["id"], now)
            except Exception:
                traceback.print_exc()
    finally:
        _busy.release()


# ---------------------------------------------------------------- for the dashboard

def state(user_id, now=None):
    now = now or time.time()
    st = db.get_settings(user_id)
    cfg = settings(st)
    on = sources(user_id, st)
    src = []
    for p in PLATFORMS:
        days = db.q("SELECT COUNT(*) AS n FROM rising_samples WHERE user_id=? AND platform=? AND ext_id=''", (user_id, p), one=True)["n"]
        src.append({"platform": p, "ready": on[p], "days": days, "error": st.get("rising_err_" + p) or None,
                    "last": float(st.get("rising_at_" + p) or 0) or None,
                    "learning": p == "kick" and on[p] and days < 7})
    show = lambda r: {**{k: r[k] for k in ("id", "platform", "handle", "name", "score", "growth", "viewers", "days", "why", "category",
                                           "status", "creator_id", "added", "ended", "ended_why")},
                      "url": {"kick": "https://kick.com/", "twitch": "https://www.twitch.tv/",
                              "youtube": "https://www.youtube.com/"}[r["platform"]] + (r["handle"] or "")}
    return {"settings": cfg, "sources": src, "bar": BAR, "following": [show(r) for r in following(user_id)],
            "candidates": [show(r) for r in candidates(user_id, now)[:8]],
            "dropped": [show(r) for r in db.q("SELECT * FROM rising WHERE user_id=? AND status='dropped' ORDER BY ended DESC LIMIT 5", (user_id,))],
            "blocked": blocked(user_id, st, now) if cfg["rising_on"] == "1" else None}
