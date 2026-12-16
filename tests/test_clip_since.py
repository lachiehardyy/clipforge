"""Replays that streamed before the cut-off day (Settings > Only clip streams from) are never clipped automatically."""
from datetime import datetime

import db
import monitor
import pipeline

OLD = datetime(2026, 12, 15, 20, 0, tzinfo=monitor.PERTH).timestamp()
NEW = datetime(2026, 12, 16, 9, 0, tzinfo=monitor.PERTH).timestamp()


def test_cutoff_default_and_blank():
    assert monitor.clip_since({}) == datetime(2026, 12, 16, tzinfo=monitor.PERTH).timestamp()
    assert monitor.clip_since({"clip_since": ""}) == 0
    assert monitor.too_old({"started": OLD}, {}) and not monitor.too_old({"started": NEW}, {})
    assert not monitor.too_old({"started": None}, {}) and not monitor.too_old({"started": OLD}, {"clip_since": ""})


def test_to_clip_skips_old_even_newest():
    c = {"created": OLD - 86400}
    rows = [{"id": 2, "state": "replay", "started": OLD, "duration": 7200, "status": "found"},
            {"id": 1, "state": "replay", "started": OLD - 3600, "duration": 7200, "status": "found"}]
    assert monitor.to_clip(c, rows, {}) == []
    rows.insert(0, {"id": 3, "state": "replay", "started": NEW, "duration": 7200, "status": "found"})
    assert [r["id"] for r in monitor.to_clip(c, rows, {})] == [3]


def test_queue_found_skips_old(client, monkeypatch):
    started = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, prio=1: started.append(a[0]) or True)
    c = client.post("/api/creators", json={"name": "cutoff", "platform": "twitch"}).json()
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    for ext, ts in (("old1", OLD), ("new1", NEW)):
        db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, duration, started, found) "
             "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, c["id"], "twitch", ext, f"https://www.twitch.tv/videos/{ext}", ext,
                                               "replay", "found", 7200, ts, ts))
    pids = monitor.queue_found(uid)
    titles = [db.get_project(p)["title"] for p in pids]
    assert titles == ["new1"]


def test_cancelled_project_is_discarded_on_restart(client, tmp_path):
    c = client.post("/api/creators", json={"name": "restart", "platform": "twitch"}).json()
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    pid = db.x("INSERT INTO projects(user_id, title, status, created) VALUES(?,?,?,?)", (uid, "x", "cancelling", NEW))
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, state, status, project_id) "
               "VALUES(?,?,?,?,?,?,?)", (uid, c["id"], "twitch", "gone1", "replay", "processing", pid))
    pipeline.init(pipeline.DATA)
    assert db.get_project(pid) is None
    s = db.q("SELECT status, project_id FROM streams WHERE id=?", (sid,), one=True)
    assert s["status"] == "skipped" and s["project_id"] is None
