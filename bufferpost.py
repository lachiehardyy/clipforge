"""TikTok through Buffer (buffer.com), so nobody needs a TikTok developer app.

You sign in to TikTok inside Buffer (its free plan is enough), make a Buffer API key and paste it on the Publishing
page. Buffer is an approved TikTok partner, so its posts are public straight away.

The connection is the normal "tiktok" row in `connections`, with {"via": "buffer", "org", "channel", "since"} in
`extra` and the key (encrypted) where the TikTok token would be. If you ever connect your own TikTok developer app
instead, that row is replaced and the direct upload in publish.py is used again.

Posting one clip:
  1. the video file is sent to Buffer (uploads.buffer.com). Nothing is public yet, so a failure here is retried.
  2. createPost with mode "shareNow" asks Buffer to post it now. Never repeated by itself: it may have gone through.
  3. Buffer needs a minute or two. sweep() asks how it went until TikTok's link is known, then the job is done.

sweep() (every minute, from the monitor) also sends each clip that ClipForge posted to YouTube by itself on to TikTok
(Setting: tt_auto, on by default once connected), but only
  * publicly posted ones, posted after TikTok was connected (never the backlog),
  * clips that never had a TikTok job of any kind (posted by hand and skipped ones count too),
  * clips whose campaign allows TikTok,
  * at most 15 in 24 hours (TikTok's limit for posts from other apps), 10 minutes apart,
  * during your posting times, when those are on (posttimes.py). A standout live moment goes straight away (instant.py).
While YouTube takes no clips, TikTok gets the next top clips first, and clips that aren't for your YouTube channel (channel.py)
go to TikTok alone (without_youtube).
"""
import base64
import json
import os
import re
import threading
import time
import traceback
from datetime import datetime, timezone

import requests

import db
import posttimes
from publish import PublishError, TryLater

API = "https://api.buffer.com"
UPLOADS = "https://uploads.buffer.com/uploads"
KEY_PAGE = "https://publish.buffer.com/settings/api"
CHANNELS_PAGE = "https://publish.buffer.com/settings/channels"
MODE = "auto_tt"                  # publishes.mode of the posts ClipForge sends to TikTok by itself
STAGE = "buffer"                  # publishes.stage while Buffer is posting it
SOURCES = ("auto_top", "scheduled", "auto")      # YouTube posts ClipForge made by itself
PART = 64 * 1024 * 1024           # Buffer takes at most 100 MB per request
MAX_TAGS = 5                      # TikTok's limit
MAX_TEXT = 2200
MAX_DAY = 15
MIN_GAP = 10 * 60
BACK = 24 * 3600                  # a YouTube post older than this isn't sent on any more
LINK_WAIT = 15 * 60               # it's up, but TikTok's link can take a little longer
GIVE_UP = 3 * 3600
PROBLEM_RETRY = 3600              # after a sign-in problem, look again this often
BLOCK_RETRY = 6 * 3600            # after TikTok blocked the account from posting, try one clip again this often
BLOCKED = re.compile(r"account being banned|banned from posting|banned from making", re.I)
DAY_FULL = re.compile(r"daily posting limit", re.I)      # TikTok's number for the day is used up; nothing went up
DAY_RETRY = 2 * 3600              # then try again this often
DAY_SLACK = 15 * 60               # TikTok counts from when a post went up, a little after ClipForge sent it
BLOCK_MSG = ("TikTok isn't letting this account make new posts right now. Open the TikTok app and look in your Inbox for a "
             "notice about it. ClipForge tries one clip again every 6 hours.")
# Lachie's TikTok hashtags, in Lachie's order (2026-12-22). A campaign's own come first; these fill the places left.
TIKTOK_TAGS = ("#explore", "#fyp", "#foryoupage", "#trending", "#foryou", "#capcut", "#viral")
SHORTS_TAGS = ("#shorts", "#ytshorts", "#youtubeshorts", "#short")
_lock = threading.Lock()


class SignInProblem(PublishError):
    """The key or the TikTok sign-in inside Buffer stopped working: only you can fix it, and nothing was posted."""


