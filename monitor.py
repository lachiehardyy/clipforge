"""Creator monitoring: find each creator's latest livestream replay, once a day (Australia/Perth) or on demand,
without ever processing the same stream twice, and hand new ones to the normal clip pipeline.

What can be automated (checked against each platform's public tools, see README):
  - YouTube: a channel's Streams tab is readable and downloadable with yt-dlp.
  - Twitch : the official API (Helix) lists a channel's past broadcasts; there is no official download, so the
             download itself uses yt-dlp. Helix needs a free Client ID/Secret (Settings); without them yt-dlp lists them.
  - Kick   : no official video download. yt-dlp can read public Kick videos, so it is "best effort".
Every creator's footage is fetched from their link automatically (stream-first: only the high-scoring parts are saved).
Each stream is analysed once: monitoring, the Process button and pasted links all go through queue_lock."""
import json
import re
import threading
import time
import traceback
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import db
import permissions
import scout

PERTH = ZoneInfo("Australia/Perth")
PLATFORMS = ("youtube", "twitch", "kick")
AUTOMATION = {      # what the app can really do per platform (shown in the UI, never overstated)
    "youtube": {"level": "auto", "label": "Automatic", "how": "Streams and Videos tabs (finds live streams and uploaded videos)"},
    "twitch": {"level": "auto", "label": "Automatic (public replays)",
               "how": "Official API lists broadcasts (needs a free Client ID/Secret); yt-dlp downloads public replays"},
    "kick": {"level": "best", "label": "Best effort",
             "how": "No official video API; public videos are read and downloaded with yt-dlp and can break"},
}
MAX_ATTEMPTS = 3
DEFAULT_SCAN_HOUR = 6          # 6am Perth
DEFAULT_EVERY_MIN = 30         # also check every creator this often (Settings → Monitoring); 0 = once a day only
LIVE_EVERY_MIN = 10            # while a creator is live, check every 10 min so the replay is picked up soon after
JUST_ENDED_SEC = 3 * 3600      # ...and keep checking every 10 min for 3 h after the stream ends (Kick can take a while
                               # to publish the replay)
CATCHUP_GRACE_SEC = 2 * 86400  # replays this long before you added the creator still count as "new" for catching up
EVERY_CHOICES = (0, 10, 15, 30, 60, 120, 240)
DEFAULT_MIN_MIN = 20           # ignore streams shorter than this (minutes)
_started = False
queue_lock = threading.RLock()  # one stream -> one project, however many checks, clicks or retries happen at once
_scan_busy = set()
_busy_lock = threading.Lock()
DATA = None


# ------------------------------------------------------------------ small helpers

def now():
    return time.time()


def perth_str(ts):
    return datetime.fromtimestamp(ts, PERTH).strftime("%a %d %b, %I:%M %p").replace(" 0", " ") if ts else ""


def backoff(n, base=900):
    """15 min, 30 min, 1 h ... capped at 6 h."""
    return min(base * (2 ** max(0, n - 1)), 6 * 3600)


def scheduled_before(ts, hour):
    """The most recent daily scan time (Perth) at or before ts."""
    dt = datetime.fromtimestamp(ts, PERTH)
    t = dt.replace(hour=int(hour), minute=0, second=0, microsecond=0)
    if t > dt:
        t -= timedelta(days=1)
    return t.timestamp()


def next_scan(ts, hour):
    return scheduled_before(ts, hour) + 86400


