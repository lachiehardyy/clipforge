"""
Publishing: link YouTube / TikTok accounts (OAuth) and upload clips.

You bring your own developer credentials (see README) - that's what keeps this free and unlimited.
"""
import math
import os
import re
import time
from datetime import datetime
from urllib.parse import urlencode

import requests

import db

YT_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
YT_TOKEN = "https://oauth2.googleapis.com/token"
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]

TT_AUTH = "https://www.tiktok.com/v2/auth/authorize/"
TT_API = "https://open.tiktokapis.com"
TT_SCOPES = ["user.info.basic", "video.publish", "video.upload"]

PLATFORMS = {
    "youtube": {"label": "YouTube", "id_key": "yt_client_id", "secret_key": "yt_client_secret"},
    "tiktok": {"label": "TikTok", "id_key": "tt_client_key", "secret_key": "tt_client_secret"},
}


class PublishError(Exception):
    pass


class TryLater(Exception):
    """The service is busy or out of reach for now, and nothing was posted: worth another try later."""


class NothingSent(TryLater):
    """The connection failed before the service had anything of the video, so trying again can't post it twice."""


# The connection was lost for good after the upload had begun. publishing.cutoff_sweep then looks on the channel whether it got there.
CUT_OFF = "may or may not have reached YouTube"
NOT_UP = "cut"                  # publishes.stage once that look showed it isn't there
RESUME_WAIT = (5, 20, 60, 120)  # seconds before each new go at an upload that was cut off


# YouTube takes only so many videos from a channel in a day (it doesn't say how many) and refuses the rest before anything is
# uploaded. The clip is fine, and goes up once YouTube takes videos again.
FULL = "exceeded the number of videos they may upload"


def _err(r, what):
    try:
        j = r.json()
    except Exception:
        j = {}
    j = j if isinstance(j, dict) else {}
    e = j.get("error")
    if isinstance(e, dict):
        msg = e.get("message")
    elif isinstance(e, str):
        msg = j.get("error_description") or e
    else:
        msg = j.get("message")
    raise PublishError(f"{what} failed ({r.status_code}): {msg or r.text[:300]}")


def redirect_uri(settings, platform, port):
    base = (settings.get("public_url") or f"http://localhost:{port}").rstrip("/")
    return f"{base}/oauth/{platform}/callback"


def credentials(settings, platform):
    p = PLATFORMS[platform]
    cid, sec = settings.get(p["id_key"]), settings.get(p["secret_key"])
    if not cid or not sec:
        raise PublishError(f"Add your {p['label']} developer credentials first (Connections page).")
    return cid, sec


# ---------------------------------------------------------------- OAuth

def auth_url(platform, settings, redirect, state):
    cid, _ = credentials(settings, platform)
    if platform == "youtube":
        return YT_AUTH + "?" + urlencode({
            "client_id": cid, "redirect_uri": redirect, "response_type": "code",
            "scope": " ".join(YT_SCOPES), "access_type": "offline", "prompt": "consent", "state": state})
    return TT_AUTH + "?" + urlencode({
        "client_key": cid, "redirect_uri": redirect, "response_type": "code",
        "scope": ",".join(TT_SCOPES), "state": state})


