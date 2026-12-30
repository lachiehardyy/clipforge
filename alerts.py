"""Phone alerts: Bark on iPhone (recommended), or ntfy (https://ntfy.sh) on Android. Free, no account, no Terminal.

Bark (iPhone): the free Bark app gives each iPhone its own private web address. You paste that address into ClipForge
once and every alert arrives as a normal iPhone notification (lock screen, banner, sound), straight through Apple's
push service, without opening any app. We use Bark on iPhone because the ntfy iPhone app often only shows alerts once
you open it (it relies on Firebase + Apple push, which the ntfy author lists as a known issue).

ntfy:

How it works: ClipForge makes up a long random "topic" name for you. You install the free ntfy app on your phone and
subscribe to that name. Each time ClipForge posts a clip by itself it sends a message to that topic and your phone
buzzes. Anyone who knew the topic name could read the alerts, which is why it is long and random (treat it like a
password); the alerts only say which clip was posted where, never any sign-in details.

Settings (per user):
  phone_alerts      "1" = on
  ntfy_topic        the topic name (made up for you the first time you open Phone alerts)
  phone_alerts_all  "1" = also send every other ClipForge notification (clips ready, permission expiring, ...)
  ntfy_server       optional, for people who run their own ntfy server (default https://ntfy.sh)
  bark_key          the iPhone's Bark key (taken from the address the Bark app shows). When set, alerts go to Bark
  bark_server       the Bark server from that address (default https://api.day.app)
  phone_app         "bark" or "ntfy" (where alerts go; default: Bark once it is connected, otherwise ntfy)
"""
import re
import secrets
from urllib.parse import urlparse
import threading

import requests

import censor
import db

DEFAULT_SERVER = "https://ntfy.sh"
IOS_APP = "https://apps.apple.com/app/ntfy/id1625396347"
ANDROID_APP = "https://play.google.com/store/apps/details?id=io.heckel.ntfy"
BARK_SERVER = "https://api.day.app"
BARK_APP = "https://apps.apple.com/app/bark-custom-notifications/id1403753865"
ICON = "https://raw.githubusercontent.com/lachiehardyy/clipforge/main/icon.png"
_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def server(st):
    s = (st.get("ntfy_server") or DEFAULT_SERVER).strip().rstrip("/")
    return s if s.startswith(("https://", "http://")) else DEFAULT_SERVER


def new_topic():
    # easy to type on a phone: lower case, no look-alikes (0/o, 1/l/i); 16 random characters (~79 bits) can't be guessed
    abc = "abcdefghjkmnpqrstuvwxyz23456789"
    return "clipforge-" + "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(4))


def ensure_topic(user_id):
    st = db.get_settings(user_id)
    t = st.get("ntfy_topic")
    if not t:
        t = new_topic()
        db.set_setting(user_id, "ntfy_topic", t)
    return t


def parse_bark(text):
    """Turn what the person pasted from the Bark app into (server, key). Accepts the whole example address
    (https://api.day.app/AbC123xyz/Some%20text), the address with nothing after the key, or the bare key.
    Raises ValueError with a plain-English reason."""
    t = (text or "").strip().strip("\"'<>")
    m = re.search(r"https?://\S+", t)
    if m:
        u = urlparse(m.group(0).rstrip(".,)"))
        parts = [p for p in u.path.split("/") if p]
        if not u.netloc or not parts:
            raise ValueError("That address has no Bark key in it. Copy the address from the top of the Bark app.")
        key = parts[0]
        srv = f"{u.scheme}://{u.netloc}"
    else:
        key, srv = t, BARK_SERVER
    if not _KEY.match(key):
        raise ValueError("That doesn't look like a Bark address. In the Bark app, copy the address that starts "
                         "with https://api.day.app/ and paste it here.")
    return srv, key


def app_in_use(st):
    a = st.get("phone_app")
    if a in ("bark", "ntfy"):
        return a if (a == "ntfy" or st.get("bark_key")) else "ntfy"
    return "bark" if st.get("bark_key") else "ntfy"