def notify(user_id, text, link=""):
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)", (user_id, text, link, now()))
    try:
        import alerts
        alerts.forward(user_id, text, link)     # to the phone, only if "all notifications" is on
    except Exception:
        pass
    try:
        import subprocess
        import sys
        import alerts
        if sys.platform == "darwin" and alerts.wants_all(db.get_settings(user_id)):      # Mac banners follow the same switch
            t = text.replace('"', "'").replace("\\", "")[:180]
            subprocess.Popen(["osascript", "-e", f'display notification "{t}" with title "ClipForge"'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


# ------------------------------------------------------------------ links and names

_YT_ID = re.compile(r"(?:v=|youtu\.be/|/live/|/shorts/)([\w-]{11})")
_TW_ID = re.compile(r"twitch\.tv/(?:[\w]+/)?videos/(\d+)")
_KICK_ID = re.compile(r"kick\.com/(?:[\w-]+/)?videos/([0-9a-f-]{36})", re.I)


def video_key(url):
    """(platform, id) for a link to one video, so the same stream is recognised however its link was written."""
    url = url or ""
    for plat, rx in (("youtube", _YT_ID), ("twitch", _TW_ID), ("kick", _KICK_ID)):
        m = rx.search(url)
        if m:
            return plat, m.group(1).lower() if plat == "kick" else m.group(1)
    return None


def parse_creator(text, platform=None):
    """A name, @handle or channel link -> (platform, handle, canonical channel url). Raises ValueError if unclear."""
    t = (text or "").strip()
    if not t:
        raise ValueError("Type a streamer's name or paste their channel link.")
    low = t.lower()
    m = re.search(r"(?:https?://)?(?:www\.|m\.)?(twitch\.tv|kick\.com|youtube\.com|youtu\.be)/([^?#]*)", low)
    if m:
        host, path = m.group(1), t[m.start(2):m.end(2)].strip("/")
        parts = [p for p in path.split("/") if p]
        if host == "twitch.tv":
            if not parts or parts[0] in ("videos", "directory", "downloads", "p"):
                raise ValueError("That Twitch link is not a channel. Use twitch.tv/channelname.")
            return "twitch", parts[0].lower(), f"https://www.twitch.tv/{parts[0].lower()}"
        if host == "kick.com":
            if not parts or parts[0] in ("video", "categories", "search", "auth"):
                raise ValueError("That Kick link is not a channel. Use kick.com/channelname.")
            return "kick", parts[0].lower(), f"https://kick.com/{parts[0].lower()}"
        if parts and (parts[0].startswith("@") or parts[0] in ("channel", "c", "user")):
            if parts[0].startswith("@"):
                return "youtube", parts[0], f"https://www.youtube.com/{parts[0]}"
            if len(parts) > 1:
                return "youtube", parts[1], f"https://www.youtube.com/{parts[0]}/{parts[1]}"
        raise ValueError("That YouTube link is a video, not a channel. Paste the channel link (youtube.com/@name).")
    plat = (platform or "").lower()
    if plat not in PLATFORMS:
        if t.startswith("@"):
            plat = "youtube"
        else:
            raise ValueError("Pick which platform this streamer is on (Kick, Twitch or YouTube).")
    name = re.sub(r"[^\w.\-@]", "", t.lstrip("@")).strip()
    if not name:
        raise ValueError("That name has no usable characters.")
    if plat == "youtube":
        return plat, "@" + name, f"https://www.youtube.com/@{name}"
    if plat == "twitch":
        return plat, name.lower(), f"https://www.twitch.tv/{name.lower()}"
    return plat, name.lower(), f"https://kick.com/{name.lower()}"


def friendly(e):
    s = str(e)
    low = s.lower()
    if any(k in low for k in ("does not exist", "not found", "404", "no such", "unable to find")):
        return "Could not find that channel. Check the spelling."
    if any(k in low for k in ("403", "forbidden", "blocked", "refused")):
        return "The platform refused the request. It may be blocking automated access or need a login. It will retry."
    if any(k in low for k in ("private", "members-only", "members only", "sign in", "login required", "age-restricted",
                              "confirm your age")):
        return "The platform wouldn't let ClipForge read this (private, members-only or needs a login)."
    if any(k in low for k in ("timed out", "timeout", "connection", "network", "name or service", "temporary failure")):
        return "Couldn't reach the platform (connection problem). It will retry by itself."
    if "429" in low or "rate" in low:
        return "The platform asked ClipForge to slow down. It will retry later."
    return re.sub(r"\x1b\[[0-9;]*m|ERROR:\s*", "", s)[:240]


# ------------------------------------------------------------------ talking to the platforms

def _ydl(extra=None):
    import engine
    return engine._ydl_base({"skip_download": True, "noplaylist": False, **(extra or {})})


def ytdlp_list(url, n=6):
    """Newest-first entries of a channel/videos page (no download)."""
    import engine
    info = engine.extract_limited(url, _ydl({"extract_flat": "in_playlist", "playlistend": n}), 120)
    return info or {}, [e for e in (info or {}).get("entries") or [] if e]


def clean_url(url):
    """Drop yt-dlp's '#__youtubedl_smuggle=...' suffix. Kick's channel listing adds it to every video link, and looking
    up a link that still carries it returns only a stub (no title, length or start time), so the video never counted
    as a finished broadcast and was never clipped."""
    return (url or "").split("#__youtubedl_smuggle", 1)[0]


def ytdlp_info(url):
    import engine
    return engine.extract_limited(clean_url(url), _ydl({"noplaylist": True}), 120) or {}


def _state_of(info):
    ls = (info.get("live_status") or "").lower()
    if ls == "is_live" or info.get("is_live"):
        return "live"
    if ls == "is_upcoming":
        return "upcoming"
    if ls in ("was_live", "post_live", "not_live"):
        return "replay"
    return "replay" if info.get("duration") else "unknown"


def _norm(info, fallback_url=""):
    url = info.get("webpage_url") or info.get("url") or fallback_url
    if url and not url.startswith("http"):
        url = fallback_url or url
    url = clean_url(url)
    ts = info.get("release_timestamp") or info.get("timestamp")
    return {"ext_id": str(info.get("id") or ""), "url": url, "title": info.get("title") or "Untitled stream",
            "started": float(ts) if ts else None, "duration": float(info["duration"]) if info.get("duration") else None,
            "state": _state_of(info)}


def _is_live_ytdlp(url):
    """True / False / None (unknown) for 'is this channel live right now' on Twitch and Kick."""
    try:
        info = ytdlp_info(url)
        return bool(info.get("is_live", True))
    except Exception as e:
        low = str(e).lower()
        if any(k in low for k in ("offline", "not live", "not currently live", "is not currently", "isn't live")):
            return False
        return None


_tw_token = {"tok": None, "exp": 0, "key": None}


def _twitch_headers(st):
    import requests
    cid, sec = st.get("twitch_client_id"), st.get("twitch_client_secret")
    if not (cid and sec):
        return None
    if _tw_token["tok"] and _tw_token["exp"] > now() + 60 and _tw_token["key"] == cid:
        return {"Client-Id": cid, "Authorization": "Bearer " + _tw_token["tok"]}
    r = requests.post("https://id.twitch.tv/oauth2/token", timeout=20,
                      data={"client_id": cid, "client_secret": sec, "grant_type": "client_credentials"})
    r.raise_for_status()
    j = r.json()
    _tw_token.update(tok=j["access_token"], exp=now() + j.get("expires_in", 3600), key=cid)
    return {"Client-Id": cid, "Authorization": "Bearer " + j["access_token"]}


def _iso(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _twitch_dur(s):
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", s or "")
    if not m or not any(m.groups()):
        return None
    h, mi, se = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + se


def twitch_api(creator, st):
    """Official route: past broadcasts (type=archive) and whether the channel is live. None if no API keys."""
    import requests
    hd = _twitch_headers(st)
    if not hd:
        return None
    base = "https://api.twitch.tv/helix"
    u = requests.get(f"{base}/users", params={"login": creator["handle"]}, headers=hd, timeout=20)
    u.raise_for_status()
    data = u.json().get("data") or []
    if not data:
        raise RuntimeError("Could not find that channel on Twitch.")
    uid = data[0]["id"]
    v = requests.get(f"{base}/videos", params={"user_id": uid, "type": "archive", "first": 8}, headers=hd, timeout=20)
    v.raise_for_status()
    live = bool((requests.get(f"{base}/streams", params={"user_id": uid}, headers=hd, timeout=20).json().get("data")))
    items = []
    for x in v.json().get("data") or []:
        items.append({"ext_id": str(x["id"]), "url": x["url"], "title": x.get("title") or "Untitled stream",
                      "started": _iso(x.get("created_at")), "duration": _twitch_dur(x.get("duration")), "state": "replay"})
    return items, live, {"channel_id": uid, "name": data[0].get("display_name")}


def list_streams(creator, st):
    """-> (items newest first, live_now or None, info). Every item: ext_id,url,title,started,duration,state."""
    plat, url = creator["platform"], creator["url"]
    if plat == "twitch":
        got = twitch_api(creator, st)
        if got:
            items, live, info = got
            if live and items:
                items = items[1:]            # the newest archive is the broadcast still in progress
            return items, live, info
        live = _is_live_ytdlp(url)
        pl, ents = ytdlp_list(url + "/videos?filter=archives&sort=time", 6)
        info = {"channel_id": pl.get("id") or creator.get("channel_id"), "name": pl.get("uploader") or pl.get("title")}
    elif plat == "kick":
        live = None
        try:              # official API for live status (Kick has no API for past broadcasts)
            k = scout.kick(creator, st)
            live = k["live"] if k else None
        except Exception:
            traceback.print_exc()
        if live is None:
            live = _is_live_ytdlp(url)
        pl, ents = ytdlp_list(url + "/videos", 6)
        info = {"channel_id": pl.get("id") or creator.get("channel_id"), "name": pl.get("uploader") or pl.get("title")}
    else:
        return youtube_items(creator, st)
    items = []
    for e in ents[:4]:                         # full details only for the newest few (timestamps, length, live state)
        link = e.get("url") or e.get("webpage_url") or ""
        try:
            items.append(_norm(ytdlp_info(link), link))
        except Exception:
            items.append(_norm(e, link))
    if live and items:
        items = items[1:]                      # drop the in-progress broadcast
    items = [dict(i, kind="stream") for i in items if i["ext_id"] and i["url"]]
    items.sort(key=lambda i: i["started"] or 0, reverse=True)
    return items, live, info


def _known(creator):
    """ext_id -> stream row already saved for this creator, so a scan doesn't look up the same finished video again."""
    if not creator.get("id"):
        return {}
    return {r["ext_id"]: r for r in db.q("SELECT ext_id, url, title, started, duration, state, kind FROM streams "
                                         "WHERE creator_id=?", (creator["id"],))}


def _tab(url, tab, n=6):
    """Newest entries of one tab of a YouTube channel ('streams' or 'videos'). A channel that has never streamed has no
    Streams tab (and one that only streams may have no Videos tab): that is an empty list, not a failed check."""
    try:
        return ytdlp_list(url.rstrip("/") + "/" + tab, n)
    except Exception as e:
        low = str(e).lower()
        if any(k in low for k in ("does not have a", "not currently live")):
            return {}, []
        raise


def youtube_items(creator, st):
    """A YouTube channel's past live streams AND its ordinary uploads (podcasters like Theo Von never stream, they
    upload full episodes). Both tabs are read on every check, so ClipForge works out by itself what each channel posts
    and clips whichever it is. Shorts are left out (they live on their own tab and are far below the minimum length)."""
    try:              # official YouTube Data API when you connected YouTube or added an API key
        got = scout.youtube(creator, st, creator.get("user_id"))
        if got:
            return got
    except Exception:
        traceback.print_exc()
    url = creator["url"]
    known = _known(creator)
    items, info, errors = [], {}, []
    for tab, kind in (("streams", "stream"), ("videos", "video")):
        try:
            pl, ents = _tab(url, tab)
        except Exception as e:
            errors.append(e)
            continue
        if pl and not info:
            info = {"channel_id": pl.get("channel_id") or pl.get("id") or creator.get("channel_id"),
                    "name": pl.get("channel") or pl.get("uploader") or pl.get("title")}
        for e in ents[:4]:                     # full details only for the newest few (timestamps, length, live state)
            link = e.get("url") or e.get("webpage_url") or ""
            k = known.get(str(e.get("id") or ""))
            if k and k["state"] == "replay" and k["duration"] and k["started"]:
                it = {"ext_id": k["ext_id"], "url": k["url"], "title": k["title"], "started": k["started"],
                      "duration": k["duration"], "state": "replay"}       # finished and already known: no look-up
            else:
                try:
                    it = _norm(ytdlp_info(link), link)
                except Exception:
                    it = _norm(e, link)
            items.append(dict(it, kind=kind))
    if errors and len(errors) == 2:
        raise errors[0]
    seen, out = set(), []
    for i in items:                            # a finished stream can show on both tabs: keep it once, as a stream
        if i["ext_id"] and i["url"] and i["ext_id"] not in seen:
            seen.add(i["ext_id"])
            out.append(i)
    live = any(i["state"] == "live" for i in out)
    out.sort(key=lambda i: i["started"] or 0, reverse=True)
    return out, live, info or {"channel_id": creator.get("channel_id"), "name": None}


TRACK = ("streams", "videos")        # creators.track: only that kind is clipped; blank = streams and videos


def wanted(creator, kind):
    """True if this creator's "What to clip" setting allows a found item of this kind ('stream' or 'video')."""
    t = creator.get("track") or ""
    return t not in TRACK or (kind or "stream") == t[:-1]


def posts_kind(items, before=None):
    """What a channel puts out, from what was just listed: 'streams', 'videos' or 'both'. Kept as it was when the
    listing is empty (a quiet week says nothing new)."""
    kinds = {i.get("kind") or "stream" for i in items}
    if not kinds:
        return before
    return {frozenset({"stream"}): "streams", frozenset({"video"}): "videos"}.get(frozenset(kinds), "both")


def identify(plat, handle, url, st):
    """Confirm the account exists and get its canonical name/id. -> (info dict, problem or None)."""
    try:
        if plat == "twitch":
            got = twitch_api({"handle": handle, "platform": plat, "url": url}, st)
            if got:
                return got[2], None
        if plat == "youtube":
            pl, _ = _tab(url, "videos", 1)
            if not pl:
                pl, _ = _tab(url, "streams", 1)
        else:
            pl, _ = ytdlp_list(url + "/videos", 1)
        return {"channel_id": pl.get("channel_id") or pl.get("id"),
                "name": pl.get("channel") or pl.get("uploader") or pl.get("title")}, None
    except Exception as e:
        msg = friendly(e)
        return None, ("notfound" if msg.startswith("Could not find") else "other", msg)


# ------------------------------------------------------------------ scanning

def _settings(user_id):
    return db.get_settings(user_id)


def _min_seconds(st):
    try:
        return max(1, float(st.get("min_stream_minutes") or DEFAULT_MIN_MIN)) * 60
    except ValueError:
        return DEFAULT_MIN_MIN * 60


def _project_for(user_id, plat, ext_id):
    """A project the person already made from this video (so a manually added link is never processed twice)."""
    for p in db.q("SELECT id, source, status FROM projects WHERE user_id=? AND kind='url'", (user_id,)):
        k = video_key(p["source"])
        if k and k == (plat, ext_id):
            return p
    return None


def _upsert(creator, it):
    row = db.q("SELECT * FROM streams WHERE user_id=? AND platform=? AND ext_id=?",
               (creator["user_id"], creator["platform"], it["ext_id"]), one=True)
    if row:
        state = row["state"] if it["state"] == "unknown" and row["state"] in ("replay", "live", "upcoming") else it["state"]
        if state == "unknown" and (it["duration"] or row["duration"]) and creator["platform"] == "kick":
            state = "replay"             # a Kick video with a length is a past broadcast (Kick lists no others)
        fields = {"title": it["title"] if not it["title"].startswith("kick-vod video #") else row["title"],
                  "duration": it["duration"] or row["duration"], "state": state,
                  "started": it["started"] or row["started"], "url": clean_url(it["url"]) or row["url"],
                  "kind": it.get("kind") or row.get("kind") or "stream"}
        if row["status"] in ("live_wait", "upcoming") and it["state"] == "replay":
            fields["status"] = "found"
        db.update("streams", row["id"], **fields)
        return db.q("SELECT * FROM streams WHERE id=?", (row["id"],), one=True)
    status = {"live": "live_wait", "upcoming": "upcoming"}.get(it["state"], "found")
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, "
               "found, kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (creator["user_id"], creator["id"], creator["platform"], it["ext_id"], it["url"], it["title"],
                it["started"], it["duration"], it["state"], status, now(), it.get("kind") or "stream"))
    prior = _project_for(creator["user_id"], creator["platform"], it["ext_id"])
    if prior:        # already processed by hand: record the link, never queue it again
        db.update("streams", sid, project_id=prior["id"],
                  status="done" if prior["status"] == "done" else "processing")
    return db.q("SELECT * FROM streams WHERE id=?", (sid,), one=True)


def _watch_live(c, st):
    """Start watching a live creator (livewatch.py) unless that is switched off. -> True if a watch is running."""
    try:
        import livewatch
        return bool(livewatch.ensure(c, st, force=True))
    except Exception:
        traceback.print_exc()
        return False


DEFAULT_CLIP_SINCE = "2026-12-16"   # nothing that streamed before this Perth day is clipped automatically


def clip_since(st):
    """Unix time of 00:00 Perth on Settings > "Only clip streams from" (YYYY-MM-DD). Blank turns the cut-off off."""
    v = st.get("clip_since")
    v = DEFAULT_CLIP_SINCE if v is None else str(v).strip()
    if not v:
        return 0
    try:
        return datetime.strptime(v[:10], "%Y-%m-%d").replace(tzinfo=PERTH).timestamp()
    except ValueError:
        return datetime.strptime(DEFAULT_CLIP_SINCE, "%Y-%m-%d").replace(tzinfo=PERTH).timestamp()


def too_old(stream, st):
    """True for a replay that streamed before the cut-off day. Ones with no known start time are kept."""
    import rising
    return bool(stream.get("started") and stream["started"] < clip_since(st)) or rising.before_pick(stream)


MIN_TITLED = 3 * 60          # a campaign that picks videos by their title takes shorter ones too (not Shorts or teasers)


def title_rule(creator):
    """Words one of which must be in the title, when this creator's campaign only wants videos about one subject."""
    import campaigns
    return campaigns.title_words(creator.get("campaign_id"), creator.get("user_id"))


def long_enough(stream, st, words=()):
    return (stream["duration"] or 0) >= (min(MIN_TITLED, _min_seconds(st)) if words else _min_seconds(st))


def eligible(stream, st, words=()):
    return (stream["state"] == "replay" and long_enough(stream, st, words)
            and stream["status"] in ("found", "waiting_permission", "import_off"))


def to_clip(creator, rows, st):
    """Which of the replays just listed should be clipped: the newest one (as always), plus every other replay that
    started after you began tracking this creator. So if the Mac slept through two streams, both are clipped when it
    wakes, but adding a creator never back-fills their whole archive. Oldest first, so clips arrive in order."""
    import campaigns
    words = title_rule(creator)
    replays = [r for r in rows if r["state"] == "replay" and (not words or (r["started"] and campaigns.title_fits(words, r["title"])))]
    if not replays:
        return []
    since = (creator.get("created") or 0) - CATCHUP_GRACE_SEC
    newest = replays[0]
    pick = [r for r in replays if r["id"] == newest["id"] or (r["started"] and r["started"] >= since)]
    pick = [r for r in pick if eligible(r, st, words) and not too_old(r, st)]
    pick.sort(key=lambda r: r["started"] or 0)
    return pick


def daily_room(user_id, st):
    """False once today's clips (Perth day) reach Settings > maximum clips per day. 0 or blank = no limit."""
    try:
        cap = int(st.get("max_daily_clips") or 0)
    except ValueError:
        cap = 0
    if cap <= 0:
        return True
    day0 = datetime.now(PERTH).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n = db.q("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.created>=?",
             (user_id, day0), one=True)["n"]
    return n < cap


def scan_creator(cid, manual=False):
    """Check one creator now. Returns a short result dict. Safe to call from any thread; one scan per creator at a time."""
    with _busy_lock:
        if cid in _scan_busy:
            return {"busy": True}
        _scan_busy.add(cid)
    try:
        c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
        if not c:
            return {"error": "gone"}
        if c["status"] != "active" and not manual:
            return {"skipped": "paused"}
        st = _settings(c["user_id"])
        db.update("creators", cid, last_check=now(), last_status="checking")
        try:
            items, live, info = list_streams(c, st)
        except Exception as e:
            traceback.print_exc()
            fails = (c["fails"] or 0) + 1
            db.update("creators", cid, fails=fails, last_status="error", last_error=friendly(e),
                      next_retry=now() + backoff(fails) if fails <= 6 else None)
            return {"error": friendly(e)}
        fields = {"fails": 0, "last_ok": now(), "last_error": None, "next_retry": None,
                  "last_status": "live" if live else "ok", "verified": 1}
        if live:
            fields["last_live"] = now()
            watch = _watch_live(c, st)
            if c["last_status"] != "live" and now() - (c["last_live"] or 0) > JUST_ENDED_SEC:
                notify(c["user_id"], f"{c['name'] or c['handle']} just went live. " +
                       ("ClipForge is watching and will clip standout moments as they happen." if watch else
                        "ClipForge will clip the stream as soon as the replay is up."), "#/creators")
        kind = posts_kind(items, c.get("posts"))
        if kind:
            fields["posts"] = kind
        if info.get("channel_id") and not c["channel_id"]:
            fields["channel_id"] = str(info["channel_id"])
        if info.get("name") and (not c["name"] or c["name"] == c["handle"]):
            fields["name"] = info["name"]
        db.update("creators", cid, **fields)
        c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
        rows = [_upsert(c, it) for it in items if wanted(c, it.get("kind"))]
        queued = []
        import campaigns
        if campaigns.one_video(c["campaign_id"], c["user_id"]):
            # the creator's campaign is about one chosen video (clipped from the campaign itself): their other
            # streams and uploads are listed but not clipped for it
            return {"found": len(rows), "live": bool(live), "queued": None, "queued_all": [], "one_video": True}
        for cand in to_clip(c, rows, st):
            allowed = permissions.check(cid, campaign_id=c["campaign_id"])[0]
            linkable = permissions.link_import_ok(c)[0]
            if allowed and linkable and c["auto"] and (title_rule(c) or daily_room(c["user_id"], st)):
                pid = queue_stream(cand["id"])
                if pid:
                    queued.append(pid)
            elif allowed and linkable and c["auto"]:
                db.update("streams", cand["id"], status="found")        # today's clip limit reached: waits for you
            else:
                db.update("streams", cand["id"], status="waiting_permission" if not allowed
                          else "import_off" if not linkable else "found")
        return {"found": len(rows), "live": bool(live), "queued": queued[0] if queued else None, "queued_all": queued}
    finally:
        with _busy_lock:
            _scan_busy.discard(cid)


def scan_all(user_id=None, manual=False):
    q = "SELECT id FROM creators WHERE status='active'" + (" AND user_id=?" if user_id else "")
    out = {}
    for r in db.q(q, (user_id,) if user_id else ()):
        out[r["id"]] = scan_creator(r["id"], manual)
    return out


# ------------------------------------------------------------------ one streamer, several channels

def person_ids(creator_id):
    """This creator and the same streamer's other channels (Kick + Twitch + YouTube, added by name)."""
    c = db.q("SELECT id, user_id, person FROM creators WHERE id=?", (creator_id,), one=True)
    if not c or not c["person"]:
        return [creator_id]
    return [r["id"] for r in db.q("SELECT id FROM creators WHERE user_id=? AND person=?", (c["user_id"], c["person"]))]


def same_stream(s):
    """The same broadcast on another of this streamer's channels, if that one was already sent to be clipped. Streamers
    often go live on Kick, Twitch and YouTube at once, and the same moments must not be posted twice."""
    ids = [i for i in person_ids(s["creator_id"]) if i != s["creator_id"]]
    if not ids or not s["started"] or not s["duration"] or (s.get("kind") or "stream") != "stream":
        return None
    for o in db.q(f"SELECT s.* FROM streams s JOIN projects p ON p.id=s.project_id WHERE s.creator_id IN ({','.join('?' * len(ids))}) "
                  "AND p.status!='error' AND s.started IS NOT NULL AND s.duration>0 AND COALESCE(s.kind,'stream')='stream'", ids):
        both = min(s["started"] + s["duration"], o["started"] + o["duration"]) - max(s["started"], o["started"])
        if both >= 0.5 * min(s["duration"], o["duration"]):
            return o
    return None


# ------------------------------------------------------------------ handing streams to the clip pipeline

def queue_stream(sid, force_rights=False, manual=False):
    """Create the project for a stream (once) and start it. Returns the new project id, or None if it already has one
    (for manual=True: the existing project id, so the Process button opens it instead of starting a second analysis).
    Monitoring, the Process button and pasted links all hold queue_lock here, so two of them can never both start it."""
    import rules
    import pipeline
    with queue_lock:
        s = db.q("SELECT * FROM streams WHERE id=?", (sid,), one=True)
        if not s:
            return None
        if s["project_id"]:
            p = db.get_project(s["project_id"])
            if p:
                return p["id"] if manual else None
        prior = _project_for(s["user_id"], s["platform"], s["ext_id"])
        if prior:        # the same video was already started another way (pasted link, another creator entry)
            db.update("streams", sid, project_id=prior["id"],
                      status="done" if prior["status"] == "done" else "processing")
            return prior["id"] if manual else None
        c = db.q("SELECT * FROM creators WHERE id=?", (s["creator_id"],), one=True)
        if not c:
            return None
        if not manual and same_stream(s):
            db.update("streams", sid, status="same_stream", error=None)
            return None
        ctx = rules.context_for_creator(c)
        opts = rules.project_options(c["user_id"], ctx)
        try:
            import livewatch
            plan = livewatch.replay_plan(s, _settings(c["user_id"]))
        except Exception:
            traceback.print_exc()
            plan = None
        if plan and plan["skip"]:          # clipped while it was live: the replay isn't clipped a second time
            db.update("streams", sid, status="live_done", error=None)
            return None
        if plan:                           # partly watched live: the replay only fills in what was missed
            opts.update(cap_left=plan["cap_left"], skip_ranges=plan["skip_ranges"])
        pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, "
                   "creator_id, stream_id, campaign_id, profile_id, creator_name, platform) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (c["user_id"], s["title"], s["url"], "url", "queued", 0, "Waiting to start…", json.dumps(opts), now(),
                    c["id"], sid, ctx.get("campaign_id"), ctx.get("profile_id"), c["name"] or c["handle"], c["platform"]))
        db.update("streams", sid, project_id=pid, status="processing", error=None)
    # automatic finds wait behind things you started, and trending creators behind the ones you picked
    pipeline.submit(pipeline.run_project, pid, prio=1 if manual else 7 if c.get("found_by") == "rising" else 5)
    return pid


