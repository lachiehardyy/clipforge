"""Small helpers that put rows straight into the test database."""
import json
import time

import db


def me(client):
    return db.user_for_session(client.cookies.get("cf_session"))["id"]


def project(uid, campaign_id=None, creator_id=None):
    return db.x("INSERT INTO projects(user_id, title, source, kind, status, created, campaign_id, creator_id) VALUES(?,?,?,?,?,?,?,?)",
                (uid, "Test video", "upload", "upload", "done", time.time(), campaign_id, creator_id))


def clip(pid, judge=None, text="no way bro that was insane", t0=10.0, t1=40.0, qc=None, decision=None, cap=None,
         file="projects/x/clip.mp4"):
    return db.x("INSERT INTO clips(project_id, idx, t0, t1, title, score, subs, reasons, transcript, layout, captions, status, "
                "created, judge, qc, decision, cap, file) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, 1, t0, t1, "A clip", (judge or {}).get("total", 60), "{}", "[]", text, "auto", 1, "ready", time.time(),
                 json.dumps(judge) if judge else None, json.dumps(qc) if qc else None, decision,
                 json.dumps(cap) if cap else None, file))


def judge_of(h, e, v, t, rec="review", version="judge-1"):
    total = round(0.4 * h + 0.25 * e + 0.2 * v + 0.15 * t)
    return {"version": version, "scores": {"hook": h, "engagement": e, "viral": v, "trend": t}, "total": total,
            "recommendation": rec}