def state(user_id):
    st = db.get_settings(user_id)
    topic = ensure_topic(user_id)
    srv = server(st)
    key = st.get("bark_key") or ""
    return {"enabled": st.get("phone_alerts") == "1", "all": st.get("phone_alerts_all") == "1", "topic": topic,
            "server": srv, "web_url": f"{srv}/{topic}", "ios_app": IOS_APP, "android_app": ANDROID_APP,
            "app": app_in_use(st), "bark_connected": bool(key), "bark_app": BARK_APP,
            "bark_hint": (key[:4] + "…" + key[-3:]) if key else ""}


def connect_bark(user_id, text):
    """Save the iPhone's Bark address, switch alerts on, and send a test. Returns (ok, error)."""
    srv, key = parse_bark(text)
    for k, v in (("bark_server", srv), ("bark_key", key), ("phone_app", "bark"),
                 ("phone_alerts", "1")):
        db.set_setting(user_id, k, v)
    return push(user_id, "ClipForge is connected", "Your iPhone will now get a notification when a clip is "
                "posted to YouTube or submitted to Content Rewards.", tags=["white_check_mark"], wait=True)


def disconnect_bark(user_id):
    for k in ("bark_key", "bark_server"):
        db.set_setting(user_id, k, "")
    db.set_setting(user_id, "phone_app", "ntfy")


def push(user_id, title, message, click="", tags=None, priority=3, st=None, wait=False, copy="", force=False):
    """Send one alert. Returns (ok, error text). Never raises. Does nothing unless phone alerts are switched on,
    except when wait=True (the "Send a test alert" button), which also reports what went wrong.
    click: the page opened when the alert is tapped. copy: text the alert puts on the phone's clipboard (Bark only;
    long-press the alert and pick Copy if iOS didn't copy it by itself)."""
    st = st or db.get_settings(user_id)
    title, message = censor.text(title), censor.text(message)
    if st.get("phone_alerts") != "1" and not wait and not force:
        return False, "Phone alerts are off."
    if app_in_use(st) == "bark":
        return _push_bark(st, title, message, click, priority, wait, copy)
    topic = st.get("ntfy_topic")
    if not topic:
        return False, "Phone alerts are off."
    payload = {"topic": topic, "title": (title or "ClipForge")[:120], "message": (message or "")[:1000],
               "priority": int(priority), "tags": tags or []}
    if click and click.startswith(("https://", "http://")):
        payload["click"] = click

    def send():
        try:
            r = requests.post(server(st), json=payload, timeout=15)
            if r.status_code >= 400:
                return False, f"The alert service answered {r.status_code}: {r.text[:200]}"
            return True, ""
        except requests.RequestException as e:
            return False, f"Couldn't reach {server(st)} ({type(e).__name__}). Check the internet connection."

    if wait:
        return send()
    _spawn(send)
    return True, ""


def _push_bark(st, title, message, click, priority, wait, copy=""):
    srv = (st.get("bark_server") or BARK_SERVER).rstrip("/")
    if not srv.startswith(("https://", "http://")):
        srv = BARK_SERVER
    payload = {"device_key": st.get("bark_key"), "title": (title or "ClipForge")[:120],
               "body": (message or " ")[:1000], "group": "ClipForge", "icon": ICON,
               # time-sensitive alerts get through Focus and scheduled summaries: used for failures (priority 4+)
               "level": "timeSensitive" if int(priority) >= 4 else "active"}
    if click and click.startswith(("https://", "http://")):
        payload["url"] = click
    if copy:
        payload["copy"] = copy[:1000]
        payload["autoCopy"] = "1"

    def send():
        try:
            r = requests.post(f"{srv}/push", json=payload, timeout=15)
            try:
                code = int((r.json() or {}).get("code", r.status_code))
            except ValueError:
                code = r.status_code
            if r.status_code >= 400 or code >= 400:
                if code in (400, 404) or "device" in r.text.lower():
                    return False, ("Bark didn't recognise this iPhone. Open the Bark app, copy its address again "
                                   "and paste it here.")
                return False, f"Bark answered {r.status_code}: {r.text[:200]}"
            return True, ""
        except requests.RequestException as e:
            return False, f"Couldn't reach Bark ({type(e).__name__}). Check the Mac's internet connection."

    if wait:
        return send()
    _spawn(send)
    return True, ""