def queue_found(user_id=None):
    """Start every finished replay that was found but not clipped yet, for every creator you monitor, so nothing waits
    for a button press. Streams you deleted the clips of ("skipped"), live/upcoming ones, short ones and ones already
    started are left alone. Oldest first; the daily clip limit (Settings) still applies. Returns the new project ids."""
    q = ("SELECT s.* FROM streams s JOIN creators c ON c.id=s.creator_id WHERE c.status='active' AND s.state='replay' "
         "AND s.project_id IS NULL AND s.status IN ('found','waiting_permission','import_off') "
         "AND (c.track IS NULL OR c.track NOT IN ('streams','videos') OR (c.track='streams') = (COALESCE(s.kind,'stream')='stream'))")
    rows = db.q(q + (" AND s.user_id=?" if user_id else "") + " ORDER BY COALESCE(s.started, s.found)",
                (user_id,) if user_id else ())
    import campaigns
    started, full = [], set()
    for s in rows:
        cr = db.q("SELECT campaign_id, user_id FROM creators WHERE id=?", (s["creator_id"],), one=True) or {"user_id": s["user_id"]}
        words = title_rule(cr)
        if s["user_id"] in full and not words:
            continue
        st = _settings(s["user_id"])
        if not long_enough(s, st, words) or too_old(s, st):
            continue
        if words and not (s["started"] and campaigns.title_fits(words, s["title"])):
            continue                     # not what the campaign is about, or nobody knows whether it's new
        if campaigns.one_video(cr.get("campaign_id"), s["user_id"]):
            continue
        if not words and not daily_room(s["user_id"], st):     # few videos count, so these don't wait for tomorrow
            full.add(s["user_id"])
            continue
        pid = queue_stream(s["id"])
        if pid:
            started.append(pid)
    return started


