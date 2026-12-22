"""Find a streamer's own Kick, Twitch and YouTube channels from just their name (Creator Management > "Add by name").

Clips from a tracked creator can be posted by themselves, so a fan page, clips channel or impostor must never be added
by mistake. Every channel found is therefore one of:
  sure    added straight away. It needs real proof that the channel is theirs:
            - another channel that is surely theirs links to it, or
            - the platform verified it (YouTube or Kick tick, Twitch partner), it has a big following, the name is
              exactly right, and no other channel with that name comes close. A short name ("Lacy") could be several
              people, so there two such channels on different platforms must also link to each other or to the same place.
  maybe   shown with its follower count, and added only when you press Add.
Channels that only look similar, and clips/fan pages, are left out.

Where it looks: YouTube's channel search (yt-dlp), and Twitch's and Kick's public channel look-ups (the same ones yt-dlp
uses). A platform that can't be reached is reported as not checked, never as "not found".
"""
import re
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import quote, unquote

import requests

PLATFORMS = ("kick", "twitch", "youtube")
NAMES = {"kick": "Kick", "twitch": "Twitch", "youtube": "YouTube"}
TWITCH_GQL = "https://gql.twitch.tv/gql"
TWITCH_WEB_CLIENT = "ue6666qo983tsx6so1t0vnawi233wa"     # the public client id yt-dlp uses
BIG = {"youtube": 100_000, "twitch": 50_000, "kick": 10_000}     # followers a verified channel needs to count as proof
SMALL = 1000                      # below this a channel nobody vouches for isn't worth showing
RIVAL = 0.2                       # another channel with the same name and this share of the followers = can't be sure
QUIET_DAYS = 180                  # a Kick or Twitch channel that hasn't streamed for this long isn't added by itself
MAX_MAYBE = 3                     # uncertain channels shown per platform

_FAN = re.compile(r"(?<!e)clip|fans\b|\bfan\b|fan ?page|highlight|archive|\bvods?\b|\bdaily\b|\bmoments?\b|\bupdates?\b|compilation|"
                  r"unofficial|parody|\bedits?\b|\bnews\b|best ?of|reuploads?", re.I)
_AFFIX = re.compile(r"^(?:the|real|its|itz|official|iam)|(?:live|tv|official|streams?|gaming|yt|ttv|real)$")


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def core(s):
    """A name without the usual extras: 'KaiCenatLive' -> 'kaicenat'."""
    n = norm(s)
    for _ in range(2):
        m = _AFFIX.sub("", n)
        if len(m) >= 3:
            n = m
    return n


def split_names(text):
    """'Kai Cenat, Speed\\nxQc' -> ['Kai Cenat', 'Speed', 'xQc'] (repeats dropped)."""
    out, seen = [], set()
    for t in re.split(r"[,;\n]+", text or ""):
        t = re.sub(r"\s+", " ", t).strip(" \t-•*\"'")
        if norm(t) and norm(t) not in seen:
            seen.add(norm(t))
            out.append(t[:80])
    return out


def who(name):
    """-> (the name to look for, every way it's written). Nicknames ClipForge knows ('Speed') become the full name."""
    import captions
    name = name.strip().lstrip("@")
    canon = captions._canon(name)
    if not canon:
        return name, [name]
    known = [canon] + captions.STREAMERS[canon][1]
    # a nickname that doesn't belong to one person ("Max", "Chris") only helps to search, it isn't a channel name
    return canon, [a for a in known if a not in captions._AMBIGUOUS or norm(a) == norm(canon)]


# nicknames in the streamer list that plenty of other streamers go by too
_NICKNAMES = {"max", "chris", "jack", "ray", "tim", "davis", "jimmy", "kyle", "duke", "bruce", "case", "agent", "jason",
              "doc", "rae", "neon", "steiny"}


# ------------------------------------------------------------------ the platforms

def _acc(platform, handle, name, followers=None, verified=False, channel_id=None, links=(), last_live=None, live=False):
    handle = str(handle or "").lstrip("@")
    if platform == "youtube":
        url = f"https://www.youtube.com/@{handle}" if handle else f"https://www.youtube.com/channel/{channel_id}"
        handle = "@" + handle if handle else channel_id
    else:
        handle = handle.lower()
        url = f"https://www.twitch.tv/{handle}" if platform == "twitch" else f"https://kick.com/{handle}"
    return {"platform": platform, "handle": handle, "url": url, "name": str(name or "").strip() or handle.lstrip("@"),
            "followers": followers, "verified": bool(verified), "channel_id": str(channel_id) if channel_id else None,
            "links": [x for x in links if x], "last_live": last_live, "live": bool(live)}


