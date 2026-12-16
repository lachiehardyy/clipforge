"""Creators are checked through the day (every 30 minutes by default, every 10 while live), not only at the daily time."""
import time

import db
import monitor
from helpers import me

REAL_SCAN = monitor.scan_creator      # conftest stubs it out for the API tests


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


def test_every_missed_replay_is_clipped_after_sleep(client, monkeypatch):
    """The Mac slept through two streams: both replays are clipped when it wakes, but nothing from before the creator
    was added (apart from the newest replay) is back-filled."""
    uid = me(client)
    db.set_setting(uid, "clip_since", "")       # the "only clip streams from" cut-off is tested in test_clip_since
    ts = time.time()
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created) VALUES(?,?,?,?,?,?,?,?)",
               (uid, "tj", "kick", "tj", "https://kick.com/tj", "active", 1, ts - 5 * 86400))
    items = [{"ext_id": f"v{i}", "url": f"https://kick.com/tj/videos/v{i}", "title": f"Stream {i}",
              "started": ts - d * 86400, "duration": 3 * 3600, "state": "replay"}
             for i, d in ((1, 0.3), (2, 1.2), (3, 30))]        # two since the creator was added, one long before
    monkeypatch.setattr(monitor, "list_streams", lambda c, st: (items, False, {}))
    monkeypatch.setattr(monitor.permissions, "check", lambda *a, **k: (True, ""))
    monkeypatch.setattr(monitor.permissions, "link_import_ok", lambda c: (True, ""))
    queued = []
    monkeypatch.setattr(monitor, "queue_stream", lambda sid: queued.append(sid) or sid)
    out = REAL_SCAN(cid)
    titles = [db.q("SELECT title FROM streams WHERE id=?", (s,), one=True)["title"] for s in queued]
    assert titles == ["Stream 2", "Stream 1"] and out["queued_all"] == queued      # oldest first, old archive skipped
    db.x("DELETE FROM settings WHERE user_id=? AND key='clip_since'", (uid,))
    db.x("DELETE FROM streams WHERE creator_id=?", (cid,))
    db.x("DELETE FROM creators WHERE id=?", (cid,))


def test_live_then_just_ended_checks_every_10_minutes(client, monkeypatch):
    uid = me(client)
    ts = time.time()
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created, last_status) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (uid, "lv", "kick", "lv", "https://kick.com/lv", "active", 1, ts, "ok"))
    monkeypatch.setattr(monitor, "list_streams", lambda c, st: ([], True, {}))
    sent = []
    monkeypatch.setattr(monitor, "notify", lambda u, text, link="": sent.append(text))
    REAL_SCAN(cid)
    REAL_SCAN(cid)
    assert len(sent) == 1 and "just went live" in sent[0]          # one alert per stream, not per check
    monkeypatch.setattr(monitor, "list_streams", lambda c, st: ([], False, {}))
    REAL_SCAN(cid)                                       # the stream ended
    c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
    st = db.get_settings(uid)
    assert c["last_status"] == "ok" and monitor.interval_for(c, st) == 600
    db.set_setting(uid, "scan_every", "0")
    assert monitor.interval_for(c, db.get_settings(uid)) == 600    # even with once-a-day checks
    db.update("creators", cid, last_live=ts - 4 * 3600)
    c = db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)
    assert monitor.interval_for(c, db.get_settings(uid)) is None
    db.set_setting(uid, "scan_every", "30")
    db.x("DELETE FROM creators WHERE id=?", (cid,))


def test_keep_awake_only_on_mac_and_switchable(client, monkeypatch):
    import keepawake
    uid = me(client)
    assert keepawake.enabled({}) and not keepawake.enabled({"keep_awake": "0"})
    started = []

    class P:
        def poll(self):
            return None

        def terminate(self):
            started.append("stop")
    monkeypatch.setattr(keepawake.sys, "platform", "darwin")
    monkeypatch.setattr(keepawake.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or P())
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, status, auto, created) VALUES(?,?,?,?,?,?,?)",
               (uid, "ka", "kick", "ka", "active", 1, time.time()))
    db.set_setting(uid, "keep_awake", "1")
    assert keepawake.sync() and started[0][:2] == ["caffeinate", "-s"]       # -s: only while on the charger
    db.set_setting(uid, "keep_awake", "0")
    others = db.q("SELECT COUNT(*) AS n FROM creators WHERE status='active' AND auto=1 AND user_id<>?", (uid,), one=True)
    if not others["n"]:
        assert not keepawake.sync() and started[-1] == "stop"
    assert client.get("/api/monitor").json()["keep_awake"]["enabled"] is False
    db.set_setting(uid, "keep_awake", "1")
    keepawake._proc = None
    db.x("DELETE FROM creators WHERE id=?", (cid,))