def reconcile():
    """Bring stream rows in line with their projects; retry failures with a delay; tell the person when clips are ready.
    Called from several threads (each finished job, the monitor loop), so one at a time: no double alerts or retries."""
    with queue_lock:
        _reconcile()


def _reconcile():
    import pipeline
    for s in db.q("SELECT * FROM streams WHERE status IN ('processing','error') AND project_id IS NOT NULL"):
        p = db.get_project(s["project_id"])
        c = db.q("SELECT name, handle FROM creators WHERE id=?", (s["creator_id"],), one=True) or {}
        who = c.get("name") or c.get("handle") or "your creator"
        if not p:
            if s["status"] == "processing":
                db.update("streams", s["id"], status="skipped", project_id=None)
            continue
        if s["status"] == "processing" and p["status"] == "done":
            n = db.q("SELECT COUNT(*) AS n FROM clips WHERE project_id=?", (p["id"],), one=True)["n"]
            db.update("streams", s["id"], status="done", error=None)
            notify(s["user_id"], f"{n} clips ready to review from {who}: {s['title'][:80]}", f"#/p/{p['id']}")
        elif s["status"] == "processing" and p["status"] == "error":
            att = (s["attempts"] or 0) + 1
            if att < MAX_ATTEMPTS:
                db.update("streams", s["id"], status="error", attempts=att, error=p["error"],
                          next_try=now() + backoff(att, 300))
            else:
                db.update("streams", s["id"], status="error", attempts=att, error=p["error"], next_try=None)
                notify(s["user_id"], f"Gave up on a stream from {who} after {att} tries: {(p['error'] or '')[:120]}",
                       f"#/p/{p['id']}")
        elif s["status"] == "error" and s["next_try"] and s["next_try"] <= now() and (s["attempts"] or 0) < MAX_ATTEMPTS:
            if too_old(s, _settings(s["user_id"])):       # streamed before the cut-off day: not tried again
                db.update("streams", s["id"], next_try=None)
            elif p["status"] == "error":
                db.update("projects", p["id"], status="queued", progress=0, message="Trying again…", error=None)
                db.update("streams", s["id"], status="processing", next_try=None)
                pipeline.submit(pipeline.run_project, p["id"], prio=5)