# ---------------------------------------------------------------- talking to Buffer

def _busy(r, what):
    if r.status_code == 429 or r.status_code >= 500:
        raise TryLater(f"{what} is busy ({r.status_code})")


def gql(key, query, variables=None):
    r = requests.post(API, json={"query": query, "variables": variables or {}}, timeout=60,
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        j = r.json()
    except ValueError:
        j = {}
    j = j if isinstance(j, dict) else {}
    errs = j.get("errors") or []
    codes = {str(((e or {}).get("extensions") or {}).get("code") or "").upper() for e in errs}
    if r.status_code == 401 or codes & {"UNAUTHORIZED", "UNAUTHENTICATED"}:
        raise SignInProblem("Buffer doesn't accept this key. Make a new one in Buffer and paste it on the Publishing page.")
    if r.status_code == 403 or "FORBIDDEN" in codes:
        raise SignInProblem("This Buffer key is missing a permission. Make a new one with every box ticked and paste it "
                            "on the Publishing page.")
    if "RATE_LIMIT_EXCEEDED" in codes:
        raise TryLater("Buffer is busy")
    _busy(r, "Buffer")
    if errs or not r.ok or not j.get("data"):
        raise PublishError(f"Buffer said no: {(errs[0] or {}).get('message') if errs else r.text[:200] or r.status_code}")
    return j["data"]


def tiktok_channels(key):
    """Every TikTok account connected in this Buffer account."""
    orgs = (gql(key, "query { account { organizations { id } } }").get("account") or {}).get("organizations") or []
    out = []
    for o in orgs:
        d = gql(key, "query($input: ChannelsInput!) { channels(input: $input) { id name displayName service "
                     "isDisconnected isLocked } }", {"input": {"organizationId": o["id"]}})
        out += [{**c, "org": o["id"]} for c in d.get("channels") or [] if c.get("service") == "tiktok"]
    return out


def _channel_problem(c):
    if c.get("isDisconnected"):
        return "TikTok is signed out in Buffer. Open Buffer's channels page and reconnect TikTok."
    if c.get("isLocked"):
        return "Buffer has locked this TikTok account (the free plan allows 3 accounts). Remove one you don't use in Buffer."
    return None


def upload(key, org, path):
    """Send the video to Buffer. -> Buffer's id for it."""
    size = os.path.getsize(path)
    meta = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in
                    (("filename", os.path.basename(path)), ("organizationId", org)))
    base = {"Authorization": f"Bearer {key}", "Tus-Resumable": "1.0.0"}
    body_type = {"Content-Type": "application/offset+octet-stream"}
    with open(path, "rb") as f:
        if size <= PART:
            r = requests.post(UPLOADS, data=f, timeout=900, headers={**base, **body_type, "Upload-Length": str(size),
                                                                    "Upload-Metadata": meta, "Content-Length": str(size)})
            _upload_ok(r)
        else:
            r = requests.post(UPLOADS, timeout=60, headers={**base, "Upload-Length": str(size), "Upload-Metadata": meta})
            _upload_ok(r)
            url = requests.compat.urljoin(UPLOADS, r.headers.get("Location") or "")
            if not url.startswith("https://uploads.buffer.com/") or url == UPLOADS:
                raise PublishError("Buffer didn't return an upload address.")
            at = 0
            while at < size:
                part = f.read(PART)
                r = requests.patch(url, data=part, timeout=900, headers={**base, **body_type, "Upload-Offset": str(at)})
                _upload_ok(r)
                at += len(part)
    try:
        a = r.json()
    except ValueError:
        a = {}
    if not a.get("id") or a.get("status") == "failed":
        raise PublishError("Buffer couldn't read the video file.")
    return a["id"]


def _upload_ok(r):
    if r.status_code in (401, 403):
        raise SignInProblem("This Buffer key isn't allowed to send videos. Make a new one with every box ticked and "
                            "paste it on the Publishing page.")
    _busy(r, "Buffer")
    if not r.ok:
        raise PublishError(f"Buffer didn't take the video ({r.status_code}): {r.text[:200]}")


