"""Clips you picked yourself, posted to YouTube Shorts by themselves at set times.

In the Review Queue (or Clip Opportunities) you tick a handful of clips and press "Schedule to YouTube Shorts".
Each one gets its own posting time from the same daily plan as Campaign automation (Settings: post_from,
post_until and daily_posts, shown on the Publishing page): at most that many evenly spaced times a day between those hours,
your Mac's local time. Picked clips take the earliest free times from now on; when today's times run out, the rest
go to tomorrow's, and so on.

You picked them, so the automatic checks (score, caption check, campaign gates) don't apply, and picking a clip
counts as approving it. They still never go up against the community guidelines (guidelines.py), never twice, never closer than 15 minutes to another automatic post, and
only during your posting hours: if your Mac was asleep at a clip's time, it goes up at the next chance inside the
hours. Your phone gets an alert for each one (alerts.scheduled_post_result).

With posting times on (posttimes.py), the times come from those hours of the week instead of post_from to post_until.

Approving a clip schedules it too (Settings: sched_approved, on by default, "Post approved clips by themselves"
on the Publishing page). Clips approved in the last week that aren't on YouTube yet are picked up the first time.
A clip you take off the schedule is never put back by itself.

Works whatever the publishing mode is, except Full manual (which never uploads).
"""
import json
import time

import db
import posttimes

MODE = "scheduled"            # publishes.mode for these posts
LEAD = 120                    # a time must be at least this far away (seconds) to be handed out
MIN_GAP = 15 * 60
LOOK_AHEAD = 3600           # check a clip's picture this long before its time
DAYS = 30                     # look this many days ahead for free times
PRIVACY = ("public", "unlisted", "private")
LIVE = ("waiting", "posting")
APPROVED_BACK = 7 * 86400     # approved clips older than this aren't scheduled by themselves


def approved_on(st):
    return (st.get("sched_approved") or "1") == "1"


def privacy_of(st):
    v = st.get("sched_privacy") or "public"
    return v if v in PRIVACY else "public"


def _day_slots(st, day, now):
    import publishing
    return publishing.slots(st, publishing._midnight(now) + day * 86400 + 12 * 3600)


def _taken(user_id):
    return [r["at"] for r in db.q("SELECT at FROM scheduled_posts WHERE user_id=? AND status IN ('waiting','posting','posted')",
                                  (user_id,))]


def reserved_today(user_id, st, now):
    """How many of today's posts are kept for clips scheduled for today. Redos aren't counted: they can wait for days."""
    import publishing
    if publishing.mode(st) == "full_manual":
        return 0
    return db.q("SELECT COUNT(*) AS n FROM scheduled_posts WHERE user_id=? AND status='waiting' AND replaces_url IS NULL AND at<?",
                (user_id, publishing._midnight(now) + 86400), one=True)["n"]


def _full_today(user_id, st, now):
    """Are today's posts used up (publishing.daily_target)? Times you set by hand and Post now still go up."""
    import publishing
    return publishing.posted_today(user_id, now) >= publishing.daily_target(st)


def _free(user_id, st, taken, now, n):
    """The next n posting times that nobody has yet."""
    import publishing
    out = []
    today = publishing.daily_target(st) - publishing.posted_today(user_id, now) - reserved_today(user_id, st, now)
    for d in range(DAYS):
        for t in _day_slots(st, d, now):
            if d == 0 and len(out) >= today:
                break
            if t < now + LEAD or any(abs(t - x) < 60 for x in taken + out):
                continue
            out.append(t)
            if len(out) == n:
                return out
    return out


def _why_not(user_id, c):
    import publishing
    if not c:
        return "not found"
    if c.get("status") != "ready" or not c.get("file") or c.get("cleared"):
        return "its video isn't ready (re-render it first)"
    if publishing.duplicate(c["id"], "youtube"):
        return "it's already on YouTube"
    import guidelines
    bad = guidelines.reason(c)
    if bad:
        return bad[:1].lower() + bad[1:].rstrip(".")
    if db.q("SELECT 1 FROM scheduled_posts WHERE clip_id=? AND status IN ('waiting','posting') LIMIT 1", (c["id"],), one=True):
        return "it's already scheduled"
    return None