def project_removed(pid):
    """The person deleted or cancelled a project: remember it, and never put that stream back in the queue by itself."""
    db.x("UPDATE streams SET status='skipped', project_id=NULL WHERE project_id=?", (pid,))


def retry_now(sid):
    s = db.q("SELECT * FROM streams WHERE id=?", (sid,), one=True)
    if s and s["project_id"]:
        db.update("streams", sid, attempts=0, next_try=now(), status="error")
        reconcile()


# ------------------------------------------------------------------ the daily schedule

def every_minutes(st):
    """How often each creator is checked through the day, in minutes (0 = only the daily check)."""
    v = str(st.get("scan_every") if st.get("scan_every") is not None else "").strip()
    if v == "":
        return DEFAULT_EVERY_MIN
    try:
        v = int(float(v))
    except ValueError:
        return DEFAULT_EVERY_MIN
    return v if v in EVERY_CHOICES else DEFAULT_EVERY_MIN


def interval_for(creator, st):
    """Seconds between checks for this creator, or None for once a day. Live (or ended within the last 3 hours):
    every 10 minutes, even when regular checks are set to once a day, so the replay is clipped soon after."""
    every = every_minutes(st)
    if not every:
        if creator.get("last_status") == "live" or now() - (creator.get("last_live") or 0) < JUST_ENDED_SEC:
            return LIVE_EVERY_MIN * 60
        return None
    if creator.get("last_status") == "live" or now() - (creator.get("last_live") or 0) < JUST_ENDED_SEC:
        every = min(every, LIVE_EVERY_MIN)
    return every * 60