def create_post(key, channel, asset, text, paid=False):
    """Ask Buffer to post it to TikTok now. -> Buffer's post id."""
    inp = {"channelId": channel, "text": text, "schedulingType": "automatic", "mode": "shareNow",
           "assets": [{"video": {"id": asset}}]}
    if paid:                      # TikTok's own rule for clips you're paid for: it adds a "Paid partnership" label
        inp["metadata"] = {"tiktok": {"isBrandedContent": True}}
    r = gql(key, "mutation($input: CreatePostInput!) { createPost(input: $input) { __typename "
                 "... on PostActionSuccess { post { id } } ... on MutationError { message } } }",
            {"input": inp}).get("createPost") or {}
    pid = (r.get("post") or {}).get("id")
    if not pid:
        raise PublishError(f"Buffer didn't post it: {r.get('message') or 'no reason given'}")
    return pid


def post_state(key, post_id):
    return gql(key, "query($input: PostInput!) { post(input: $input) { id status sentAt externalLink error { message } } }",
               {"input": {"id": post_id}}).get("post") or {}


# ---------------------------------------------------------------- the caption

def fit_caption(text, required=()):
    """TikTok allows 5 hashtags and 2,200 characters. With more than 5, the campaign's own hashtags stay first, then
    the clip's niche ones, then #fyp and #viral; the YouTube Shorts ones go first."""
    import captions
    text = (text or "").strip()
    found = re.findall(r"(?<!\w)#\w+", text)
    uniq = list(dict.fromkeys(t.lower() for t in found))
    req = [t.lower() for t in required]
    general = ["#fyp", "#viral"] + [t for t in captions.STANDARD_TAGS if t not in ("#fyp", "#viral")]

    def rank(t):
        if t in req:
            return 0
        if t in SHORTS_TAGS:
            return 100
        return 10 + general.index(t) if t in general else 1
    keep = set(sorted(uniq, key=rank)[:MAX_TAGS])
    seen = set()

    def sub(m):
        t = m.group(0).lower()
        if t not in keep or t in seen:
            return ""
        seen.add(t)
        return m.group(0)
    if len(found) > MAX_TAGS:
        text = re.sub(r"(?<!\w)#\w+", sub, text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"[ \t]*\n[ \t]*", "\n", text).strip()
    if len(text) > MAX_TEXT:      # shorten the words, never the hashtags at the end
        tags = " ".join(re.findall(r"(?<!\w)#\w+", text))
        words = re.sub(r"(?<!\w)#\w+", "", text).strip()
        text = words[:MAX_TEXT - len(tags) - 2].rstrip() + "\n\n" + tags
    return text


def auto_caption(text, required=()):
    """The caption of a post ClipForge sends on by itself: the same words as on YouTube, but with TikTok's hashtags
    (TIKTOK_TAGS) instead of YouTube's. The campaign's required ones always go first."""
    found = {t.lower(): t for t in re.findall(r"(?<!\w)#\w+", text or "")}          # keep "#TJR" written as it was
    tags = list(dict.fromkeys([t.lower() for t in required] + list(TIKTOK_TAGS)))[:MAX_TAGS]
    words = re.sub(r"[ \t]*(?<!\w)#\w+", "", text or "")
    words = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", words)).strip()
    return fit_caption(words + "\n\n" + " ".join(found.get(t, t) for t in tags), required)


def _campaign_of(clip_id):
    import rules
    c = db.get_clip(clip_id) or {}
    proj = db.get_project(c["project_id"]) if c.get("project_id") else None
    camp = (rules.context_for_project(proj) or {}).get("campaign") if proj else None
    if not camp:
        return None, []
    credit = re.findall(r"(?<!\w)#\w+", camp.get("attribution") or "")      # e.g. "#ad" in the credit it asks for
    return camp, rules._hashtags(camp.get("hashtags")) + [t.lower() for t in credit]


# ---------------------------------------------------------------- the connection