def plan(user_id, clip_ids, now=None):
    """What scheduling these clips would do, without doing it: {"times": [{clip_id, title, at}], "skipped": [...]}"""
    now = now or time.time()
    st = db.get_settings(user_id)
    ok, skipped, seen = [], [], set()
    for cid in clip_ids:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid in seen:
            continue
        seen.add(cid)
        c = db.get_clip(cid, user_id)
        why = _why_not(user_id, c)
        if why:
            skipped.append({"clip_id": cid, "title": (c or {}).get("title") or f"Clip {cid}", "why": why})
        else:
            ok.append(c)
    times = _free(user_id, st, _taken(user_id), now, len(ok))
    out = [{"clip_id": c["id"], "title": c["title"], "score": c.get("score"), "at": t} for c, t in zip(ok, times)]
    for c in ok[len(times):]:
        skipped.append({"clip_id": c["id"], "title": c["title"], "why": f"no free posting time in the next {DAYS} days"})
    return {"times": out, "skipped": skipped}


def add(user_id, clip_ids, privacy="public", now=None):
    """Schedule the clips (best order = the order you picked them in). Picking a clip approves it."""
    import publishing
    import rules
    st = db.get_settings(user_id)
    if publishing.mode(st) == "full_manual":
        raise ValueError("Publishing is set to Full manual, which never uploads. Pick another mode on the Publishing page first.")
    if not db.get_connection(user_id, "youtube"):
        raise ValueError("Connect YouTube on the Publishing page first.")
    privacy = privacy if privacy in PRIVACY else "public"
    p = plan(user_id, clip_ids, now)
    for row in p["times"]:
        c = db.get_clip(row["clip_id"], user_id)
        if c.get("decision") != "approved":
            rules.record_feedback(c, user_id, "approved", "Picked to schedule")
        db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created) VALUES(?,?,?,?,?,?,?)",
             (user_id, c["id"], "youtube", row["at"], privacy, "waiting", time.time()))
    return p


def add_approved(user_id, now=None):
    """Put approved clips on the schedule (when "Post approved clips by themselves" is on). -> plan or None."""
    import channel
    import publishing
    now = now or time.time()
    st = db.get_settings(user_id)
    if not approved_on(st) or publishing.mode(st) == "full_manual" or not db.get_connection(user_id, "youtube"):
        return None
    rows = db.q("SELECT c.id, c.project_id FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.decision='approved' "
                "AND c.status='ready' AND c.file IS NOT NULL AND c.cleared IS NULL AND COALESCE(c.decided, c.created)>=? "
                "AND c.auto_posted IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM scheduled_posts s WHERE s.clip_id=c.id) "
                "AND NOT EXISTS (SELECT 1 FROM publishes pb WHERE pb.clip_id=c.id AND pb.platform='youtube') "
                "ORDER BY c.decided, c.id", (user_id, now - APPROVED_BACK))
    rows = [r for r in rows if channel.takes(r["project_id"], st)]       # the rest go to TikTok alone
    if not rows:
        return None
    try:
        return add(user_id, [r["id"] for r in rows], privacy_of(st), now)
    except ValueError:
        return None


def on_decision(user_id, clip_id, verdict):
    """Approving schedules the clip (if that's switched on); rejecting or undoing takes it off the schedule."""
    import channel
    import publishing
    if verdict == "approved":
        st = db.get_settings(user_id)
        if approved_on(st) and publishing.mode(st) != "full_manual" and db.get_connection(user_id, "youtube") \
                and channel.takes((db.get_clip(clip_id) or {}).get("project_id"), st):
            return add(user_id, [clip_id], privacy_of(st))
        return None
    db.x("UPDATE scheduled_posts SET status='cancelled', message=? WHERE user_id=? AND clip_id=? AND status='waiting'",
         ("Taken off the schedule: no longer approved", user_id, clip_id))
    return None


GONE_EVERY = 5 * 60            # how often to look whether an old post was deleted on YouTube


def last_post_url(clip_id):
    r = db.q("SELECT url FROM publishes WHERE clip_id=? AND platform='youtube' AND status='done' ORDER BY id DESC LIMIT 1",
             (clip_id,), one=True)
    return (r or {}).get("url")