def next_check(creator, st, ts=None):
    ts = ts or now()
    hour = _hour(st)
    daily = next_scan(ts, hour)
    iv = interval_for(creator, st)
    if creator.get("next_retry"):
        return creator["next_retry"]
    if iv:
        return min(daily, max(ts, (creator.get("last_check") or 0) + iv))
    return daily


def _hour(st):
    hour = st.get("scan_hour")
    return int(hour) if str(hour or "").isdigit() and 0 <= int(hour) <= 23 else DEFAULT_SCAN_HOUR


def due_creators(ts=None):
    """Active creators due a check: the daily check time has passed since their last check, their regular check
    (every 30 minutes by default, every 10 while they're live) has come round, or their retry time has arrived."""
    ts = ts or now()
    out = []
    for c in db.q("SELECT * FROM creators WHERE status='active'"):
        st = _settings(c["user_id"])
        sched = scheduled_before(ts, _hour(st))
        iv = interval_for(c, st)
        if c["next_retry"]:
            if c["next_retry"] <= ts:
                out.append(c["id"])
        elif (c["last_check"] or 0) < sched or (iv and ts - (c["last_check"] or 0) >= iv):
            out.append(c["id"])
    return out


_scanning = threading.Lock()


def _scan_due():
    """Check the creators that are due, one after another, in the background so a slow site never holds up
    automatic posting or the other once-a-minute jobs."""
    if not _scanning.acquire(blocking=False):
        return
    try:
        for cid in due_creators():
            try:
                scan_creator(cid)
            except Exception:
                traceback.print_exc()
    finally:
        _scanning.release()