def _extra(conn):
    try:
        return json.loads((conn or {}).get("extra") or "{}") or {}
    except ValueError:
        return {}


def connection(user_id):
    """The TikTok connection if it goes through Buffer, else None. -> {key, org, channel, since, account, problem...}"""
    c = db.get_connection(user_id, "tiktok")
    x = _extra(c)
    return {**x, "key": c["access_token"], "account": c["account"]} if c and x.get("via") == "buffer" else None


def _save_extra(user_id, **kw):
    c = db.q("SELECT extra FROM connections WHERE user_id=? AND platform='tiktok'", (user_id,), one=True)
    x = _extra(c)
    if x.get("via") == "buffer":
        x.update(kw)
        db.x("UPDATE connections SET extra=? WHERE user_id=? AND platform='tiktok'", (json.dumps(x), user_id))


def connect(user_id, key, channel=None):
    """Check the key and remember it. -> {"connected": name} or, with several TikTok accounts, {"choose": [...]}"""
    key = (key or "").strip()
    old = connection(user_id)
    if not key and old:
        key = old["key"]
    if not key or re.search(r"\s", key):
        raise PublishError("Paste the key you copied from Buffer.")
    chans = tiktok_channels(key)
    if not chans:
        raise PublishError("The key works, but there's no TikTok in your Buffer yet. Connect TikTok in Buffer first "
                           "(step 2), then press Connect again.")
    if channel:
        chans = [c for c in chans if c["id"] == channel]
        if not chans:
            raise PublishError("That TikTok account isn't in your Buffer any more.")
    if len(chans) > 1:
        return {"choose": [{"id": c["id"], "name": c.get("displayName") or c.get("name")} for c in chans]}
    c = chans[0]
    bad = _channel_problem(c)
    if bad:
        raise PublishError(bad)
    name = c.get("displayName") or c.get("name") or "TikTok"
    since = old["since"] if old and old.get("channel") == c["id"] else time.time()
    db.save_connection(user_id, "tiktok", name, key, None, None,
                       {"via": "buffer", "org": c["org"], "channel": c["id"], "since": since})
    return {"connected": name}


def _problem(user_id, msg, blocked=False):
    """Only you can fix this one: say it once in ClipForge, and show it on the Publishing page until it's solved."""
    c = connection(user_id)
    if not c:
        return
    if not c.get("problem"):
        db.x("INSERT INTO notifications(user_id, text, link, created) VALUES(?,?,?,?)",
             (user_id, f"TikTok posting has stopped. {msg}", "#/connections", time.time()))
    _save_extra(user_id, problem=msg, problem_at=time.time(), blocked=blocked)


def auto_on(st):
    return (st.get("tt_auto") or "1") == "1"


def state(user_id):
    """For the Publishing page. Never includes the key."""
    c = connection(user_id)
    n = db.q("SELECT COUNT(*) AS n FROM publishes WHERE user_id=? AND platform='tiktok' AND mode<>'by_hand' AND "
             "status='done' AND created>=?", (user_id, time.time() - 86400), one=True)["n"]
    return {"connected": bool(c), "account": (c or {}).get("account"), "problem": (c or {}).get("problem"),
            "auto": auto_on(db.get_settings(user_id)), "last_day": n, "max_day": MAX_DAY,
            "key_page": KEY_PAGE, "channels_page": CHANNELS_PAGE}


# ---------------------------------------------------------------- one post

