"""Which stream or video each clip came from, so the Review Queue can show clips grouped by their source:
creator, the stream/video title and when it went out, newest first.

A clip's project points at its source in one of three ways:
- a replay found by creator monitoring: projects.stream_id (the stream's own title and start time)
- a moment cut while the creator was live: projects.live_session (each cut is its own project, so they are pulled
  together by session, and joined to the replay's stream row once monitoring has found it)
- a pasted link or upload: the project itself (release date from the site, saved in projects.ingest)
Nothing is stored for this: it is worked out each time, so clips already in the queue are grouped too.
"""
import json
import threading
import time
import traceback

import db
import monitor

LIVE_SLACK = 15 * 60        # a live session may start a little before the platform's own start time


def _j(s):
    try:
        return json.loads(s or "{}") or {}
    except ValueError:
        return {}


def _stream_group(s, who):
    return {"key": f"s{s['id']}", "creator": who, "title": s["title"] or "Untitled stream", "platform": s["platform"],
            "released": s["started"] or s["found"], "estimated": not s["started"], "url": s["url"], "live": False}


def for_projects(user_id, pids):
    """-> {project id: {key, creator, title, platform, released, estimated, url, live}} for the given projects."""
    pids = sorted({int(p) for p in pids if p})
    if not pids:
        return {}
    marks = ",".join("?" * len(pids))
    projects = db.q(f"SELECT p.id, p.title, p.source, p.kind, p.stream_id, p.live_session, p.ingest, p.created, p.platform, "
                    f"p.creator_id, p.creator_name, cr.name AS cname, cr.handle AS chandle FROM projects p "
                    f"LEFT JOIN creators cr ON cr.id=p.creator_id WHERE p.user_id=? AND p.id IN ({marks})", [user_id, *pids])
    streams = {s["id"]: s for s in db.q(
        f"SELECT * FROM streams WHERE user_id=? AND (project_id IN ({marks}) OR id IN "
        f"(SELECT stream_id FROM projects WHERE id IN ({marks})))", [user_id, *pids, *pids])}
    by_project = {s["project_id"]: s for s in streams.values() if s["project_id"]}
    sessions, session_stream = {}, {}
    out = {}
    for p in projects:
        ing = _j(p["ingest"])
        who = p["cname"] or p["creator_name"] or ing.get("uploader") or p["chandle"] or (p["platform"] or "").title() or "Unknown creator"
        s = streams.get(p["stream_id"]) or by_project.get(p["id"])
        if s is None and p["kind"] == "url" and not p["live_session"]:
            # a pasted link to a stream that creator monitoring also knows about
            k = monitor.video_key(p["source"])
            if k:
                s = db.q("SELECT * FROM streams WHERE user_id=? AND platform=? AND ext_id=?", (user_id, *k), one=True)
        if s:
            out[p["id"]] = _stream_group(s, who)
            continue
        if p["live_session"]:
            sid = p["live_session"]
            if sid not in sessions:
                sessions[sid] = db.q("SELECT * FROM live_sessions WHERE id=?", (sid,), one=True)
                session_stream[sid] = _stream_for_session(sessions[sid])
            ls, s = sessions[sid], session_stream[sid]
            if s:
                out[p["id"]] = _stream_group(s, who)
                continue
            title = (ls or {}).get("title") or f"{who} live stream"
            when = (ls or {}).get("stream_started") or (ls or {}).get("created") or p["created"]
            out[p["id"]] = {"key": f"l{sid}", "creator": who, "title": title, "platform": p["platform"], "released": when,
                            "estimated": not (ls or {}).get("stream_started"), "url": None, "live": True}
            continue
        rel = ing.get("released")
        out[p["id"]] = {"key": f"p{p['id']}", "creator": who, "title": p["title"] or "Untitled video", "platform": p["platform"],
                        "released": rel or p["created"], "estimated": not rel,
                        "url": p["source"] if p["kind"] == "url" else None, "live": False}
    return out


def _stream_for_session(ls):
    """The replay (streams row) of the broadcast a live session watched, once creator monitoring has found it."""
    if not ls or not ls.get("creator_id"):
        return None
    t = ls.get("stream_started") or ls["created"]
    best = None
    for s in db.q("SELECT * FROM streams WHERE creator_id=? AND started IS NOT NULL AND started<=?",
                  (ls["creator_id"], t + LIVE_SLACK)):
        end = s["started"] + (s["duration"] or 12 * 3600)
        if s["started"] - LIVE_SLACK <= t <= end and (best is None or s["started"] > best["started"]):
            best = s
    return best


# ------------------------------------------------------------------ release dates for clips already in the queue

def backfill_release_dates(user_id=None):
    """Pasted links clipped before release dates were saved: look each one up once (a few seconds, no download) so its
    group shows when the video went out instead of when it was added. Only projects with clips still waiting for review."""
    import engine
    q = ("SELECT DISTINCT p.id, p.source, p.ingest FROM projects p JOIN clips c ON c.project_id=p.id "
         "WHERE p.kind='url' AND p.stream_id IS NULL AND p.live_session IS NULL AND c.decision IS NULL")
    rows = db.q(q + (" AND p.user_id=?" if user_id else ""), (user_id,) if user_id else ())
    done = 0
    for p in rows:
        ing = _j(p["ingest"])
        if ing.get("released") or ing.get("released_checked"):
            continue
        info = None
        try:
            info = engine.probe_url(p["source"])
        except Exception:
            traceback.print_exc()
        cur = _j((db.get_project(p["id"]) or {}).get("ingest"))
        cur["released_checked"] = time.time()
        if info and info.get("released"):
            cur["released"] = info["released"]
            done += 1
        if info and info.get("uploader") and not cur.get("uploader"):
            cur["uploader"] = info["uploader"]
        db.update("projects", p["id"], ingest=json.dumps(cur))
    return done


def start_backfill():
    def run():
        time.sleep(20)            # let startup settle first
        try:
            backfill_release_dates()
        except Exception:
            traceback.print_exc()
    threading.Thread(target=run, daemon=True, name="release-dates").start()