def content_rewards_sweep():
    """Posted campaign clips go to Claude to submit, Claude's "Clip submitted" notes are read, and the 10-minutes-left
    reminders go out. Runs every minute before anything that can hold the monitor up: an update restarting the app,
    or the Review Queue redo after one (which can take longer than the whole 30-minute window)."""
    try:
        import campaigns
        import crsubmit
        campaigns.reminder_sweep(notify)
        crsubmit.auto_submit_sweep()
        crsubmit.inbox_sweep()
    except Exception:
        traceback.print_exc()


def tick():
    try:
        import keepawake
        keepawake.sync()         # stay awake on the charger while creators are followed (Mac only)
    except Exception:
        traceback.print_exc()
    content_rewards_sweep()  # first, and even while the Review Queue redo holds everything else: its window is only 30 min
    try:
        import pipeline
        if pipeline.REDO_HOLD.is_set():
            return           # the Review Queue is being redone: no checking creators or starting streams until it's done
    except Exception:
        traceback.print_exc()
    try:
        import autoupdate
        if autoupdate.sweep():
            return           # restarting into a new version in a few seconds: start nothing
    except Exception:
        traceback.print_exc()
    try:
        import fixposts
        fixposts.sweep()         # two posts that went up with wrong words are made again, once
    except Exception:
        traceback.print_exc()
    try:
        permissions.expiry_sweep(notify)
    except Exception:
        traceback.print_exc()
    try:
        import campaigninbox
        import publishing
        campaigninbox.sweep()     # campaigns Claude joined for you (it can't open ClipForge itself)
        publishing.retry_sweep()
        publishing.auto_sweep(notify)
    except Exception:
        traceback.print_exc()
    try:
        import autopost
        import triage
        autopost.sweep()          # 85+ clips with a caption the AI is sure about go to YouTube Shorts by themselves
        triage.sweep()            # clips that can't post by themselves get a new hook, or leave the Review Queue
    except Exception:
        traceback.print_exc()
    try:
        import bufferpost
        bufferpost.sweep()        # what went up on YouTube goes to TikTok too, when TikTok is connected through Buffer
    except Exception:
        traceback.print_exc()
    try:
        import postplan
        postplan.sweep()          # clips you picked and scheduled go up at their times
    except Exception:
        traceback.print_exc()
    try:
        import storage
        storage.posted_sweep()    # posted everywhere: its video leaves the Mac (last, so nothing above still needs it)
    except Exception:
        traceback.print_exc()
    threading.Thread(target=_scan_due, daemon=True).start()
    try:
        import livewatch
        threading.Thread(target=livewatch.poll, daemon=True, name="live-poll").start()   # creators who just went live
    except Exception:
        traceback.print_exc()
    try:
        import rising
        threading.Thread(target=rising.sweep, daemon=True, name="rising").start()        # streamers who are blowing up
    except Exception:
        traceback.print_exc()
    try:
        reconcile()
    except Exception:
        traceback.print_exc()
    try:
        queue_found()        # everything found is clipped automatically; no Process button
    except Exception:
        traceback.print_exc()


def _loop():
    time.sleep(20)       # let the app finish starting; a missed daily scan (Mac was asleep) runs now
    while True:
        try:
            tick()
        except Exception:
            traceback.print_exc()
        time.sleep(60)


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="monitor").start()