def _spawn(fn):
    threading.Thread(target=fn, daemon=True).start()


def forward(user_id, text, link=""):
    """Called for every in-app notification: sent to the phone only if 'all notifications' is on."""
    try:
        st = db.get_settings(user_id)
        if st.get("phone_alerts") == "1" and st.get("phone_alerts_all") == "1":
            bad = any(w in text.lower() for w in ("gave up", "failed", "expired", "closed"))
            push(user_id, "ClipForge", text, tags=["warning" if bad else "bell"], priority=4 if bad else 3, st=st)
    except Exception:
        pass


def wants_all(st):
    """False (the default since 2026-12-22): the phone and Mac only hear about a clip that went up on YouTube or was
    submitted to Content Rewards. Everything else stays in ClipForge's own notifications."""
    return st.get("phone_alerts_all") == "1"


def _post_alert(j, st):
    return wants_all(st) or (j["status"] == "done" and j["platform"] == "youtube")


def signed_out(j):
    """This post failed because YouTube no longer accepts ClipForge's sign-in (nothing was uploaded)."""
    return (j["platform"] == "youtube" and j["status"] == "error" and j.get("stage") == "auth"
            and bool(re.search(r"failed \(40[013]\)|connection expired|isn't connected", j.get("message") or "")))


def posting_state(j):
    """Remember whether YouTube posting works, and say so on the phone, at most once a day, when it has stopped: the
    one alert besides posts and submissions (Lachie, 2026-12-22), because only you can sign in again."""
    import time
    now = time.time()
    if j["platform"] == "youtube" and j["status"] == "done":
        for k in ("posting_stopped", "posting_stopped_told", "yt_full", "yt_full_until", "yt_full_told"):
            db.set_setting(j["user_id"], k, "")
    if not signed_out(j):
        return
    st = db.get_settings(j["user_id"])
    db.set_setting(j["user_id"], "posting_stopped", str(now))
    if now - float(st.get("posting_stopped_told") or 0) < 86400:
        return
    db.set_setting(j["user_id"], "posting_stopped_told", str(now))
    push(j["user_id"], "Posting has stopped: sign in to YouTube", "YouTube signed ClipForge out, so no clips can go up. On "
         "your Mac, open ClipForge > Publishing and connect YouTube again. Waiting clips then post by themselves.",
         tags=["warning"], priority=4, st=st, force=True)


def channel_full(j):
    """YouTube takes no more videos from the channel for now (publish.FULL). Nothing was uploaded: the clip keeps its place
    and ClipForge tries again at publishing.full_until. Said once inside ClipForge, because there's nothing you need to do."""
    import time
    import postplan
    import publish
    import publishing
    if j["platform"] != "youtube" or j["status"] != "error" or publish.FULL not in (j.get("message") or ""):
        return False
    now = time.time()
    db.set_setting(j["user_id"], "yt_full", str(now))
    db.set_setting(j["user_id"], "yt_full_until", str(publishing.full_until(j["user_id"], now)))
    if j["mode"] == "auto_top":
        db.update("clips", j["clip_id"], auto_posted=None, instant=None)
    elif j["mode"] == "scheduled":
        postplan.job_finished(j)
    if not db.get_settings(j["user_id"]).get("yt_full_told"):
        db.set_setting(j["user_id"], "yt_full_told", "1")
        db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
             (j["user_id"], "YouTube isn't taking more videos from your channel for now, because a lot went up in a short time. "
              "Your clips keep their place, and ClipForge tries again as soon as there may be room.", "#/publishing", time.time()))
    return True


