"""Who gets into the Review Queue.

Two rules, both about the score you see on the clip (the verdict made after the final cut, not an earlier estimate):
  * nothing under your quality bar (Settings > Clip production > Quality threshold),
  * at most `max_clips_per_stream` clips per stream or video (3 unless you changed it). A stream only gets more than that
    for clips rated EXCEPTIONAL or higher, and then at most EXTRA more.

Clips are checked as they are made (below-bar clips are never rendered), and the queue applies the same rules to what
is already there, so older clips made before these rules hold back instead of flooding it. Clips held back are not
deleted or rejected: they are still in the Library.
"""
import db

# still waiting for someone: not taken out by the AI (triage.py) and not already up on YouTube
WAITING = ("c.let_go IS NULL AND NOT EXISTS (SELECT 1 FROM publishes yp WHERE yp.clip_id=c.id AND "
           "yp.platform='youtube' AND yp.status='done')")

EXCEPTIONAL = 90     # a clip this good may go past a stream's limit...
EXTRA = 2            # ...but only this many past it


def limits(st):
    """-> (quality bar, clips per stream; 0 = no limit), from Settings."""
    import orchestrator
    cfg = orchestrator.config(st)
    return int(round(cfg["quality_threshold"])), int(cfg["max_per_stream"])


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
    bar, cap = limits(st if st is not None else db.get_settings(user_id))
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