def redo(user_id, clip_ids, privacy="public", now=None):
    """Make each clip again (fresh render with today's fixes) and post the new version in place of its old post.
    The new post waits until (1) the new render is done and (2) you've deleted the old post on YouTube (ClipForge
    can't delete it for you: its YouTube permission is upload + read only), then takes the next free posting time
    (or goes straight away if that time has passed)."""
    import pipeline
    import publishing
    now = now or time.time()
    st = db.get_settings(user_id)
    if publishing.mode(st) == "full_manual":
        raise ValueError("Publishing is set to Full manual, which never uploads. Pick another mode first.")
    if not db.get_connection(user_id, "youtube"):
        raise ValueError("Connect YouTube on the Publishing page first.")
    privacy = privacy if privacy in PRIVACY else "public"
    done, skipped = [], []
    for cid in clip_ids:
        c = db.get_clip(int(cid), user_id)
        if not c:
            continue
        old = last_post_url(c["id"])
        if not old:
            skipped.append({"clip_id": c["id"], "title": c["title"], "why": "it isn't on YouTube, so there's nothing to replace"})
            continue
        if c["status"] in ("queued", "rendering"):
            skipped.append({"clip_id": c["id"], "title": c["title"], "why": "it's rendering right now; try again in a minute"})
            continue
        db.x("UPDATE scheduled_posts SET status='cancelled', message='Replaced by a redo' WHERE clip_id=? AND status='waiting'",
             (c["id"],))
        db.update("clips", c["id"], status="queued")
        pipeline.submit(pipeline.render_clip_row, c["id"], prio=0)      # a post is waiting for it
        done.append({"clip_id": c["id"], "title": c["title"], "old": old, "version": (c.get("version") or 0) + 1})
    times = _free(user_id, st, _taken(user_id), now, len(done))
    for row, t in zip(done, times):
        db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, replaces_url, min_version) "
             "VALUES(?,?,?,?,?,?,?,?,?)", (user_id, row["clip_id"], "youtube", t, privacy, "waiting", now, row["old"],
                                           row["version"]))
        row["at"] = t
    return {"redo": done, "skipped": skipped}


def _redo_blocker(r, c, uid, st, now):
    """For a redo: None when it may go up now, else why it's waiting (and remembers the YouTube check)."""
    import fixposts
    import publish
    if c.get("status") in ("queued", "rendering") or (c.get("version") or 0) < (r.get("min_version") or 0):
        return "Making the fixed version…"
    if c.get("status") != "ready":
        return "The fixed version failed to render: open the clip and press Re-render"
    vid = publish.youtube_video_id(r["replaces_url"])
    if not vid or vid in fixposts.DELETED:
        return None
    if r.get("gone_checked") and now - r["gone_checked"] < GONE_EVERY and r.get("message") == WAIT_DELETE:
        return WAIT_DELETE
    try:
        token = publish.fresh_token("youtube", uid, st)
    except Exception:
        return "Can't reach YouTube to check the old post"
    there = publish.youtube_exists(token, vid)
    db.update("scheduled_posts", r["id"], gone_checked=now)
    if there is None:
        db.update("scheduled_posts", r["id"], message="Can't reach YouTube to check the old post")
        return "Can't reach YouTube to check the old post"
    if there:
        db.update("scheduled_posts", r["id"], message=WAIT_DELETE)
        return WAIT_DELETE
    return None


WAIT_DELETE = "Waiting for you to delete the old post on YouTube"


def _own(user_id, sid):
    r = db.q("SELECT * FROM scheduled_posts WHERE id=? AND user_id=?", (sid, user_id), one=True)
    if not r:
        raise LookupError("Not found.")
    return r


def move(user_id, sid, at, now=None):
    """Give a waiting clip a time you chose. It goes up then, even outside your posting hours (still 15 minutes
    after any other automatic post)."""
    now = now or time.time()
    r = _own(user_id, sid)
    if r["status"] != "waiting":
        raise ValueError("It isn't waiting any more, so its time can't be changed.")
    try:
        at = float(at)
    except (TypeError, ValueError):
        raise ValueError("Pick a date and time.")
    if at < now - 60:
        raise ValueError("That time has already passed. Pick a later one, or press Post now.")
    if at > now + 60 * 86400:
        raise ValueError("Pick a time in the next 60 days.")
    db.update("scheduled_posts", sid, at=at, manual=1, message=None)


