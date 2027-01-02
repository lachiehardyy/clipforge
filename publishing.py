"""Publishing jobs: one row in `publishes` per clip and platform, with retries, duplicate protection and the three
publishing modes.

Modes (Settings → Publishing):
  manual_review  (default) ClipForge uploads only clips you approved, and only when you press Publish.
  campaign_auto  (off unless you switch it on) ClipForge may post a clip by itself, but only when every gate in
                 auto_gates() passes: a learned ranker trained on enough of your decisions, a campaign you joined
                 and marked as OK for automatic posting, permission for that platform, a connected account, a passed
                 quality check, and a Viral Judge "publish" verdict above your minimum.
  full_manual    ClipForge never uploads. Export the file, post it yourself, and mark it as posted.

Instagram has no upload connection in ClipForge: its official Graph API needs a Business or Creator account linked
to a Facebook app, and the video at a public web address, which a local app doesn't have. Post to Instagram by hand.
"""
import json
import threading
import time
from pathlib import Path

import censor
import db
import publish

MODES = ("manual_review", "campaign_auto", "full_manual")
UPDATING = "ClipForge is restarting into a new version. Try again in a minute."
ACTIVE = ("queued", "uploading", "processing", "retrying", "done")
AUTO_MODES = ("auto", "auto_top", "auto_tt", "scheduled")     # posts ClipForge makes by itself
MIN_AUTO_OUTCOMES = 30
INSTAGRAM_NOTE = ("Instagram isn't connected: its official API needs a Business or Creator account linked to a Facebook "
                  "app, and the video at a public web address. Export the clip and post it in the Instagram app, then "
                  "mark it as posted here.")
_lock = threading.Lock()


def mode(st):
    m = st.get("publish_mode") or "manual_review"
    return m if m in MODES else "manual_review"


def duplicate(clip_id, platform):
    """An earlier job for the same clip and platform that is running, waiting to retry, or already posted."""
    return db.q(f"SELECT * FROM publishes WHERE clip_id=? AND platform=? AND status IN ({','.join('?' * len(ACTIVE))}) "
                "ORDER BY id DESC LIMIT 1", (clip_id, platform, *ACTIVE), one=True)


def safe_opts(body):
    """What is kept on the job so a retry uploads the same thing (never any tokens or secrets)."""
    keep = ("title", "description", "yt_privacy", "tt_privacy", "tt_mode")
    return {k: censor.text(body.get(k)) for k in keep if body.get(k) is not None}


def start(user_id, clip, platform, body, how="manual"):
    """Create the job and start it. -> job id. Raises ValueError for a duplicate unless body['repost'] is set, and for
    a clip against the community guidelines (guidelines.py), whoever asks."""
    import autoupdate
    import guidelines
    if autoupdate.installing():
        raise ValueError(UPDATING)
    no = guidelines.refusal(clip)
    if no:
        raise ValueError(no)
    if how in AUTO_MODES and clip.get("uncensored"):
        raise ValueError("Not posted: the video has a curse word in it that isn't starred out or muted.")
    with _lock:
        d = duplicate(clip["id"], platform)
        if d and not body.get("repost"):
            what = "is already on" if d["status"] == "done" else "is already being posted to"
            raise ValueError(f"This clip {what} {publish.PLATFORMS[platform]['label']}. Tick 'post it again' to post a second copy.")
        jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, message, created, attempts, max_attempts, mode, "
                   "opts, updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (clip["id"], user_id, platform, "queued", "Starting…", time.time(), 0, 3, how,
                    json.dumps(safe_opts(body)), time.time()))
    _launch(jid, user_id, platform, clip, safe_opts(body))
    return jid


def _launch(jid, user_id, platform, clip, opts):
    import pipeline               # pipeline.DATA is the data folder
    opts = safe_opts(opts)        # also for a retry of a post made before curse words were starred out
    threading.Thread(target=_run, args=(jid, user_id, platform, str(Path(pipeline.DATA) / clip["file"]), opts),
                     daemon=True).start()


def _run(jid, user_id, platform, path, opts):
    publish.run_publish(jid, user_id, platform, path, opts)
    finished(jid)


def finished(jid, when=None):
    """Once a job is done or has failed: campaign tracking and alerts. `when`: the moment it really went up. A TikTok
    post that Buffer is still working on comes back here later (bufferpost.check)."""
    try:                                       # a campaign clip that went up waits to be submitted to the campaign
        j = db.q("SELECT clip_id, user_id, platform, status, url FROM publishes WHERE id=?", (jid,), one=True)
        if j and j["status"] == "done":
            import campaigns
            campaigns.on_posted(j["user_id"], j["clip_id"], j["platform"], j["url"], when)
    except Exception as e:
        print("campaign submission tracking failed:", e)
    try:
        import alerts
        alerts.auto_post_result(jid)          # only does anything for automatic posts
    except Exception as e:
        print("phone alert failed:", e)


