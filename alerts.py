"""Phone alerts through ntfy (https://ntfy.sh): free, no account, no Terminal.

How it works: ClipForge makes up a long random "topic" name for you. You install the free ntfy app on your phone and
subscribe to that name. Each time ClipForge posts a clip by itself it sends a message to that topic and your phone
buzzes. Anyone who knew the topic name could read the alerts, which is why it is long and random (treat it like a
password); the alerts only say which clip was posted where, never any sign-in details.

Settings (per user):
  phone_alerts      "1" = on
  ntfy_topic        the topic name (made up for you the first time you open Phone alerts)
  phone_alerts_all  "1" = also send every other ClipForge notification (clips ready, permission expiring, ...)
  ntfy_server       optional, for people who run their own ntfy server (default https://ntfy.sh)
"""
import secrets
import threading

import requests

import db

DEFAULT_SERVER = "https://ntfy.sh"
IOS_APP = "https://apps.apple.com/app/ntfy/id1625396347"
ANDROID_APP = "https://play.google.com/store/apps/details?id=io.heckel.ntfy"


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


def state(user_id):
    st = db.get_settings(user_id)
    topic = ensure_topic(user_id)
    srv = server(st)
    return {"enabled": st.get("phone_alerts") == "1", "all": st.get("phone_alerts_all") == "1", "topic": topic,
            "server": srv, "web_url": f"{srv}/{topic}", "ios_app": IOS_APP, "android_app": ANDROID_APP}


def push(user_id, title, message, click="", tags=None, priority=3, st=None, wait=False):
    """Send one alert. Returns (ok, error text). Never raises. Does nothing unless phone alerts are switched on,
    except when wait=True (the "Send a test alert" button), which also reports what went wrong."""
    st = st or db.get_settings(user_id)
    topic = st.get("ntfy_topic")
    if not topic or (st.get("phone_alerts") != "1" and not wait):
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


def _spawn(fn):
    threading.Thread(target=fn, daemon=True).start()


def forward(user_id, text, link=""):
    """Called for every in-app notification: sent to the phone only if 'all notifications' is on."""
    try:
        st = db.get_settings(user_id)
        if st.get("phone_alerts") == "1" and st.get("phone_alerts_all") == "1":
            push(user_id, "ClipForge", text, tags=["bell"], st=st)
    except Exception:
        pass


def auto_post_result(job_id):
    """After an automatic post finishes (or fails), tell the user in the app and on their phone."""
    j = db.q("SELECT pb.*, c.title AS ctitle FROM publishes pb LEFT JOIN clips c ON c.id=pb.clip_id WHERE pb.id=?",
             (job_id,), one=True)
    if not j or j.get("mode") != "auto" or j["status"] not in ("done", "error"):
        return
    import publish
    import time
    plat = publish.PLATFORMS.get(j["platform"], {}).get("label", j["platform"])
    name = (j.get("ctitle") or f"Clip {j['clip_id']}")[:90]
    st = db.get_settings(j["user_id"])
    if j["status"] == "done":
        posted_today = today_count(j["user_id"])
        target = daily_target_text(st)
        title = f"Posted to {plat}"
        msg = f"“{name}”\n{j.get('message') or ''}\nAutomatic post {posted_today} of {target} today."
        if j["platform"] == "youtube":
            msg += "\nIt's waiting in Post by hand for TikTok and Instagram."
        tags, prio = ["tada"], 3
        text = f"Posted '{name}' to {plat} automatically (campaign automation)."
    else:
        title = f"Automatic post to {plat} failed"
        msg = f"“{name}”\n{(j.get('message') or '')[:300]}"
        tags, prio = ["warning"], 4
        text = f"Automatic post of '{name}' to {plat} failed: {(j.get('message') or '')[:160]}"
    db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
         (j["user_id"], text, f"#/clip/{j['clip_id']}", time.time()))
    push(j["user_id"], title, msg, click=j.get("url") or "", tags=tags, priority=prio, st=st)


def today_count(user_id):
    import publishing
    return publishing.posted_today(user_id)


def daily_target_text(st):
    import publishing
    return publishing.daily_target(st)