def post_now(user_id, sid):
    """Post a waiting (or failed/skipped) scheduled clip straight away, whatever the time."""
    import publishing
    r = _own(user_id, sid)
    if r["status"] not in ("waiting", "failed", "skipped"):
        raise ValueError("It's already going up." if r["status"] == "posting" else "It's already posted.")
    if not db.get_connection(user_id, "youtube"):
        raise ValueError("Connect YouTube on the Publishing page first.")
    c = db.get_clip(r["clip_id"], user_id)
    if not c or c.get("status") != "ready" or not c.get("file") or c.get("cleared"):
        raise ValueError("The clip's video isn't ready. Open it and re-render it first.")
    if r.get("replaces_url"):
        why = _redo_blocker(r, c, user_id, db.get_settings(user_id), time.time())
        if why:
            raise ValueError(why + ".")
    body = {**_body(c, r["privacy"] or "public"), "repost": bool(r.get("replaces_url"))}
    jid = publishing.start(user_id, c, "youtube", body, how=MODE)   # ValueError if already on (unless it's a redo)
    if c.get("decision") != "approved":
        import rules
        rules.record_feedback(c, user_id, "approved", "Posted from the schedule")
    db.update("scheduled_posts", sid, status="posting", manual=1, job_id=jid, posted=time.time(), message="Uploading…")
    return jid


def cancel(user_id, sid):
    r = db.q("SELECT * FROM scheduled_posts WHERE id=? AND user_id=?", (sid, user_id), one=True)
    if not r:
        raise LookupError("Not found.")
    if r["status"] != "waiting":
        raise ValueError("It has already gone up, so it can't be taken off the schedule. Delete it on YouTube instead.")
    db.update("scheduled_posts", sid, status="cancelled", message="Taken off the schedule")


def _in_hours(st, now):
    import publishing
    if posttimes.on(st):
        return posttimes.may_start(st, now)
    a, b = publishing.window(st)
    lt = time.localtime(now)
    h = lt.tm_hour + lt.tm_min / 60
    return a <= h < b


def _last_auto_post(user_id):
    r = db.q("SELECT MAX(created) AS t FROM publishes WHERE user_id=? AND mode IN ('auto','auto_top',?)", (user_id, MODE),
             one=True)
    return (r or {}).get("t") or 0


def _body(c, privacy):
    import autopost
    return autopost.body_for(c, {"top_yt_privacy": privacy})


def due(user_id, st, now):
    """Is a scheduled clip ready to go up now? Top clips (autopost.py) let it go first: posting every 15 minutes, they
    would otherwise keep it waiting for as long as there are any."""
    import guidelines
    import publishing
    if publishing.mode(st) == "full_manual" or publishing.yt_full(st, now):
        return False
    hours = _in_hours(st, now) and not _full_today(user_id, st, now)
    for r in db.q("SELECT * FROM scheduled_posts WHERE user_id=? AND status='waiting' AND at<=?", (user_id, now)):
        c = db.get_clip(r["clip_id"], user_id)
        if (hours or r.get("manual")) and c and c.get("status") == "ready" and c.get("uncensored") not in (1, 3) \
                and guidelines.state(c, st)[0] == "ok" \
                and not (r.get("replaces_url") and _redo_blocker(r, c, user_id, st, now)):
            return True
    return False


def _remake_missing():
    """A clip waiting to replace its old post whose video was cleared away in the meantime is made again. The Speed/Jamal
    clip lost its video this way: it counted as posted, so it went first when ClipForge ran out of its space."""
    import pipeline
    for c in db.q("SELECT DISTINCT c.id FROM clips c JOIN scheduled_posts s ON s.clip_id=c.id WHERE s.status='waiting' "
                  "AND s.replaces_url IS NOT NULL AND c.status='ready' AND c.file IS NULL"):
        db.update("clips", c["id"], status="queued", cleared=None, cleared_why=None)
        pipeline.submit(pipeline.render_clip_row, c["id"], prio=0)