def submitted(sub_id):
    """A campaign clip was marked submitted (by Claude or by you): the alert says so, once it has really happened."""
    import campaigns
    import crsubmit
    s = db.q("SELECT s.*, c.name AS cname, c.submit_url, c.url, k.title AS ctitle FROM submissions s JOIN campaigns c "
             "ON c.id=s.campaign_id LEFT JOIN clips k ON k.id=s.clip_id WHERE s.id=?", (sub_id,), one=True)
    if not s or not crsubmit.is_content_rewards(campaigns.submit_page(s)):
        return
    push(s["user_id"], "Submitted to Content Rewards ✅", f"“{(s.get('ctitle') or 'Your clip')[:90]}”\nCampaign: {s['cname']}",
         click=s.get("post_url") or "", tags=["white_check_mark"], force=True)


def auto_post_result(job_id):
    """After an automatic post finishes (or fails), tell the user in the app and on their phone."""
    j = db.q("SELECT pb.*, c.title AS ctitle FROM publishes pb LEFT JOIN clips c ON c.id=pb.clip_id WHERE pb.id=?",
             (job_id,), one=True)
    if not j or j.get("mode") not in ("auto", "auto_top", "auto_tt", "scheduled") or j["status"] not in ("done", "error"):
        return
    posting_state(j)
    if channel_full(j):
        return
    if j["mode"] == "auto_top":
        return top_post_result(j)
    if j["mode"] == "scheduled":
        return scheduled_post_result(j)
    if j["mode"] == "auto_tt":
        return tiktok_post_result(j)
    import publish
    import time
    plat = publish.PLATFORMS.get(j["platform"], {}).get("label", j["platform"])
    click = copy = ""
    name = censor.text(j.get("ctitle") or f"Clip {j['clip_id']}")[:90]
    st = db.get_settings(j["user_id"])
    if j["status"] == "done":
        posted_today = today_count(j["user_id"])
        target = daily_target_text(st)
        title = f"Posted to {plat}"
        msg = f"“{name}”\n{j.get('message') or ''}\nAutomatic post {posted_today} of {target} today."
        if j["platform"] == "youtube":
            msg += "\nIt's waiting in Post by hand for TikTok and Instagram."
        tags, prio = ["tada"], 3
        sub = submit_info(j["user_id"], j["clip_id"], j["platform"])
        if sub:
            click, copy = sub["submit_page"] or "", sub["post_url"] or ""
            msg += f"\nSubmit it to '{sub['campaign']}' now: tap this alert to open the submit page"
            if copy and app_in_use(st) == "bark":
                msg += " (the post link is copied, or long-press this alert and pick Copy)."
            elif copy:
                msg += f".\nPost link: {copy}"
            else:
                msg += "."
        text = f"Posted '{name}' to {plat} automatically (campaign automation)."
    else:
        title = f"Automatic post to {plat} failed"
        msg = f"“{name}”\n{(j.get('message') or '')[:300]}"
        tags, prio = ["warning"], 4
        text = f"Automatic post of '{name}' to {plat} failed: {(j.get('message') or '')[:160]}"
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
         (j["user_id"], text, f"#/clip/{j['clip_id']}", time.time()))
    if _post_alert(j, st):
        push(j["user_id"], title, msg, click=click or j.get("url") or "", tags=tags, priority=prio, st=st, copy=copy)


def tiktok_post_result(j):
    """A YouTube post was sent on to TikTok (bufferpost.py). Told inside ClipForge; the phone only hears about it with
    "everything else" switched on."""
    import time
    if j["status"] == "error" and j.get("stage") == "signin":
        return                    # a sign-in problem: bufferpost already said so, once
    name = (j.get("ctitle") or f"Clip {j['clip_id']}")[:90]
    ok = j["status"] == "done"
    title = "Posted to TikTok" if ok else "TikTok post failed"
    text = f"Posted '{name}' to TikTok." if ok else f"'{name}' didn't go up on TikTok: {(j.get('message') or '')[:200]}"
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
         (j["user_id"], text, f"#/clip/{j['clip_id']}", time.time()))
    st = db.get_settings(j["user_id"])
    if _post_alert(j, st):
        push(j["user_id"], title, text, click=j.get("url") or "", tags=["tada" if ok else "warning"],
             priority=3 if ok else 4, st=st)


