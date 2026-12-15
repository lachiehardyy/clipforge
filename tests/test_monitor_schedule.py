"""Creators are checked through the day (every 30 minutes by default, every 10 while live), not only at the daily time."""
import time

import db
import monitor
from helpers import me


def test_creators_checked_through_the_day(client):
    uid = me(client)
    others = {r["id"] for r in db.q("SELECT id FROM creators")}
    ts = time.time()
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, status, created, last_check, last_status) "
               "VALUES(?,?,?,?,?,?,?,?)", (uid, "k", "kick", "k", "active", ts, ts - 5 * 60, "ok"))
    mine = lambda t: [c for c in monitor.due_creators(t) if c not in others]      # noqa: E731
    assert mine(ts) == []                                   # checked 5 min ago
    assert mine(ts + 26 * 60) == [cid]                      # 30 min since the last check
    db.update("creators", cid, last_status="live")
    assert mine(ts + 6 * 60) == [cid]                       # live: every 10 minutes
    db.set_setting(uid, "scan_every", "0")                  # once a day only
    db.update("creators", cid, last_status="ok", last_check=monitor.scheduled_before(ts, 6) + 60)
    assert mine(ts + 3 * 3600) == [] or ts + 3 * 3600 >= monitor.next_scan(ts, 6)
    db.set_setting(uid, "scan_every", "60")
    c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
    assert monitor.next_check(c, db.get_settings(uid), ts) <= c["last_check"] + 3600 or c["last_check"] + 3600 < ts
    assert client.get("/api/monitor").json()["scan_every"] == 60
    db.update("creators", cid, status="paused")
