"""Scout: official platform APIs for finding a creator's streams.

- YouTube Data API v3: uses your connected YouTube account (Publishing page) or a YouTube API key (Settings).
  The channel's uploads playlist, then the videos' live details: about 3 quota units per scan.
- Twitch Helix: in monitor.twitch_api (needs your Twitch app keys).
- Kick public API (api.kick.com/public/v1): live status and title with your Kick app keys. Kick's API has no list of
  past broadcasts, so replays still come from the channel page (yt-dlp), and only when link import is switched on.

Every function returns None when it has no credentials, so the caller can fall back. It never scrapes or guesses.
"""
import re
import time

import requests

import db

YT = "https://www.googleapis.com/youtube/v3"
KICK_API = "https://api.kick.com/public/v1"
KICK_TOKEN = "https://id.kick.com/oauth/token"
_kick = {"tok": None, "exp": 0, "key": None}


class ScoutError(RuntimeError):
    pass


def _iso_dur(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m or not any(m.groups()):
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def _iso(s):
    from datetime import datetime
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _yt_auth(user_id, st):
    """-> (params, headers) for the Data API, or None if neither an API key nor a connected account is set up."""
    if st.get("yt_api_key"):
        return {"key": st["yt_api_key"]}, {}
    if db.get_connection(user_id, "youtube"):
        import publish
        try:
            return {}, {"Authorization": "Bearer " + publish.fresh_token("youtube", user_id, st)}
        except Exception:
            return None
    return None


def _yt_get(path, params, auth):
    p, h = auth
    r = requests.get(f"{YT}/{path}", params={**params, **p}, headers=h, timeout=20)
    if r.status_code == 403 and "quota" in r.text.lower():
        raise ScoutError("YouTube's daily API quota is used up. Scans continue tomorrow.")
    if r.status_code >= 400:
        try:
            msg = r.json()["error"]["message"]
        except Exception:
            msg = r.text[:200]
        raise ScoutError(f"YouTube API: {msg}")
    return r.json()


def youtube(creator, st, user_id):
    """-> (items, live_now, info) or None. Items are past and current live streams and ordinary uploads, newest first."""
    auth = _yt_auth(user_id, st)
    if not auth:
        return None
    cid = creator.get("channel_id") or ""
    q = {"id": cid} if cid.startswith("UC") else {"forHandle": "@" + (creator.get("handle") or "").lstrip("@")}
    ch = (_yt_get("channels", {"part": "contentDetails,snippet", **q}, auth).get("items") or [])
    if not ch:
        raise ScoutError("Could not find that channel on YouTube.")
    ch = ch[0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = _yt_get("playlistItems", {"part": "contentDetails", "playlistId": uploads, "maxResults": 15}, auth)
    ids = [x["contentDetails"]["videoId"] for x in pl.get("items") or []]
    items, live = [], False
    if ids:
        vids = _yt_get("videos", {"part": "snippet,contentDetails,liveStreamingDetails", "id": ",".join(ids)}, auth)
        for v in vids.get("items") or []:
            lsd = v.get("liveStreamingDetails") or {}
            state = v["snippet"].get("liveBroadcastContent")
            if not lsd:                        # an ordinary upload (podcasts, vlogs): clipped just like a finished stream
                items.append({"ext_id": v["id"], "url": f"https://www.youtube.com/watch?v={v['id']}",
                              "title": v["snippet"].get("title") or "Untitled video",
                              "started": _iso(v["snippet"].get("publishedAt")),
                              "duration": _iso_dur(v["contentDetails"].get("duration")), "state": "replay",
                              "kind": "video"})
                continue
            if state == "live":
                live = True
                st_ = "live"
            elif state == "upcoming":
                st_ = "upcoming"
            else:
                st_ = "replay"
            items.append({"ext_id": v["id"], "url": f"https://www.youtube.com/watch?v={v['id']}",
                          "title": v["snippet"].get("title") or "Untitled stream",
                          "started": _iso(lsd.get("actualStartTime") or lsd.get("scheduledStartTime") or v["snippet"].get("publishedAt")),
                          "duration": _iso_dur(v["contentDetails"].get("duration")) if st_ == "replay" else None, "state": st_,
                          "kind": "stream"})
    items.sort(key=lambda i: i["started"] or 0, reverse=True)
    return items, live, {"channel_id": ch["id"], "name": ch["snippet"].get("title"), "via": "YouTube Data API"}


def _kick_headers(st):
    cid, sec = st.get("kick_client_id"), st.get("kick_client_secret")
    if not (cid and sec):
        return None
    if _kick["tok"] and _kick["exp"] > time.time() + 60 and _kick["key"] == cid:
        return {"Authorization": "Bearer " + _kick["tok"]}
    r = requests.post(KICK_TOKEN, timeout=20, data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec})
    if r.status_code >= 400:
        raise ScoutError("Kick refused your app keys. Check the client ID and secret in Settings.")
    j = r.json()
    _kick.update(tok=j["access_token"], exp=time.time() + int(j.get("expires_in") or 3600), key=cid)
    return {"Authorization": "Bearer " + j["access_token"]}


def kick(creator, st):
    """Live status from Kick's official API. -> {"live", "title", "started", "viewers", "channel_id", "name"} or None."""
    hd = _kick_headers(st)
    if not hd:
        return None
    slug = (creator.get("handle") or "").lstrip("@").lower()
    r = requests.get(f"{KICK_API}/channels", params={"slug": slug}, headers=hd, timeout=20)
    if r.status_code >= 400:
        raise ScoutError(f"Kick API: HTTP {r.status_code}")
    data = r.json().get("data") or []
    if not data:
        raise ScoutError("Could not find that channel on Kick.")
    c = data[0]
    s = c.get("stream") or {}
    return {"live": bool(s.get("is_live")), "title": c.get("stream_title"), "started": _iso(s.get("start_time")) if s.get("is_live") else None,
            "viewers": s.get("viewer_count"), "channel_id": str(c.get("broadcaster_user_id") or ""), "name": c.get("slug"),
            "via": "Kick API"}


def status(user_id, st):
    """Which official APIs are set up, for the dashboard."""
    return {"youtube": "api_key" if st.get("yt_api_key") else "account" if db.get_connection(user_id, "youtube") else None,
            "twitch": bool(st.get("twitch_client_id") and st.get("twitch_client_secret")),
            "kick": bool(st.get("kick_client_id") and st.get("kick_client_secret"))}