def _look_ahead(user_id, st, now):
    """Clips whose time has (nearly) come get their check for gambling and against the guidelines now. Top clips (autopost.py) take every
    slot until a scheduled clip has passed that check (due), so it can't wait until there's a slot free: the corrected
    Speed/Jamal clip was passed over for as long as there were top clips."""
    import guidelines
    for r in db.q("SELECT clip_id FROM scheduled_posts WHERE user_id=? AND status='waiting' AND at<=? ORDER BY at, id",
                  (user_id, now + LOOK_AHEAD)):
        c = db.get_clip(r["clip_id"], user_id)
        if c and c.get("status") == "ready" and c.get("file") and c.get("uncensored") not in (1, 3):
            guidelines.may_post(c, st, now)


def sweep(now=None):
    """Called every minute by the monitor: posts at most one due clip per account."""
    import guidelines
    import publishing
    now = now or time.time()
    _remake_missing()
    for u in db.q("SELECT DISTINCT user_id FROM connections WHERE platform='youtube'"):
        try:
            add_approved(u["user_id"], now)
        except Exception:
            import traceback
            traceback.print_exc()
        st = db.get_settings(u["user_id"])
        retime(u["user_id"], st, now)
        if publishing.mode(st) != "full_manual":
            _look_ahead(u["user_id"], st, now)
    for u in db.q("SELECT DISTINCT user_id FROM scheduled_posts WHERE status='waiting' AND at<=?", (now,)):
        uid = u["user_id"]
        st = db.get_settings(uid)
        if publishing.mode(st) == "full_manual" or not db.get_connection(uid, "youtube") or publishing.yt_full(st, now):
            continue
        if now - _last_auto_post(uid) < MIN_GAP:
            continue
        hours = _in_hours(st, now) and not _full_today(uid, st, now)
        for r in db.q("SELECT * FROM scheduled_posts WHERE user_id=? AND status='waiting' AND at<=? ORDER BY at, id",
                      (uid, now)):
            if not hours and not r.get("manual"):
                continue                     # times you set by hand go up outside your posting hours, and past the day's number
            c = db.get_clip(r["clip_id"], uid)
            no = guidelines.refusal(c)
            if no:
                db.update("scheduled_posts", r["id"], status="skipped", message=no[:300])
                continue
            if c and c.get("uncensored") in (1, 3):
                continue                     # its curse words are being starred out first
            if r.get("replaces_url") and c:
                if _redo_blocker(r, c, uid, st, now) or not guidelines.may_post(c, st, now):
                    continue
                try:
                    jid = publishing.start(uid, c, "youtube", {**_body(c, r["privacy"] or "public"), "repost": True},
                                           how=MODE)
                except ValueError as e:
                    db.update("scheduled_posts", r["id"], status="skipped", message=str(e)[:200])
                    continue
                db.update("scheduled_posts", r["id"], status="posting", job_id=jid, posted=now, message="Uploading…")
                break
            if not c or c.get("decision") == "rejected" or c.get("status") != "ready" or not c.get("file") or c.get("cleared"):
                db.update("scheduled_posts", r["id"], status="skipped",
                          message="Skipped: the clip was rejected, deleted or is being re-rendered")
                continue
            if publishing.duplicate(c["id"], "youtube"):
                db.update("scheduled_posts", r["id"], status="skipped", message="Skipped: it's already on YouTube")
                continue
            if not guidelines.may_post(c, st, now):
                continue                     # it's being checked for gambling and against the guidelines first
            try:
                jid = publishing.start(uid, c, "youtube", _body(c, r["privacy"] or "public"), how=MODE)
            except ValueError as e:
                db.update("scheduled_posts", r["id"], status="skipped", message=str(e)[:200])
                continue
            db.update("scheduled_posts", r["id"], status="posting", job_id=jid, posted=now, message="Uploading…")
            break


def job_finished(job):
    """publishing._run calls this (through alerts) once the upload is done or has failed for good."""
    import publish
    r = db.q("SELECT * FROM scheduled_posts WHERE job_id=?", (job["id"],), one=True)
    if not r:
        return None
    if job["status"] == "done":
        db.update("scheduled_posts", r["id"], status="posted", message="Posted")
    elif publish.FULL in (job.get("message") or ""):         # nothing was uploaded: it goes up once YouTube takes videos again
        db.update("scheduled_posts", r["id"], status="waiting", job_id=None, posted=None, message=None)
    else:
        db.update("scheduled_posts", r["id"], status="failed", message=(job.get("message") or "Upload failed")[:300])
    return db.q("SELECT * FROM scheduled_posts WHERE id=?", (r["id"],), one=True)