def top_post_result(j):
    """A top clip went to YouTube Shorts by itself (autopost.py): the alert opens the post."""
    import time
    import autopost
    import instant
    st = db.get_settings(j["user_id"])
    c = db.get_clip(j["clip_id"]) or {}
    name = (j.get("ctitle") or f"Clip {j['clip_id']}")[:90]
    if j["status"] == "done":
        chk = autopost.check_of(c) or {}
        conf = f", AI {chk.get('confidence')}% sure of the caption" if chk.get("confidence") else ""
        after = instant.after(c)
        title = "Live moment posted to YouTube Shorts ⚡" if after else "Posted to YouTube Shorts 🎉"
        msg = (f"“{name}”\n" + (f"Posted {after} after it happened. " if after else "") + f"Scored {c.get('score')}{conf}. Tap to watch it.\n"
               "Don't like it? Delete it on YouTube.")
        tags, prio = ["tada"], 3
        text = f"Posted '{name}' to YouTube Shorts by itself (score {c.get('score')})."
        click = j.get("url") or ""
    else:
        title = "Automatic YouTube post failed"
        msg = f"“{name}”\n{(j.get('message') or '')[:300]}\nIt's back in the Review Queue."
        tags, prio = ["warning"], 4
        text = f"Automatic post of '{name}' to YouTube failed: {(j.get('message') or '')[:160]}"
        click = ""
        db.update("clips", j["clip_id"], auto_posted=None, instant=None)      # back in the Review Queue, never tried again by itself
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
         (j["user_id"], text, f"#/clip/{j['clip_id']}", time.time()))
    # always sent, even if "phone alerts" were switched off: you asked to know about every automatic post
    if _post_alert(j, st):
        push(j["user_id"], title, msg, click=click, tags=tags, priority=prio, st=st, wait=False, force=True)


def scheduled_post_result(j):
    """A clip you picked and scheduled went up on YouTube Shorts (postplan.py), or failed."""
    import time
    import postplan
    postplan.job_finished(j)
    st = db.get_settings(j["user_id"])
    name = (j.get("ctitle") or f"Clip {j['clip_id']}")[:90]
    left = postplan.left_today(j["user_id"])
    if j["status"] == "done":
        title = "Scheduled Short posted 🎉"
        more = f"{left} more scheduled today." if left else "That was the last one scheduled for today."
        msg = f"“{name}”\nTap to watch it. {more}"
        text = f"Posted your scheduled clip '{name}' to YouTube Shorts."
        tags, prio, click = ["tada"], 3, j.get("url") or ""
    else:
        title = "Scheduled YouTube post failed"
        msg = f"“{name}”\n{(j.get('message') or '')[:300]}\nOpen ClipForge to post it yourself."
        text = f"Your scheduled clip '{name}' didn't go up on YouTube: {(j.get('message') or '')[:160]}"
        tags, prio, click = ["warning"], 4, ""
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
         (j["user_id"], text, f"#/clip/{j['clip_id']}", time.time()))
    if _post_alert(j, st):
        push(j["user_id"], title, msg, click=click, tags=tags, priority=prio, st=st, wait=False, force=True)


def submit_info(user_id, clip_id, platform):
    """The campaign submission waiting for this post, if the clip came from a campaign (else None)."""
    try:
        import campaigns
        for s in campaigns.waiting_for_clip(user_id, clip_id):
            if s["platform"] == platform:
                return s
    except Exception:
        pass
    return None


def today_count(user_id):
    import publishing
    return publishing.posted_today(user_id)


def daily_target_text(st):
    import publishing
    return publishing.daily_target(st)