def retry_sweep(now=None):
    """Start the jobs whose retry time has come (called every minute by the monitor)."""
    import guidelines
    import posttimes
    now = now or time.time()
    for r in db.q("SELECT * FROM publishes WHERE status='retrying' AND next_try IS NOT NULL AND next_try<=?", (now,)):
        if r["mode"] in AUTO_MODES and not posttimes.may_start(db.get_settings(r["user_id"]), now, posttimes.LAST_TIKTOK) \
                and not (db.get_clip(r["clip_id"]) or {}).get("instant") \
                and not db.q("SELECT 1 FROM scheduled_posts WHERE job_id=? AND manual=1", (r["id"],), one=True):
            continue                  # waits for your next posting time, unless you chose this post's time yourself or it
                                      # is a standout live moment (instant.py)
        clip = db.get_clip(r["clip_id"])
        if not clip or not clip.get("file"):
            db.update("publishes", r["id"], status="error", message="The clip file is gone, so it can't be posted.")
            continue
        no = guidelines.refusal(clip)
        if no:
            db.update("publishes", r["id"], status="error", next_try=None, message=no)
            continue
        db.update("publishes", r["id"], status="queued", next_try=None, message="Trying again…")
        _launch(r["id"], r["user_id"], r["platform"], clip, json.loads(r["opts"] or "{}"))


CUT_WAIT = 30 * 60         # a video can take a while to show up on the channel
CUT_BACK = 14 * 86400      # older cut-off uploads are left alone
CUT_TRIES = 3              # an upload that is cut off this often isn't tried again by itself
_cut = {"at": 0}


def _plain(title):
    return " ".join((title or "").replace("<", "").replace(">", "").split()).lower()


def cutoff_sweep(now=None):
    """Automatic YouTube posts whose connection was lost half way (the Mac went to sleep, mostly): look on the channel. Is
    the video there, the post is done after all. If it isn't, the clip gets its turn again. When it can't be told, nothing
    happens, so a clip never goes up twice."""
    now = now or time.time()
    if now - _cut["at"] < 600:
        return
    _cut["at"] = now
    users = {}
    for j in db.q("SELECT * FROM publishes p WHERE platform='youtube' AND status='error' AND COALESCE(stage,'')='upload' AND "
                  "mode IN ('auto','auto_top','scheduled') AND INSTR(COALESCE(message,''), ?)>0 AND created>=? AND COALESCE(updated,created)<=? "
                  "AND NOT EXISTS (SELECT 1 FROM publishes n WHERE n.clip_id=p.clip_id AND n.platform='youtube' AND n.id>p.id) ORDER BY id",
                  (publish.CUT_OFF, now - CUT_BACK, now - CUT_WAIT)):
        users.setdefault(j["user_id"], []).append(j)
    for uid, jobs in users.items():
        try:
            token = publish.fresh_token("youtube", uid, db.get_settings(uid))
            there = publish.youtube_sent_since(token, min(j["created"] for j in jobs) - 300)
        except Exception as e:
            print("couldn't look on YouTube for cut-off uploads:", e)
            continue
        known = {publish.youtube_video_id(r["url"]) for r in db.q("SELECT url FROM publishes WHERE platform='youtube' AND url IS NOT NULL")}
        new = [v for v in there if v["id"] not in known]
        for j in jobs:
            _settle(j, new, now)


