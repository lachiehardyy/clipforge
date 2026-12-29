"""Who your YouTube channel is about (Lachie, 2026-12-29).

Clip channels about one streamer or one group of friends got far more views than channels about many streamers, so YouTube
can be kept to the names in `yt_only` ("Sydeon, QuarterJade"). A clip belongs there when one of them is in its creator's name or
handle, or in its campaign's name. Everything else goes to TikTok only (bufferpost.without_youtube). No names: YouTube
takes everything, as before. Clips you schedule or post by hand go where you send them.
"""
import re

import db


def _plain(s):
    return re.sub(r"[^\w]|_", "", (s or "").lower())


def names(st):
    return [n for n in (_plain(x) for x in re.split(r"[,;\n]+", (st or {}).get("yt_only") or "")) if len(n) > 1]


def takes(project_id, st):
    """Does this project's clip go on the YouTube channel?"""
    want = names(st)
    if not want:
        return True
    import rules
    p = db.get_project(project_id)
    if not p:
        return True
    ctx = rules.context_for_project(p)
    c, k = ctx.get("creator") or {}, ctx.get("campaign") or {}
    have = [_plain(x) for x in (c.get("name"), c.get("handle"), p.get("creator_name"), k.get("name"))]
    return any(n in h for n in want for h in have)


def elsewhere(user_id, st=None):
    """Ids of the projects with clips in ClipForge that don't go on the YouTube channel."""
    st = st if st is not None else db.get_settings(user_id)
    if not names(st):
        return set()
    return {r["id"] for r in db.q("SELECT DISTINCT p.id FROM projects p JOIN clips c ON c.project_id=p.id WHERE p.user_id=? "
                                  "AND c.file IS NOT NULL AND c.cleared IS NULL", (user_id,)) if not takes(r["id"], st)}