def retime(user_id, st, now):
    """Waiting clips whose time isn't one of your posting times (it was given out before they were switched on or
    changed) get the next free one. Times you set by hand stay, and so do redos, which wait for the old post to go."""
    if not posttimes.on(st):
        return
    rows = [r for r in db.q("SELECT * FROM scheduled_posts WHERE user_id=? AND status='waiting' AND COALESCE(manual,0)=0 "
                            "AND replaces_url IS NULL ORDER BY at, id", (user_id,)) if not posttimes.inside(st, r["at"])]
    if not rows:
        return
    for r, t in zip(rows, _free(user_id, st, _taken(user_id), now, len(rows))):
        db.update("scheduled_posts", r["id"], at=t)


def left_today(user_id, now=None):
    import publishing
    now = now or time.time()
    r = db.q("SELECT COUNT(*) AS n FROM scheduled_posts WHERE user_id=? AND status='waiting' AND at<?",
             (user_id, publishing._midnight(now) + 86400), one=True)
    return (r or {}).get("n") or 0


def _why_waiting(r, now, hours, gap_left, st, full=False):
    """For a clip whose time has come but that hasn't gone up yet: why, in plain words."""
    import publishing
    if r["status"] != "waiting":
        return None
    if r.get("replaces_url"):
        c = db.get_clip(r["clip_id"]) or {}
        if c.get("status") in ("queued", "rendering") or (c.get("version") or 0) < (r.get("min_version") or 0):
            return "Making the fixed version…"
        if r.get("message") == WAIT_DELETE:
            return WAIT_DELETE
    if r["at"] > now:
        return None
    if publishing.yt_full(st, now):
        return "YouTube isn’t taking more videos from your channel for now, so ClipForge tries again every 2 hours"
    if full and not r.get("manual"):
        return "Today’s videos are all up, so this goes up on the next day"
    if not hours and not r.get("manual"):
        return "Waiting for your next posting time" if posttimes.on(st) else "Waiting for your posting hours"
    if gap_left > 0:
        return f"Next in about {max(1, int(gap_left // 60) + 1)} min (posts stay 15 min apart)"
    return "Going up within a minute"


def listing(user_id, now=None):
    """For the Review Queue and Publishing page: what's coming up, and the last day of what went up."""
    import publishing
    now = now or time.time()
    st = db.get_settings(user_id)
    rows = db.q("SELECT s.*, c.title, c.score, c.version, c.thumb, pb.url, pb.status AS job_status, pb.message AS job_message "
                "FROM scheduled_posts s LEFT JOIN clips c ON c.id=s.clip_id LEFT JOIN publishes pb ON pb.id=s.job_id "
                "WHERE s.user_id=? AND (s.status='waiting' OR COALESCE(s.posted, s.created)>=?) ORDER BY s.at",
                (user_id, now - 86400))
    items = []
    hours, full = _in_hours(st, now), _full_today(user_id, st, now)
    gap_left = MIN_GAP - (now - _last_auto_post(user_id))
    for r in rows:
        if r["status"] == "cancelled":
            continue
        msg = r["message"]
        if r["status"] == "posting" and r["job_message"]:
            msg = r["job_message"]
        items.append({"id": r["id"], "clip_id": r["clip_id"], "title": r["title"] or f"Clip {r['clip_id']}",
                      "score": r["score"], "version": r["version"], "has_thumb": bool(r["thumb"]), "at": r["at"],
                      "privacy": r["privacy"], "status": r["status"], "message": msg, "url": r["url"],
                      "late": r["status"] == "waiting" and r["at"] < now - 120, "manual": bool(r.get("manual")),
                      "replaces": r.get("replaces_url"),
                      "why": _why_waiting(r, now, hours, gap_left, st, full)})
    a, b = publishing.window(st)
    return {"items": items, "window": [a, b], "per_day": publishing.daily_target(st), "post_times": posttimes.on(st), "approved_on": approved_on(st),
            "privacy": privacy_of(st),
            "mode": publishing.mode(st), "youtube": bool(db.get_connection(user_id, "youtube")),
            "waiting": sum(1 for i in items if i["status"] == "waiting")}