def run(pub_id, user_id, path, opts, note):
    """Called by publish.run_publish. `note(stage, message)` records progress. Leaves the job at 'processing'; sweep()
    finishes it. Raises PublishError (refused), TryLater or a network error."""
    c = connection(user_id)
    try:
        note("auth", "Checking TikTok in Buffer…")
        chan = next((x for x in tiktok_channels(c["key"]) if x["id"] == c["channel"]), None)
        bad = _channel_problem(chan) if chan else "This TikTok account isn't in your Buffer any more. Connect it in Buffer again."
        if bad:
            raise SignInProblem(bad)
        note("auth", "Sending the video to Buffer…")
        asset = upload(c["key"], c["org"], path)
        row = db.q("SELECT clip_id, mode FROM publishes WHERE id=?", (pub_id,), one=True)
        import campaigns
        camp, required = _campaign_of(row["clip_id"])
        text = "\n".join(x for x in ((opts.get("title") or "").strip(), (opts.get("description") or "").strip()) if x)
        text = campaigns.tagged(camp, "tiktok", text, 300)
        caption = auto_caption if row["mode"] == MODE else fit_caption       # typed by hand = your own hashtags
        note("upload", "Posting to TikTok…")
        post = create_post(c["key"], c["channel"], asset, caption(text, required), paid=bool(camp))
    except SignInProblem as e:
        db.update("publishes", pub_id, stage="signin")        # nothing went up
        _problem(user_id, str(e))
        raise
    if c.get("problem") and not c.get("blocked"):           # a block is only over once TikTok has taken a post (check)
        _save_extra(user_id, problem=None, problem_at=None)
    now = time.time()
    db.update("publishes", pub_id, status="processing", stage=STAGE, updated=now, next_try=now + 30,
              message="Buffer is posting it to TikTok…", opts=json.dumps({**opts, "buffer_post": post, "asked": now}))