def finish_oauth(platform, user_id, settings, code, redirect):
    cid, sec = credentials(settings, platform)
    if platform == "youtube":
        r = requests.post(YT_TOKEN, data={"code": code, "client_id": cid, "client_secret": sec,
                                          "redirect_uri": redirect, "grant_type": "authorization_code"}, timeout=30)
        if not r.ok:
            _err(r, "YouTube sign-in")
        t = r.json()
        name = yt_channel_name(t["access_token"])
        db.save_connection(user_id, "youtube", name, t["access_token"], t.get("refresh_token"),
                           time.time() + t.get("expires_in", 3600) - 60)
    else:
        r = requests.post(f"{TT_API}/v2/oauth/token/", data={
            "client_key": cid, "client_secret": sec, "code": code, "grant_type": "authorization_code",
            "redirect_uri": redirect}, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        j = r.json() if r.content else {}
        if not r.ok or "access_token" not in j:
            _err(r, "TikTok sign-in")
        name = tiktok_name(j["access_token"]) or "TikTok account"
        db.save_connection(user_id, "tiktok", name, j["access_token"], j.get("refresh_token"),
                           time.time() + j.get("expires_in", 86400) - 60, {"open_id": j.get("open_id")})


def fresh_token(platform, user_id, settings):
    """Return a valid access token, refreshing it if it has expired."""
    conn = db.get_connection(user_id, platform)
    if not conn:
        raise PublishError(f"{PLATFORMS[platform]['label']} isn't connected.")
    if conn["access_token"] and (conn["expires_at"] or 0) > time.time() + 30:
        return conn["access_token"]
    if not conn["refresh_token"]:
        raise PublishError(f"Your {PLATFORMS[platform]['label']} connection expired. Reconnect it.")
    cid, sec = credentials(settings, platform)
    if platform == "youtube":
        r = requests.post(YT_TOKEN, data={"client_id": cid, "client_secret": sec,
                                          "refresh_token": conn["refresh_token"], "grant_type": "refresh_token"},
                          timeout=30)
        if not r.ok:
            _err(r, "YouTube token refresh")
        t = r.json()
        db.save_connection(user_id, "youtube", conn["account"], t["access_token"], conn["refresh_token"],
                           time.time() + t.get("expires_in", 3600) - 60)
        return t["access_token"]
    r = requests.post(f"{TT_API}/v2/oauth/token/", data={
        "client_key": cid, "client_secret": sec, "grant_type": "refresh_token",
        "refresh_token": conn["refresh_token"]}, timeout=30)
    j = r.json() if r.content else {}
    if not r.ok or "access_token" not in j:
        _err(r, "TikTok token refresh")
    db.save_connection(user_id, "tiktok", conn["account"], j["access_token"], j.get("refresh_token", conn["refresh_token"]),
                       time.time() + j.get("expires_in", 86400) - 60, {"open_id": j.get("open_id")})
    return j["access_token"]


# ---------------------------------------------------------------- YouTube

def yt_channel_name(token):
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                         headers={"Authorization": f"Bearer {token}"}, timeout=20)
        items = r.json().get("items", [])
        return items[0]["snippet"]["title"] if items else "YouTube channel"
    except Exception:
        return "YouTube channel"


def youtube_video_id(url):
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", url or "")
    return m.group(1) if m else None


def youtube_exists(token, vid):
    """Can people still see this video on YouTube? (needs only the read-only permission ClipForge already has)
    -> True/False, or None when YouTube couldn't be asked.
    A post Lachie had deleted, whose public page was gone, still counted as existing here (22 December 2026). So a video
    whose public page doesn't exist is gone, whatever this account is told."""
    there, api, page = None, None, None
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", params={"part": "status", "id": vid},
                         headers={"Authorization": f"Bearer {token}"}, timeout=20)
        api = r.status_code
        if r.ok:
            items = r.json().get("items")
            s = (items[0].get("status") or {}) if items else {}
            there = bool(items) and s.get("uploadStatus") not in ("deleted", "rejected", "failed") \
                and s.get("privacyStatus") != "private"
            api = f"{api} {s.get('uploadStatus')} {s.get('privacyStatus')}" if items else f"{api} not listed"
    except Exception as e:
        api = type(e).__name__
    if there is False:
        return False
    try:
        pub = requests.get("https://www.youtube.com/oembed", timeout=20,
                           params={"format": "json", "url": "https://www.youtube.com/watch?v=" + vid})
        page = pub.status_code
        there = False if page == 404 else there
    except Exception as e:
        page = type(e).__name__
    print(f"old post {vid}: YouTube says {api}, public page {page}")      # in server.log, to see why a repost waits
    return there