def _settle(j, new, now):
    import bufferpost
    import campaigns
    title = (json.loads(j["opts"] or "{}").get("title") or "").strip()
    sent = campaigns.tagged(bufferpost._campaign_of(j["clip_id"])[0], "youtube", title, 100)[:100]
    near = [v for v in new if j["created"] - 300 <= v["at"] <= (j["updated"] or j["created"]) + CUT_WAIT]
    same = [v for v in near if _plain(v["title"]) in (_plain(sent), _plain(title))]
    up = next((v for v in same if v["state"] in ("uploaded", "processed")), None)
    if up:
        new.remove(up)
        if j["mode"] == "auto_top":
            db.update("clips", j["clip_id"], auto_posted=up["at"])
        db.update("publishes", j["id"], status="done", stage="done", updated=now, url=f"https://youtube.com/shorts/{up['id']}",
                  message="Uploaded to YouTube. The connection was lost at the end, but the video is there.")
        finished(j["id"], when=up["at"])
        return
    if [v for v in near if v["state"] not in ("failed", "deleted")]:
        return                    # a video ClipForge doesn't know went up around then: it could be this one, so leave it for you
    cuts = db.q("SELECT COUNT(*) AS n FROM publishes WHERE clip_id=? AND platform='youtube' AND stage=?",
                (j["clip_id"], publish.NOT_UP), one=True)["n"] + 1
    if cuts >= CUT_TRIES:
        db.update("publishes", j["id"], updated=now, message=f"The upload was cut off {cuts} times and isn't on YouTube. "
                                                             "Press Try again now when your connection is steady.")
        return
    db.update("publishes", j["id"], stage=publish.NOT_UP, updated=now,
              message="The upload was cut off and isn't on YouTube. ClipForge posts it again at its next turn.")
    if j["mode"] == "scheduled":
        db.x("UPDATE scheduled_posts SET status='waiting', job_id=NULL, posted=NULL, message=NULL WHERE job_id=? AND status='failed'", (j["id"],))


def retry_now(job):
    if job["status"] not in ("error", "retrying"):
        raise ValueError("Only a failed or waiting job can be retried.")
    import autoupdate
    if autoupdate.installing():
        raise ValueError(UPDATING)
    clip = db.get_clip(job["clip_id"])
    if not clip or clip["status"] != "ready":
        raise ValueError("The clip isn't ready.")
    import guidelines
    no = guidelines.refusal(clip)
    if no:
        raise ValueError(no)
    db.update("publishes", job["id"], status="queued", next_try=None, message="Trying again…",
              max_attempts=max(job.get("max_attempts") or 3, (job.get("attempts") or 0) + 1))
    _launch(job["id"], job["user_id"], job["platform"], clip, json.loads(job.get("opts") or "{}"))


# ---------------------------------------------------------------- automatic posting for campaigns

def auto_gates(user_id, st=None):
    """Account-level conditions for automatic posting, each with a plain reason. All must pass."""
    import intel
    st = st or db.get_settings(user_id)
    gates = []

    def add(label, ok, detail):
        gates.append({"label": label, "ok": bool(ok), "detail": detail})

    add("Campaign automation switched on", mode(st) == "campaign_auto", "Settings → Publishing → Mode")
    try:
        need = max(MIN_AUTO_OUTCOMES, int(st.get("auto_min_outcomes") or MIN_AUTO_OUTCOMES))
    except ValueError:
        need = MIN_AUTO_OUTCOMES
    v = db.q("SELECT * FROM score_versions WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1", (user_id,), one=True)
    add("Learned ranker trained on enough of your decisions", v and (v["trained_on"] or 0) >= need,
        f"{v['name']} learned from {v['trained_on']} decisions (needs {need})" if v else
        f"No learned ranker switched on yet ({len(intel.outcomes(user_id))} of {need} decisions)")
    conns = [p for p in publish.PLATFORMS if db.get_connection(user_id, p)]
    add("An account is connected", conns, ", ".join(publish.PLATFORMS[p]["label"] for p in conns) or "none")
    return gates


def auto_candidates(user_id, st=None, now=None):
    """Clips that would be posted automatically right now, with the platform. Only if all account gates pass."""
    import bufferpost
    import autopost
    import guidelines
    import permissions
    import queuerules
    import rules
    st = st or db.get_settings(user_id)
    cfg = autopost.settings(st=st)
    via_buffer = bool(bufferpost.connection(user_id))     # then TikTok gets every YouTube post by itself (bufferpost.sweep)
    if not all(g["ok"] for g in auto_gates(user_id, st)):
        return []
    now = now or time.time()
    try:
        floor = max(queuerules.CAMPAIGN, int(st.get("auto_min_score") or 80))
    except ValueError:
        floor = 80
    out = []
    rows = db.q("SELECT c.*, p.campaign_id AS camp_id, p.creator_id AS cr_id FROM clips c JOIN projects p ON p.id=c.project_id "
                "JOIN campaigns k ON k.id=p.campaign_id WHERE p.user_id=? AND c.status='ready' AND k.auto_publish_ok=1 "
                "AND k.joined=1 AND k.active=1 AND c.created>=? AND (c.decision IS NULL OR c.decision='approved')",
                (user_id, now - 2 * 86400))
    for c in rows:
        j = json.loads(c["judge"] or "null") or {}
        qc = json.loads(c["qc"] or "null") or {}
        if j.get("recommendation") != "publish" or (j.get("total") or 0) < floor or qc.get("ok") is not True:
            continue
        if c.get("qa") == "fail" or c.get("uncensored") or guidelines.reason(c):
            continue
        if autopost.check_of(c) and not autopost.passed(c, cfg):
            continue              # its hook failed the check for top clips: it gets a new one first (triage.py)
        proj = db.get_project(c["project_id"])
        for plat in publish.PLATFORMS:
            if plat == "tiktok" and via_buffer:
                continue
            if not db.get_connection(user_id, plat) or duplicate(c["id"], plat):
                continue
            if plat == "youtube" and (yt_full(st, now) or autopost.on(cfg)):
                continue          # top clips go to YouTube in one line, with campaign clips first (autopost.in_order)
            if db.q("SELECT 1 FROM publishes WHERE clip_id=? AND platform=? AND mode='auto' AND status='error' AND COALESCE(stage,'')<>'cut' "
                    "AND INSTR(COALESCE(message,''), ?)=0 LIMIT 1", (c["id"], plat, publish.FULL), one=True):
                continue          # an automatic try already failed: you get an alert, and it's left for you to retry
            if not rules.platform_allowed(proj, plat)[0]:
                continue
            if c["cr_id"] and not permissions.check(c["cr_id"], platform=plat, campaign_id=c["camp_id"])[0]:
                continue
            out.append((c, plat))
    return out