def _epoch(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return None


def check(job, now=None):
    """Ask Buffer how a post is going and finish the job when it's known."""
    import publishing
    now = now or time.time()
    opts = json.loads(job.get("opts") or "{}")
    asked = opts.get("asked") or job["created"]
    c = connection(job["user_id"])
    p = {}
    if c:
        try:
            p = post_state(c["key"], opts.get("buffer_post"))
        except (PublishError, requests.RequestException) as e:
            print("couldn't ask Buffer about a TikTok post:", e)
    url = p.get("externalLink") or None
    sent = _epoch(p.get("sentAt")) if p.get("sentAt") else None
    if p.get("status") == "sent" and (url or now - (sent or asked) >= LINK_WAIT):
        db.update("publishes", job["id"], status="done", stage="done", url=url, next_try=None, updated=now,
                  message="Posted to TikTok")
        if c and c.get("blocked"):
            _save_extra(job["user_id"], problem=None, problem_at=None, blocked=False)
        publishing.finished(job["id"], when=sent)
    elif p.get("status") == "error":
        why = (p.get("error") or {}).get("message") or "no reason given"
        block = bool(BLOCKED.search(why))      # nothing went up: like a sign-in problem, the clip is sent again later
        full = bool(DAY_FULL.search(why))
        if full:
            _save_extra(job["user_id"], full_at=now)
        if block:
            _problem(job["user_id"], BLOCK_MSG, blocked=True)
        db.update("publishes", job["id"], status="error", stage="signin" if block or full else job["stage"], next_try=None, updated=now,
                  message=f"TikTok didn't take it: {why[:300]}")
        publishing.finished(job["id"])
    elif now - asked >= GIVE_UP:
        db.update("publishes", job["id"], status="error", next_try=None, updated=now,
                  message="Buffer never said whether it went up. It may or may not be on TikTok: check your account "
                          "before trying again.")
        publishing.finished(job["id"])
    else:
        # every minute at first, then every 10, to stay far below the free plan's 600 requests a day
        db.update("publishes", job["id"], next_try=now + (55 if now - asked < 600 else 600),
                  message="It's on TikTok, waiting for its link…" if p.get("status") == "sent" else
                          "Buffer is posting it to TikTok…")


# ---------------------------------------------------------------- YouTube posts go to TikTok too

def candidates(user_id, conn, now=None, lost=False):
    """Clips ClipForge posted publicly to YouTube by itself that still have to go to TikTok, campaign clips first, then oldest first. lost: the ones
    whose video was cleared away before TikTok had it, instead of the ones that can go."""
    import guidelines
    import queuerules
    import rules
    now = now or time.time()
    out = []
    marks = ",".join("?" * len(SOURCES))
    waits = [r["u"] for r in db.q("SELECT replaces_url AS u FROM scheduled_posts WHERE replaces_url IS NOT NULL")]
    gone = ",".join("?" * len(waits))          # posts that are being replaced: only the new one goes to TikTok
    # a sign-in problem or a block posted nothing, so those clips are tried again once it's solved
    for r in db.q(f"SELECT y.clip_id, y.opts FROM publishes y WHERE y.user_id=? AND y.platform='youtube' AND y.status='done' "
                  f"AND y.mode IN ({marks}) AND y.created>=? AND COALESCE(y.url,'') NOT IN ({gone}) AND NOT EXISTS (SELECT 1 FROM publishes t WHERE "
                  "t.clip_id=y.clip_id AND t.platform='tiktok' AND t.status<>'removed' AND NOT (t.status='error' AND COALESCE(t.stage,'')='signin')) "
                  "ORDER BY y.created", (user_id, *SOURCES, max(now - BACK, float(conn.get("since") or now)), *waits)):
        if any(c["id"] == r["clip_id"] for c in out) or json.loads(r["opts"] or "{}").get("yt_privacy") != "public":
            continue
        c = db.get_clip(r["clip_id"], user_id)
        if not c or c.get("status") != "ready" or c.get("decision") == "rejected" or c.get("let_go"):
            continue
        if bool(c.get("file") and not c.get("cleared")) == lost:
            continue
        if guidelines.reason(c) or c.get("uncensored"):
            continue
        proj = db.get_project(c["project_id"])
        if proj and not rules.platform_allowed(proj, "tiktok")[0]:
            continue
        out.append(c)
    campaigns = queuerules.campaign_projects(user_id)
    return sorted(out, key=lambda c: c["project_id"] not in campaigns)


def can_take(c):
    """TikTok hasn't had this clip yet, and it isn't waiting for a time you gave it (then it goes up on YouTube first)."""
    import rules
    if db.q("SELECT 1 FROM publishes WHERE clip_id=? AND platform='tiktok' AND status<>'removed' AND NOT (status='error' "
            "AND COALESCE(stage,'')='signin') LIMIT 1", (c["id"],), one=True):
        return False
    if db.q("SELECT 1 FROM scheduled_posts WHERE clip_id=? AND status IN ('waiting','posting') LIMIT 1", (c["id"],), one=True):
        return False
    proj = db.get_project(c["project_id"])
    return not proj or rules.platform_allowed(proj, "tiktok")[0]


def alone_today(user_id, st, now):
    """{clip id: when} of today's TikTok posts that don't go on the YouTube channel at all (channel.py)."""
    import channel
    import publishing
    if not channel.names(st):
        return {}
    return {r["clip_id"]: r["t"] for r in db.q(
        "SELECT b.clip_id, c.project_id, MIN(b.created) AS t FROM publishes b JOIN clips c ON c.id=b.clip_id WHERE b.user_id=? "
        "AND b.mode=? AND b.status<>'error' AND b.created>=? GROUP BY b.clip_id",
        (user_id, MODE, publishing._midnight(now))) if not channel.takes(r["project_id"], st)}


def without_youtube(user_id, st, now, standout=False):
    """The next top clip that TikTok gets without YouTube having it: any clip while YouTube takes none (Lachie, 28 December
    2026; YouTube gets it later, and TikTok not a second time), and always the clips that aren't for your YouTube channel
    (channel.py). It has passed the same checks, and keeps to the posting times and the day's number.
    standout: only a live moment that doesn't wait for a posting time (instant.py). -> at most one clip"""
    import autopost
    import channel
    import instant
    import publishing
    cfg = autopost.settings(st=st)
    stopped = autopost.youtube_stopped(st, now)
    if not autopost.on(cfg) or not (stopped or channel.names(st)):
        return []
    if standout and (not instant.on(cfg) or instant.left_today(user_id, now) <= 0):
        return []
    if not standout and not posttimes.may_start(st, now, posttimes.LAST_TIKTOK):
        return []
    tt = {r["clip_id"]: r["t"] for r in db.q(
        "SELECT clip_id, MIN(created) AS t FROM publishes WHERE user_id=? AND mode=? AND status<>'error' AND created>=? GROUP BY clip_id",
        (user_id, MODE, publishing._midnight(now)))}
    today = {**tt, **{j["clip_id"]: j["t0"] for j in publishing._auto_jobs_today(user_id, now)}}      # on both counts once
    most = publishing.daily_target(st)
    if len(today) >= most or not standout and not posttimes.room(st, now, most, list(today.values())):
        return []

    def fits(c):
        away = not channel.takes(c["project_id"], st)
        return (away if standout else away or stopped) and can_take(c) and (not standout or instant.hot(c, cfg, now))
    return autopost._ready(user_id, st, cfg, now, "tiktok", fits)[1][:1]


def waiting(user_id, clip_id, now=None):
    """Is this clip still to go to TikTok (at the next posting time, say)? Then its video has to stay."""
    import publishing
    st = db.get_settings(user_id)
    c = connection(user_id)
    return bool(c and auto_on(st) and publishing.mode(st) != "full_manual"
                and any(x["id"] == clip_id for x in candidates(user_id, c, now)))


def _remake_lost(user_id, conn, now):
    """The size limit used to clear the video of a clip that TikTok hadn't taken yet: make it again."""
    import pipeline
    for c in candidates(user_id, conn, now, lost=True):
        db.update("clips", c["id"], status="queued", cleared=None, cleared_why=None)
        pipeline.submit(pipeline.render_clip_row, c["id"], prio=1)


def _sent_on(user_id, now):
    """Times of every TikTok upload in the last 24 hours and a bit (ones that failed to sign in, or were over the day's limit, posted nothing)."""
    return [r["created"] for r in db.q("SELECT created FROM publishes WHERE user_id=? AND platform='tiktok' AND "
                                       "mode<>'by_hand' AND created>=? AND NOT (status='error' AND COALESCE(stage,'')='signin')",
                                       (user_id, now - 86400 - DAY_SLACK))]


def sweep(now=None):
    """Every minute: finish the posts Buffer is working on, then send at most one new clip per account."""
    import autopost
    import publishing
    now = now or time.time()
    if not _lock.acquire(blocking=False):
        return
    try:
        for j in db.q("SELECT * FROM publishes WHERE platform='tiktok' AND status='processing' AND stage=? AND "
                      "COALESCE(next_try,0)<=?", (STAGE, now)):
            check(j, now)
        for u in db.q("SELECT user_id FROM connections WHERE platform='tiktok'"):
            uid = u["user_id"]
            c = connection(uid)
            st = db.get_settings(uid)
            if not c or not auto_on(st) or publishing.mode(st) == "full_manual":
                continue
            _remake_lost(uid, c, now)
            if c.get("problem") and now - float(c.get("problem_at") or 0) < (BLOCK_RETRY if c.get("blocked") else PROBLEM_RETRY):
                continue
            if now - float(c.get("full_at") or 0) < DAY_RETRY:
                continue
            times = _sent_on(uid, now)
            if len(times) >= MAX_DAY:
                continue
            todo = candidates(uid, c, now)
            now_too = [x for x in todo if x.get("instant")]        # went up on YouTube straight away, so TikTok gets it now too
            if not now_too:
                now_too = without_youtube(uid, st, now, standout=True)
                for x in now_too:
                    db.update("clips", x["id"], instant=now)
            if not now_too and (not posttimes.may_start(st, now, posttimes.LAST_TIKTOK) or (times and now - max(times) < MIN_GAP)):
                continue
            if not todo and not (times and now - max(times) < autopost.MIN_GAP):
                todo = without_youtube(uid, st, now)
            for clip in (now_too or todo)[:1]:
                body = {"title": "", "description": autopost.body_for(clip, {})["description"]}
                try:
                    publishing.start(uid, clip, "tiktok", body, how=MODE)
                except ValueError:
                    pass
    except Exception:
        traceback.print_exc()
    finally:
        _lock.release()