def youtube_upload(token, path, title, description, privacy="private", tags=None, paid=False):
    size = os.path.getsize(path)
    if "#shorts" not in description.lower():
        description = (description + "\n\n#Shorts").strip()
    meta = {
        "snippet": {"title": title[:100] or "Untitled", "description": description[:4900],
                    "tags": tags or [], "categoryId": "22"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    if paid:                     # YouTube's rule for clips you're paid for: it shows "Includes paid promotion"
        meta["paidProductPlacementDetails"] = {"hasPaidProductPlacement": True}
    try:
        r = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": "snippet,status" + (",paidProductPlacementDetails" if paid else "")},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
            json=meta, timeout=60)
    except (requests.ConnectionError, requests.Timeout) as e:
        raise NothingSent(str(e))          # this only asks for an upload address: no video is made yet
    if not r.ok:
        _err(r, "YouTube upload start")
    loc = r.headers.get("Location")
    if not loc:
        raise PublishError("YouTube didn't return an upload address.")
    r2 = _send_video(loc, path, size)
    if not r2.ok:
        _err(r2, "YouTube upload")
    vid = r2.json().get("id")
    return vid, f"https://youtube.com/shorts/{vid}"


def _send_video(loc, path, size):
    """Send the file to YouTube's upload address. When the connection is lost (the Mac went to sleep, say), ask YouTube how
    much it has and send only the rest, so a cut-off upload carries on and never becomes a second video. -> YouTube's answer"""
    at, lost = 0, None
    for wait in (0, *RESUME_WAIT):
        time.sleep(wait)
        try:
            if lost:
                r = requests.put(loc, headers={"Content-Length": "0", "Content-Range": f"bytes */{size}"}, timeout=60)
                if r.status_code != 308:
                    if r.ok:
                        return r                 # it had everything: only its answer got lost
                    if r.status_code >= 500:
                        continue
                    break                        # this upload address no longer works
                m = re.search(r"-(\d+)$", r.headers.get("Range") or "")
                at = int(m.group(1)) + 1 if m else 0
            head = {"Content-Length": str(size - at), "Content-Type": "video/mp4"}
            if at:
                head["Content-Range"] = f"bytes {at}-{size - 1}/{size}"
            with open(path, "rb") as f:
                f.seek(at)
                r = requests.put(loc, data=f, headers=head, timeout=900)
            if r.status_code < 500 and r.status_code != 308:
                return r
            lost = requests.ConnectionError(f"YouTube answered {r.status_code}")
        except requests.RequestException as e:
            lost = e
    raise lost


def youtube_sent_since(token, since):
    """Every video on the channel that was uploaded after `since`, private ones too (the read-only permission is enough).
    -> [{id, title, at, state}]. Raises when YouTube can't be asked."""
    def get(what, **params):
        r = requests.get("https://www.googleapis.com/youtube/v3/" + what, params=params,
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if not r.ok:
            _err(r, "Looking at your YouTube channel")
        return r.json()
    mine = get("channels", part="contentDetails", mine="true").get("items") or []
    if not mine:
        raise PublishError("YouTube didn't show your channel.")
    playlist, out, page = mine[0]["contentDetails"]["relatedPlaylists"]["uploads"], [], None
    while True:                                  # newest first, 50 at a time
        d = get("playlistItems", part="snippet", playlistId=playlist, maxResults=50, **({"pageToken": page} if page else {}))
        for s in (i["snippet"] for i in d.get("items") or []):
            at = datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00")).timestamp()
            out.append({"id": s["resourceId"]["videoId"], "title": s.get("title") or "", "at": at})
        page = d.get("nextPageToken")
        if not page or not out or min(v["at"] for v in out) < since:
            break
    out = [v for v in out if v["at"] >= since]
    for i in range(0, len(out), 50):
        part = out[i:i + 50]
        st = {v["id"]: (v.get("status") or {}).get("uploadStatus")
              for v in get("videos", part="status", id=",".join(v["id"] for v in part), maxResults=50).get("items") or []}
        for v in part:
            v["state"] = st.get(v["id"])
    return out


# ---------------------------------------------------------------- TikTok

def tiktok_name(token):
    try:
        r = requests.get(f"{TT_API}/v2/user/info/", params={"fields": "display_name,username"},
                         headers={"Authorization": f"Bearer {token}"}, timeout=20)
        u = r.json().get("data", {}).get("user", {})
        return u.get("display_name") or u.get("username")
    except Exception:
        return None


def tiktok_chunks(size):
    """TikTok wants chunks of 5-64 MB (the last may be larger). Returns (chunk_size, count)."""
    mb = 1024 * 1024
    if size <= 64 * mb:
        return size, 1
    chunk = 64 * mb
    return chunk, size // chunk  # last chunk absorbs the remainder


def tiktok_upload(token, path, title, privacy="SELF_ONLY", mode="direct"):
    size = os.path.getsize(path)
    chunk, count = tiktok_chunks(size)
    source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}
    if mode == "draft":
        r = requests.post(f"{TT_API}/v2/post/publish/inbox/video/init/", headers=headers,
                          json={"source_info": source}, timeout=60)
    else:
        r = requests.post(f"{TT_API}/v2/post/publish/video/init/", headers=headers, timeout=60, json={
            "post_info": {"title": title[:2200], "privacy_level": privacy, "disable_duet": False,
                          "disable_comment": False, "disable_stitch": False},
            "source_info": source})
    j = r.json() if r.content else {}
    if not r.ok or (j.get("error") or {}).get("code") not in (None, "ok"):
        raise PublishError(f"TikTok upload start failed: {(j.get('error') or {}).get('message') or r.text[:300]}")
    data = j.get("data") or {}
    upload_url, publish_id = data.get("upload_url"), data.get("publish_id")
    if not upload_url:
        raise PublishError("TikTok didn't return an upload address.")
    with open(path, "rb") as f:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1
            f.seek(start)
            body = f.read(end - start + 1)
            r2 = requests.put(upload_url, data=body, timeout=900, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            if r2.status_code not in (200, 201, 206):
                _err(r2, "TikTok upload")
    return publish_id


def tiktok_status(token, publish_id, wait=45):
    """Poll briefly for the processing result. Returns a short human message."""
    end = time.time() + wait
    last = "Processing on TikTok"
    while time.time() < end:
        r = requests.post(f"{TT_API}/v2/post/publish/status/fetch/", timeout=30, json={"publish_id": publish_id},
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
        d = (r.json().get("data") or {}) if r.content else {}
        s = d.get("status")
        if s == "PUBLISH_COMPLETE":
            return "done", "Published on TikTok"
        if s == "SEND_TO_USER_INBOX":
            return "done", "Sent to your TikTok inbox – open the TikTok app to finish and post"
        if s == "FAILED":
            return "error", f"TikTok rejected it: {d.get('fail_reason', 'unknown reason')}"
        last = f"TikTok status: {s or 'processing'}"
        time.sleep(3)
    return "done", last + " (still processing – check the TikTok app)"


# ---------------------------------------------------------------- job

RETRY_WAIT = (60, 300, 900)      # seconds before the 2nd, 3rd and 4th try


def run_publish(pub_id, user_id, platform, file_path, opts):
    """Runs in a background thread; records progress on the publishes row (the publishing job).
    A network failure before any video bytes were sent is retried later (up to max_attempts). A failure during or
    after the upload is never retried automatically, because the video may already be on the account."""
    row = db.q("SELECT attempts, max_attempts FROM publishes WHERE id=?", (pub_id,), one=True) or {}
    attempts = (row.get("attempts") or 0) + 1
    db.update("publishes", pub_id, attempts=attempts, updated=time.time())
    stage = "auth"
    try:
        settings = db.get_settings(user_id)
        db.update("publishes", pub_id, status="uploading", message="Signing in…", stage=stage)
        import bufferpost
        if platform == "tiktok" and bufferpost.connection(user_id):       # TikTok through Buffer, no developer app
            def note(s, msg):
                nonlocal stage
                stage = s
                db.update("publishes", pub_id, stage=s, message=msg)
            bufferpost.run(pub_id, user_id, file_path, opts, note)
            return
        token = fresh_token(platform, user_id, settings)
        stage = "upload"
        db.update("publishes", pub_id, message="Uploading…", stage=stage)
        title = (opts.get("title") or "").strip()
        desc = opts.get("description") or ""
        if platform == "youtube":
            import bufferpost
            clip = db.q("SELECT clip_id FROM publishes WHERE id=?", (pub_id,), one=True)
            import campaigns
            camp = bufferpost._campaign_of(clip["clip_id"])[0]
            title, desc = campaigns.tagged(camp, "youtube", title, 100), campaigns.tagged(camp, "youtube", desc, 300)
            _, url = youtube_upload(token, file_path, title, desc, opts.get("yt_privacy") or "private", paid=bool(camp))
            db.update("publishes", pub_id, status="done", url=url, stage="done", updated=time.time(),
                      message="Uploaded to YouTube (" + (opts.get("yt_privacy") or "private") + ")")
        else:
            caption = (title + "\n" + desc).strip() if desc else title
            pid = tiktok_upload(token, file_path, caption, opts.get("tt_privacy") or "SELF_ONLY",
                                opts.get("tt_mode") or "direct")
            stage = "processing"
            db.update("publishes", pub_id, stage=stage)
            status, msg = tiktok_status(token, pid)
            db.update("publishes", pub_id, status=status, message=msg, stage="done" if status == "done" else stage,
                      updated=time.time())
    except PublishError as e:
        db.update("publishes", pub_id, status="error", message=str(e), updated=time.time())
    except Exception as e:  # network errors etc.
        early = stage == "auth" or isinstance(e, NothingSent)         # nothing was sent yet
        retry = early and attempts < (row.get("max_attempts") or 3) and isinstance(e, (requests.ConnectionError, requests.Timeout, TryLater))
        if retry:
            wait = RETRY_WAIT[min(attempts - 1, len(RETRY_WAIT) - 1)]
            db.update("publishes", pub_id, status="retrying", next_try=time.time() + wait, updated=time.time(),
                      message=f"Couldn't reach {PLATFORMS[platform]['label']} ({type(e).__name__}). Trying again in {wait // 60} min.")
        elif early:
            db.update("publishes", pub_id, status="error", stage="auth", updated=time.time(), message=f"Something went wrong: {e}")
        elif platform == "youtube":
            db.update("publishes", pub_id, status="error", updated=time.time(),
                      message=f"The connection failed during the upload, so it {CUT_OFF}. ClipForge looks on your channel in "
                              f"about half an hour, and posts it again if it isn't there. ({type(e).__name__})")
        else:
            db.update("publishes", pub_id, status="error", updated=time.time(),
                      message=f"The connection failed during the upload ({e}). It may or may not have reached "
                              f"{PLATFORMS[platform]['label']}: check your account before trying again.")
