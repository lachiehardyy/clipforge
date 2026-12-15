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


def test_kick_videos_count_as_replays_despite_smuggled_links(client, monkeypatch):
    """Kick's listing adds '#__youtubedl_smuggle=...' to video links; looking those up gave stubs, so no Kick video ever
    became a replay and nothing was clipped."""
    uid = me(client)
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, created) VALUES(?,?,?,?,?,?,?)",
               (uid, "kv", "kick", "kv", "https://kick.com/kv", "active", time.time()))
    c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
    link = "https://kick.com/kv/videos/abc#__youtubedl_smuggle=%7B%22availability%22%3A+%22public%22%7D"
    seen = []

    def info(url, opts, limit=150):
        seen.append(url)
        return {"id": "abc", "title": "Big stream", "duration": 7000, "timestamp": 1797257529}
    import engine
    monkeypatch.setattr(engine, "extract_limited", info)
    it = monitor._norm(monitor.ytdlp_info(link), link)
    assert seen == ["https://kick.com/kv/videos/abc"] and it["url"] == "https://kick.com/kv/videos/abc"
    assert it["state"] == "replay" and it["title"] == "Big stream"
    db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, duration) "
         "VALUES(?,?,?,?,?,?,?,?,?)", (uid, cid, "kick", "abc", link, "kick-vod video #abc", "unknown", "found", 7000))
    row = monitor._upsert(c, {"ext_id": "abc", "url": link, "title": "kick-vod video #abc", "started": None,
                              "duration": None, "state": "unknown"})          # a look-up that failed
    assert row["state"] == "replay" and row["url"] == "https://kick.com/kv/videos/abc"
    row = monitor._upsert(c, it)
    assert row["title"] == "Big stream" and row["state"] == "replay"
    db.x("DELETE FROM streams WHERE creator_id=?", (cid,))
    db.x("DELETE FROM creators WHERE id=?", (cid,))
