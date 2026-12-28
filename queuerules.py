"""Who gets into the Review Queue.

Two rules, both about the score you see on the clip (the verdict made after the final cut, not an earlier estimate):
  * nothing under your quality bar (Settings > Clip production > Quality threshold),
  * at most `max_clips_per_stream` clips per stream or video (3 unless you changed it). A stream only gets more than that
    for clips rated EXCEPTIONAL or higher, and then at most EXTRA more.

Clips are checked as they are made (below-bar clips are never rendered), and the queue applies the same rules to what
is already there, so older clips made before these rules hold back instead of flooding it. Clips held back are not
rejected: they are still in the Library. Whatever the settings or the campaign, nothing rated under LOWEST is made, kept
or posted by itself.

A campaign about one chosen video (Campaigns > "One video") has its own, easier rules: there is only that video to clip,
and it pays by views, so ClipForge makes as many clips from it as the campaign's own rules allow (Lachie, 2026-12-22).
Settings: video_more, video_score, video_confidence, video_max (defaults in autopost.py). Campaigns that take clips from
many streams, and clips without a campaign, keep the normal rules.
"""
import time

import db

# still waiting for someone: not taken out by the AI (triage.py) and not already up on YouTube
WAITING = ("c.let_go IS NULL AND NOT EXISTS (SELECT 1 FROM publishes yp WHERE yp.clip_id=c.id AND "
           "yp.platform='youtube' AND yp.status='done')")

LOWEST = 75          # no clip rated under this is ever posted, or kept waiting (Lachie, 2026-12-27); triage.py deletes them
EXCEPTIONAL = 90     # a clip this good may go past a stream's limit...
EXTRA = 2            # ...but only this many past it


def limits(st, project_id=None):
    """-> (quality bar, clips per stream; 0 = no limit), from Settings. A project made from a one-video campaign's video
    gets the easier ones."""
    import orchestrator
    cfg = orchestrator.config(st)
    bar, cap = int(round(cfg["quality_threshold"])), int(cfg["max_per_stream"])
    if project_id and one_video(project_id, st):
        return _easier(st, bar, cap)
    return bar, cap


def _easier(st, bar, cap):
    import autopost
    cfg = autopost.settings(st=st)
    return max(LOWEST, min(bar, int(autopost.score_bar(cfg, True)))), (max(cap, int(autopost.video_max(cfg))) if cap else 0)


def video_projects(user_id, st=None):
    """Ids of the projects made from the chosen video of a campaign that is still running (empty when switched off).
    A video given to a campaign by hand counts too when the campaign follows no creators (a podcast campaign whose
    approved videos are files, say): it's those videos or nothing. So does every video of a campaign that only wants
    videos about one subject (only_titles)."""
    st = st if st is not None else db.get_settings(user_id)
    if st.get("video_more") == "0":
        return set()
    today = time.strftime("%Y-%m-%d")
    return {r["id"] for r in db.q(
        "SELECT p.id FROM projects p JOIN campaigns k ON k.id=p.campaign_id WHERE p.user_id=? AND k.active=1 "
        "AND (COALESCE(k.end_date,'')='' OR k.end_date>=?) AND ((COALESCE(k.video_url,'')<>'' "
        "AND (p.id=k.video_project_id OR json_extract(p.options,'$.campaign_video')=1)) "
        "OR COALESCE(k.only_titles,'')<>'' "
        "OR (COALESCE(k.video_url,'')='' AND p.creator_id IS NULL AND p.stream_id IS NULL AND p.live_session IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM creators c WHERE c.campaign_id=k.id)))", (user_id, today))}


def one_video(project_id, st=None):
    p = db.q("SELECT user_id FROM projects WHERE id=? AND campaign_id IS NOT NULL", (project_id,), one=True)
    return bool(p) and project_id in video_projects(p["user_id"], st)


def over_cap(kept, score, cap):
    """True when a stream already has `kept` clips and one scored `score` should not be added to it."""
    if not cap or kept < cap:
        return False
    return (score or 0) < EXCEPTIONAL or kept >= cap + EXTRA


def _added_by_you(reasons):
    return "Added by you" in (reasons or "")


def held_back(user_id, st=None):
    """-> set of clip ids that are waiting for review but don't belong in the queue: under the bar, or past their
    stream's limit. Clips you approved count towards the limit; clips you made yourself from a rejected moment always show."""
    import groups
    st = st if st is not None else db.get_settings(user_id)
    normal = limits(st)
    easier, videos = _easier(st, *normal), video_projects(user_id, st)
    rows = db.q("SELECT c.id, c.project_id, c.score, c.decision, c.reasons FROM clips c JOIN projects p ON p.id=c.project_id "
                "WHERE p.user_id=? AND (c.decision IS NULL OR c.decision='approved')", (user_id,))
    if not rows:
        return set()
    src = groups.for_projects(user_id, [r["project_id"] for r in rows])
    by_group = {}
    for r in rows:
        key = (src.get(r["project_id"]) or {}).get("key") or f"p{r['project_id']}"
        by_group.setdefault(key, []).append(r)
    hidden = set()
    for clips in by_group.values():
        kept = sum(1 for r in clips if r["decision"] == "approved" or _added_by_you(r["reasons"]))
        waiting = sorted((r for r in clips if r["decision"] is None and not _added_by_you(r["reasons"])),
                         key=lambda r: (-(r["score"] if r["score"] is not None else -1), r["id"]))
        for r in waiting:
            if r["score"] is None:          # not judged yet: decided once it is
                continue
            bar, cap = easier if r["project_id"] in videos else normal
            if r["score"] < bar or over_cap(kept, r["score"], cap):
                hidden.add(r["id"])
            else:
                kept += 1
    return hidden


def awaiting_count(user_id):
    """How many clips are in the Review Queue right now (ready, waiting for you, passed the checks, not held back)."""
    rows = db.q("SELECT c.id FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.user_id=? AND c.status='ready' "
                f"AND c.decision IS NULL AND c.auto_posted IS NULL AND {WAITING} AND (c.qc IS NULL OR json_extract(c.qc,'$.ok') IS NOT 0)", (user_id,))
    if not rows:
        return 0
    hidden = held_back(user_id)
    return sum(1 for r in rows if r["id"] not in hidden)