# ---------------------------------------------------------------- daily schedule for automatic posts
# `daily_posts` ("Videos to post a day" on the Publishing page) is the one limit for everything ClipForge posts by itself:
# top clips (autopost.py), scheduled and approved clips (postplan.py) and Campaign automation together. A clip that goes to
# YouTube and TikTok counts once. What you post by hand isn't held back.
# Campaign automation aims for that many clips a day (default 10), spread evenly between `post_from` and `post_until`
# (your Mac's local time, default 9:00 to 22:00). One clip goes out per time slot, to every platform it is allowed on.
# If there aren't enough clips that pass every check, it posts fewer: it never lowers the bar to hit the number.

DEFAULT_DAILY, MAX_DAILY = 10, 50
DEFAULT_FROM, DEFAULT_UNTIL = 9, 22
MIN_GAP = 15 * 60          # never two automatic posts closer than 15 minutes, even when catching up


def _int(st, key, default, lo, hi):
    try:
        v = int(float(st.get(key) or default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def daily_target(st):
    """The most clips ClipForge posts by itself in a day, all kinds together."""
    return _int(st, "daily_posts", DEFAULT_DAILY, 1, MAX_DAILY)


def window(st):
    a = _int(st, "post_from", DEFAULT_FROM, 0, 23)
    b = _int(st, "post_until", DEFAULT_UNTIL, 1, 24)
    if b <= a:
        b = min(24, a + 1)
    return a, b


def _midnight(now):
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def slots(st, now=None):
    """Today's posting times (epoch seconds), evenly spread: the first at the start of the window. With posting times
    switched on (posttimes.py), they're spread over today's chosen hours instead."""
    import posttimes
    now = now or time.time()
    n = daily_target(st)
    if posttimes.on(st):
        return posttimes.slots(st, now, n)
    a, b = window(st)
    base = _midnight(now)
    step = (b - a) * 3600 / n
    return [base + a * 3600 + i * step for i in range(n)]


FULL_WAIT = 2 * 3600        # YouTube takes no more videos from the channel for now: try one clip this often until it does


def yt_full(st, now=None):
    """Did YouTube just refuse a clip because the channel has uploaded too many (publish.FULL)?"""
    return (now or time.time()) - float(st.get("yt_full") or 0) < FULL_WAIT


def _auto_jobs_today(user_id, now=None):
    now = now or time.time()
    # every kind of automatic post uses up the same day's number, so they never add up to more than you asked for
    return db.q("SELECT clip_id, MIN(created) AS t0, MAX(created) AS t, MIN(status='error') AS failed FROM publishes "
                "WHERE user_id=? AND mode IN ('auto','auto_top','scheduled') AND created>=? "
                "GROUP BY clip_id", (user_id, _midnight(now)))


def posted_today(user_id, now=None):
    """Clips ClipForge started posting by itself today (one clip sent to YouTube and TikTok counts once)."""
    return len(_auto_jobs_today(user_id, now))


def times_today(user_id, now=None):
    return [j["t0"] for j in _auto_jobs_today(user_id, now)]


def daily_state(user_id, st=None, now=None):
    """For "Videos to post a day" on the Publishing page. A failed post uses up one of the day's posts (so a broken
    connection isn't tried with clip after clip), but isn't counted as posted. fits: how many your posting times can hold
    [today, the shortest day, the longest day], or None when posting times are off."""
    import posttimes
    st = st or db.get_settings(user_id)
    now = now or time.time()
    jobs = _auto_jobs_today(user_id, now)
    failed = sum(1 for j in jobs if j["failed"])
    return {"per_day": daily_target(st), "max": MAX_DAILY, "posted": len(jobs) - failed, "failed": failed,
            "fits": posttimes.fits(st, now) if posttimes.on(st) else None}


def schedule_state(user_id, st=None, now=None):
    """Where today's plan stands, in plain words, for the Publishing page."""
    st = st or db.get_settings(user_id)
    now = now or time.time()
    import posttimes
    sl = slots(st, now)
    target = min(daily_target(st), len(sl))      # your posting times can hold fewer than daily_posts
    first = posttimes.clock(posttimes.next_start(st, _midnight(now) + 86400 - 1)) if posttimes.on(st) else f"{window(st)[0]}:00"
    done = posted_today(user_id, now)
    due = sum(1 for t in sl if t <= now)
    ready = len({c["id"] for c, _ in auto_candidates(user_id, st, now)}) if mode(st) == "campaign_auto" else 0
    nxt = next((t for t in sl if t > now), None) if done >= due else now
    gates_ok = mode(st) == "campaign_auto" and all(g["ok"] for g in auto_gates(user_id, st))
    if done >= target or not gates_ok or not ready:
        nxt = None
    if mode(st) != "campaign_auto":
        note = "Campaign automation is off, so nothing is posted automatically."
    elif not gates_ok:
        note = ("Campaign automation is waiting on the checks marked ✗ above, so it posts nothing until they all pass. "
                "Top clips and scheduled clips still go up.")
    elif done >= target:
        note = f"Today's target is reached ({done} of {target}). The next posts go out from {first}{'' if posttimes.on(st) else ' tomorrow'}."
    elif ready == 0:
        note = (f"No clips pass every check right now, so the next slot will be skipped until one does. "
                f"ClipForge never lowers the bar to reach {target} a day.")
    elif ready < target - done:
        note = (f"Only {ready} clip{'s' if ready != 1 else ''} ready that pass every check, and {target - done} more "
                f"to go today. Expect fewer than {target} unless more good clips come in from your campaigns.")
    else:
        note = f"On track: {ready} clips ready for the {target - done} slots left today."
    return {"target": target, "post_times": posttimes.on(st), "window": list(window(st)), "slots": sl, "posted_today": done, "ready_now": ready,
            "next_post": nxt, "note": note}


def _rank(c):
    j = json.loads(c["judge"] or "null") or {}
    return -(j.get("total") or 0), -(c.get("created") or 0)


def auto_sweep(notify=None, now=None):
    """Called every minute. When a time slot is due, post the best clip that passes every gate to each platform it's
    allowed on. Uses your privacy defaults (private / only me unless you chose otherwise). The phone alert goes out
    when each upload finishes (alerts.auto_post_result)."""
    import guidelines
    import postplan
    import posttimes
    now = now or time.time()
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        if mode(st) != "campaign_auto" or not posttimes.may_start(st, now):
            continue
        jobs = _auto_jobs_today(u["id"], now)
        done = len(jobs)
        due = sum(1 for t in slots(st, now) if t <= now)
        if done >= min(due, daily_target(st) - postplan.reserved_today(u["id"], st, now)):
            continue
        if jobs and now - max(j["t"] for j in jobs) < MIN_GAP:
            continue
        by_clip = {}
        for c, plat in auto_candidates(u["id"], st, now):
            if c["id"] in by_clip or guidelines.may_post(c, st, now):       # waits until the picture has been checked too
                by_clip.setdefault(c["id"], (c, []))[1].append(plat)
        if not by_clip:
            continue
        c, plats = sorted(by_clip.values(), key=lambda x: _rank(x[0]))[0]
        cap = json.loads(c["cap"] or "null") or {}
        tags = " ".join("#" + t.lstrip("#") for t in cap.get("tags") or [])
        body = {"title": (cap.get("post_title") or cap.get("title") or c["title"] or "")[:100], "description": ((cap.get("main") or "") + "\n\n" + tags).strip(),
                "yt_privacy": st.get("auto_yt_privacy") or "private", "tt_privacy": st.get("auto_tt_privacy") or "SELF_ONLY"}
        for plat in plats:
            try:
                start(u["id"], c, plat, body, how="auto")
            except ValueError:
                pass
