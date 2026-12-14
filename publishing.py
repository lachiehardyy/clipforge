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

import db
import publish

MODES = ("manual_review", "campaign_auto", "full_manual")
ACTIVE = ("queued", "uploading", "processing", "retrying", "done")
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
    return {k: body.get(k) for k in keep if body.get(k) is not None}


def start(user_id, clip, platform, body, how="manual"):
    """Create the job and start it. -> job id. Raises ValueError for a duplicate unless body['repost'] is set."""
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
    threading.Thread(target=publish.run_publish, args=(jid, user_id, platform, str(Path(pipeline.DATA) / clip["file"]), opts),
                     daemon=True).start()


def retry_sweep(now=None):
    """Start the jobs whose retry time has come (called every minute by the monitor)."""
    now = now or time.time()
    for r in db.q("SELECT * FROM publishes WHERE status='retrying' AND next_try IS NOT NULL AND next_try<=?", (now,)):
        clip = db.get_clip(r["clip_id"])
        if not clip or not clip.get("file"):
            db.update("publishes", r["id"], status="error", message="The clip file is gone, so it can't be posted.")
            continue
        db.update("publishes", r["id"], status="queued", next_try=None, message="Trying again…")
        _launch(r["id"], r["user_id"], r["platform"], clip, json.loads(r["opts"] or "{}"))


def retry_now(job):
    if job["status"] not in ("error", "retrying"):
        raise ValueError("Only a failed or waiting job can be retried.")
    clip = db.get_clip(job["clip_id"])
    if not clip or clip["status"] != "ready":
        raise ValueError("The clip isn't ready.")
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
    import permissions
    import rules
    st = st or db.get_settings(user_id)
    if not all(g["ok"] for g in auto_gates(user_id, st)):
        return []
    now = now or time.time()
    try:
        floor = max(70, int(st.get("auto_min_score") or 80))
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
        if c.get("qa") == "fail":
            continue
        proj = db.get_project(c["project_id"])
        for plat in publish.PLATFORMS:
            if not db.get_connection(user_id, plat) or duplicate(c["id"], plat):
                continue
            if not rules.platform_allowed(proj, plat)[0]:
                continue
            if c["cr_id"] and not permissions.check(c["cr_id"], platform=plat, campaign_id=c["camp_id"])[0]:
                continue
            out.append((c, plat))
    return out


def auto_sweep(notify, now=None):
    """Post what passes every gate. Uses your privacy defaults (private / only me unless you chose otherwise)."""
    now = now or time.time()
    for u in db.q("SELECT id FROM users"):
        st = db.get_settings(u["id"])
        if mode(st) != "campaign_auto":
            continue
        try:
            cap_n = int(st.get("max_daily_posts") or 3)
        except ValueError:
            cap_n = 3
        done = db.q("SELECT COUNT(*) AS n FROM publishes WHERE user_id=? AND mode='auto' AND created>=?",
                    (u["id"], now - 86400), one=True)["n"]
        for c, plat in auto_candidates(u["id"], st, now):
            if done >= cap_n:
                break
            done += 1
            cap = json.loads(c["cap"] or "null") or {}
            tags = " ".join("#" + t.lstrip("#") for t in cap.get("tags") or [])
            body = {"title": (cap.get("title") or c["title"] or "")[:100], "description": ((cap.get("main") or "") + "\n\n" + tags).strip(),
                    "yt_privacy": st.get("auto_yt_privacy") or "private", "tt_privacy": st.get("auto_tt_privacy") or "SELF_ONLY"}
            try:
                start(u["id"], c, plat, body, how="auto")
                notify(u["id"], f"Posted '{c['title']}' to {publish.PLATFORMS[plat]['label']} automatically (campaign automation).",
                       f"#/clip/{c['id']}")
            except ValueError:
                pass