def _ts(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00").replace(" ", "T", 1))
        return t.timestamp()
    except ValueError:
        return None


def _tab_info(url):
    import monitor
    pl, _ = monitor._tab(url, "videos", 1)
    if not pl:
        pl, _ = monitor._tab(url, "streams", 1)
    return pl


def youtube_channel(ref):
    """One YouTube channel by @handle or channel id -> account or None."""
    base = f"https://www.youtube.com/channel/{ref}" if re.fullmatch(r"UC[\w-]{22}", ref) else f"https://www.youtube.com/@{ref.lstrip('@')}"
    try:
        d = _tab_info(base)
    except Exception as e:
        if any(k in str(e).lower() for k in ("404", "not found", "does not exist")):
            return None
        raise
    if not d:
        return None
    return _acc("youtube", d.get("uploader_id"), d.get("channel") or d.get("uploader"), d.get("channel_follower_count"),
                d.get("channel_is_verified"), d.get("channel_id"))


def youtube_search(name):
    """YouTube's search, channels only."""
    import monitor
    url = f"https://www.youtube.com/results?search_query={quote(name)}&sp=EgIQAg%3D%3D"
    _, ents = monitor.ytdlp_list(url, 10)
    return [_acc("youtube", e.get("uploader_id"), e.get("channel") or e.get("title"), e.get("channel_follower_count"),
                 e.get("channel_is_verified"), e.get("channel_id") or e.get("id"))
            for e in ents if str(e.get("channel_id") or e.get("id") or "").startswith("UC")]


_TW_FIELDS = ("id login displayName followers{totalCount} roles{isPartner} stream{id} lastBroadcast{startedAt} "
              "channel{socialMedias{url}}")


def _twitch(query, variables):
    r = requests.post(TWITCH_GQL, json={"query": query, "variables": variables}, timeout=20,
                      headers={"Client-ID": TWITCH_WEB_CLIENT})
    r.raise_for_status()
    j = r.json()
    if not j.get("data"):
        raise RuntimeError(f"Twitch: {str(j.get('errors') or j)[:200]}")
    return j["data"]


def _tw_acc(u):
    return _acc("twitch", u["login"], u.get("displayName"), (u.get("followers") or {}).get("totalCount"),
                (u.get("roles") or {}).get("isPartner"), u.get("id"),
                [s.get("url") for s in ((u.get("channel") or {}).get("socialMedias") or [])],
                _ts((u.get("lastBroadcast") or {}).get("startedAt")), u.get("stream"))


def twitch_logins(logins):
    logins = [x for x in dict.fromkeys(logins) if re.fullmatch(r"\w{2,25}", x)]
    if not logins:
        return []
    d = _twitch("query($l:[String!]){users(logins:$l){%s}}" % _TW_FIELDS, {"l": logins})
    return [_tw_acc(u) for u in d.get("users") or [] if u]


def twitch_search(name):
    d = _twitch("query($q:String!){searchUsers(userQuery:$q,first:10){edges{node{%s}}}}" % _TW_FIELDS, {"q": name})
    return [_tw_acc(e["node"]) for e in ((d.get("searchUsers") or {}).get("edges") or []) if e.get("node")]


def _kick_get(url):
    from curl_cffi import requests as creq         # Kick only answers browsers; this is what yt-dlp does too
    r = creq.get(url, impersonate="chrome", timeout=20)
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise RuntimeError(f"Kick answered HTTP {r.status_code}")
    return r.json()


def kick_channel(slug):
    d = _kick_get(f"https://kick.com/api/v2/channels/{quote(slug)}")
    if not d or not d.get("slug"):
        return None
    u = d.get("user") or {}
    links = [f"https://www.youtube.com/{_yt_path(u['youtube'])}" if u.get("youtube") else None]
    ls = d.get("livestream") or {}
    return _acc("kick", d["slug"], u.get("username"), int(d.get("followers_count") or 0), d.get("verified"), d.get("id"),
                links, None, ls.get("is_live"))


def kick_search(name):
    """Kick's own search box -> the closest few, each looked up for its follower count and links."""
    d = _kick_get(f"https://kick.com/api/search?searched_word={quote(name)}") or {}
    slugs = [c["slug"] for c in d.get("channels") or [] if c.get("slug") and not c.get("is_banned")]
    near = [s for s in slugs if core(name) in norm(s)][:4]
    return [a for a in map(kick_channel, near) if a]


def kick_last_live(slug):
    """When their newest replay on Kick started, or None if it lists none (Kick deletes old ones)."""
    d = _kick_get(f"https://kick.com/api/v2/channels/{quote(slug)}/videos") or []
    return max([t for t in (_ts(v.get("start_time") or v.get("created_at")) for v in d if isinstance(v, dict)) if t], default=None)


def _yt_path(v):
    v = str(v).strip().split("youtube.com/")[-1].strip("/")
    return v if v.startswith(("@", "channel/", "c/", "user/")) else "channel/" + v if re.fullmatch(r"UC[\w-]{22}", v) else "@" + v


# ------------------------------------------------------------------ deciding which ones are theirs

def _key(v):
    v = str(v or "").strip().lstrip("@")
    return v if re.fullmatch(r"UC[\w-]{22}", v) else v.lower()


def link_target(url):
    """A link on someone's channel -> (platform, handle or channel id), or None if it isn't a channel link."""
    m = re.search(r"(?:^|//|\.)(youtube\.com|twitch\.tv|kick\.com)/([^?#\s]+)", unquote(str(url or "")), re.I)
    if not m:
        return None
    host, parts = m.group(1).lower(), [p for p in m.group(2).split("/") if p]
    if not parts:
        return None
    if host == "youtube.com":
        if parts[0].startswith("@"):
            return "youtube", _key(parts[0])
        if parts[0] == "channel" and len(parts) > 1:
            return "youtube", _key(parts[1])
        return None                                     # videos, playlists, and old /c/ names that can't be matched
    if parts[0].lower() in ("videos", "directory", "video", "categories", "search", "auth", "p", "downloads"):
        return None
    return ("twitch" if host == "twitch.tv" else "kick"), _key(parts[0])


def _is(a, target):
    return a["platform"] == target[0] and target[1] in (_key(a["handle"]), a["channel_id"])


def looks_fan(a, wanted):
    text = f"{a['name']} {a['handle']}"
    # fan pages dodge name rules by writing "CIips" with a capital i
    return bool(_FAN.search(text) or _FAN.search(text.replace("I", "l"))) and not _FAN.search(wanted)


def _named(a, spell):
    """2 = named exactly like them, 1 = with the usual extras (Live, TV, the...), 0 = another name."""
    mine = {norm(a["name"]), norm(a["handle"])}
    if mine & {norm(s) for s in spell}:
        return 2
    return 1 if {core(x) for x in mine} & {core(s) for s in spell} else 0


def decide(accounts, name, spell, known=(), now=None):
    """Sort what was found into sure and maybe. `known`: [(platform, handle)] already known to be theirs. Adds 'sure' and 'why' to each account; returns the ones worth showing."""
    now = now or time.time()
    uniq = {}
    for a in accounts:
        k = (a["platform"], a["channel_id"] or _key(a["handle"]))
        if k in uniq:                                   # found twice: keep the fuller answer
            for f, v in a.items():
                if v and not uniq[k].get(f):
                    uniq[k][f] = v
        else:
            uniq[k] = dict(a)
    accs = [a for a in uniq.values() if not looks_fan(a, name)]
    import captions
    listed = name in captions.STREAMERS
    nicks = {norm(x) for x in captions.STREAMERS[name][1]} if listed else set()
    distinctive = " " in name.strip() or len(norm(name)) >= 8
    for a in accs:
        a["match"], a["sure"], a["why"] = _named(a, spell), False, ""
        if not a["match"] and norm(a["handle"]) in nicks and a["verified"] and (a["followers"] or 0) >= BIG[a["platform"]]:
            a["match"] = 1                              # Duke Dennis is just "duke" on Twitch: shown, never assumed
    def solid(a):
        rivals = [b for b in accs if b is not a and b["platform"] == a["platform"] and b["match"] == 2
                  and (b["followers"] or 0) >= RIVAL * (a["followers"] or 0)]
        return a["match"] == 2 and a["verified"] and (a["followers"] or 0) >= BIG[a["platform"]] and not rivals

    known = {(p, _key(h)) for p, h in known}
    for a in accs:
        if any(_is(a, t) for t in known):
            a["sure"], a["match"], a["why"] = True, a["match"] or 1, "Already known to be theirs"
    strong = [a for a in accs if solid(a)]
    for a in strong:
        ta = set(filter(None, map(link_target, a["links"])))
        agree = [b for b in strong if b["platform"] != a["platform"] and
                 (any(_is(b, t) for t in ta) or any(_is(a, t) or t in ta for t in map(link_target, b["links"]) if t))]
        # one of the streamers ClipForge knows, under exactly their name, with over a million followers (Jynxzi, Ninja)
        star = listed and norm(a["handle"]) == norm(name) and a["followers"] >= 1_000_000
        if not a["sure"] and (distinctive or agree or star):
            a["sure"] = True
            a["why"] = (f"Verified by {NAMES[a['platform']]}, exact name" if distinctive or not agree
                        else f"Verified, and matches their {NAMES[agree[0]['platform']]} channel")
    grew = True
    while grew:                                         # a channel that is surely theirs vouches for the ones it links to
        grew = False
        for a in [x for x in accs if x["sure"]]:
            for t in filter(None, map(link_target, a["links"])):
                for b in accs:
                    if not b["sure"] and _is(b, t) and b["match"]:
                        b["sure"], b["why"] = True, f"Linked from their {NAMES[a['platform']]} channel"
                        grew = True
    out = []
    top = max([a["followers"] or 0 for a in accs if a["sure"]], default=0)
    for plat in PLATFORMS:
        mine = sorted((a for a in accs if a["platform"] == plat), key=lambda a: (-a["sure"], -a["match"], -(a["followers"] or 0)))
        # once theirs is known, only a verified, big one can be a second channel of theirs; the rest are lookalikes.
        # An unverified channel with a sliver of the following they have elsewhere is someone using their name.
        has = any(a["sure"] for a in mine)
        maybe = [a for a in mine if not a["sure"] and a["match"] and (a["followers"] or 0) >= SMALL
                 and (a["verified"] and (not has or a["followers"] >= BIG[plat]) or not has and a["followers"] >= 0.01 * top)][:MAX_MAYBE]
        for a in maybe:
            a["why"] = ("Another channel has the same name" if sum(b["match"] == 2 for b in mine) > 1 and a["match"] == 2
                        else "Nothing confirms this one is theirs")
        for a in (x for x in mine if x["sure"]):
            if plat != "youtube" and not a["live"] and a["last_live"] and now - a["last_live"] > QUIET_DAYS * 86400:
                a["sure"], a["why"] = False, f"Theirs, but no stream since {time.strftime('%B %Y', time.gmtime(a['last_live']))}"
                a["quiet"] = True
            out.append(a)
        out += maybe
    return out


def find(name, known=()):
    """-> {"name", "accounts": [...], "failed": [platforms that couldn't be checked]}. Each account has platform, handle,
    url, channel_id, name, followers, verified, and "sure": True (theirs, safe to add without asking) or False (not
    sure; "why" says what's missing, never add it unasked). `known`: [(platform, handle)] you already know are theirs."""
    full, spell = who(name)
    slugs = [re.sub(r"[^\w-]", "", s).lower() for s in spell] + [re.sub(r"\s+", "_", s.strip()).lower() for s in spell]
    import captions
    slugs += [norm(x) for x in (captions.STREAMERS[full][1] if full in captions.STREAMERS else [])]
    slugs = [s for s in dict.fromkeys(slugs) if s][:8]
    tail = [s + x for s in slugs[:1] for x in ("tv", "live")]
    jobs = {("youtube", "search"): lambda: youtube_search(full),
            ("kick", "search"): lambda: kick_search(full),
            ("twitch", "search"): lambda: twitch_search(full),
            ("twitch", "logins"): lambda: twitch_logins(slugs + tail)}
    for s in slugs[:5] + tail:
        jobs[("kick", s)] = lambda s=s: [a for a in [kick_channel(s)] if a]
    accounts, failed = [], set()

    def run(items):
        with ThreadPoolExecutor(4) as ex:
            futs = {k: ex.submit(fn) for k, fn in items.items()}
        for (plat, _), f in futs.items():
            try:
                yield plat, f.result()
            except Exception:
                traceback.print_exc()
                failed.add(plat)
    for _, got in run(jobs):
        accounts.extend(got)
    # channels their own channels link to, which the searches didn't bring up
    first = decide(accounts, full, spell, known)
    refs = {(p, _key(h)) for p, h in known} | {t for a in first if a["sure"] for t in map(link_target, a["links"]) if t}
    refs = [t for t in refs if not any(_is(a, t) for a in accounts)][:6]
    look = {"youtube": lambda r: [youtube_channel(r)], "twitch": lambda r: twitch_logins([r]), "kick": lambda r: [kick_channel(r)]}
    for _, got in run({(p, r): (lambda p=p, r=r: look[p](r)) for p, r in refs}):
        accounts.extend(a for a in got if a)
    for a in accounts:
        if a["platform"] == "kick" and not a["live"] and _named(a, spell):
            try:
                a["last_live"] = kick_last_live(a["handle"])
            except Exception:
                traceback.print_exc()
    out = decide(accounts, full, spell, known)
    if not known and norm(name) in _NICKNAMES and norm(name) != norm(full):
        for a in out:                                    # "Max" may well be another Max: you say if it's who you meant
            if a["sure"]:
                a["sure"], a["why"] = False, f"Is this the {name.strip()} you mean?"
    return {"name": full, "accounts": out, "failed": sorted(failed)}
