"""Watching creators live: chat signals, the replay afterwards, and the live alert. (The full watch against a stream
runs in devtools/test_livewatch.py; it takes a few minutes.)"""
import json
import time

import chat
import db
import livewatch
import monitor
from helpers import me

REAL_SCAN = monitor.scan_creator


def test_chat_heat_needs_a_baseline_then_spots_a_flood():
    c = chat.ChatCounter("t")
    c.state = "live"
    t0 = time.time()
    c.since = t0 - 400
    for k in range(300):                       # about one message a second for 5 minutes
        c.add("hello", t0 - 300 + k)
    assert c.heat(t0 - 10, t0)["ratio"] < 1.5
    for k in range(60):                        # then chat floods: 6 a second, most of them reactions
        c.add("KEKW CLIP IT" if k % 5 else "what", t0 + k / 6)
    h = c.heat(t0, t0 + 10)
    assert h["ratio"] >= 4 and h["hype"] >= 0.7
    assert livewatch.chat_boost(h) >= 10
    at, best = c.peak(t0 - 60, t0 + 12)
    assert best and t0 - 2 <= at <= t0 + 12
    fresh = chat.ChatCounter("new")
    fresh.state = "live"
    for k in range(20):
        fresh.add("hi", time.time())
    assert fresh.heat(time.time() - 10, time.time()) is None     # just joined: no "usual" to compare with yet


def test_hype_words():
    for t in ("KEKW", "[emote:37226:KEKW]", "clip it", "LMAOOO", "💀💀", "W", "no way", "OMEGALUL"):
        assert chat.HYPE_RE.search(t), t
    for t in ("hello", "what game is this", "nice weather"):
        assert not chat.HYPE_RE.search(t), t


def _creator(uid, name="lw"):
    return db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created, last_status) "
                "VALUES(?,?,?,?,?,?,?,?,?)", (uid, name, "kick", name, f"https://kick.com/{name}", "active", 1, time.time(), "ok"))


def _session_with_clip(uid, cid, created, watched_until, clip_at=60.0):
    sid = db.x("INSERT INTO live_sessions(user_id, kind, source, creator_id, threshold, state, message, created, updated, ended) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, "creator", "x", cid, 58, "ended", "", created, watched_until, watched_until))
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, options, created, creator_id, live_session) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (uid, "live", "/tmp/cut.mp4", "url", "done",
                                             json.dumps({"live": True, "live_t0": clip_at - 30, "live_wall0": created}),
                                             time.time(), cid, sid))
    db.x("INSERT INTO clips(project_id, idx, t0, t1, status, created) VALUES(?,?,?,?,?,?)", (pid, 1, 30, 55, "ready", time.time()))
    return sid


def test_replay_after_a_live_watch(client):
    uid = me(client)
    cid = _creator(uid, "lwreplay")
    t = time.time() - 4000
    _session_with_clip(uid, cid, t + 100, t + 1100)          # watched 1000 s of a 3000 s stream, one clip
    st = db.get_settings(uid)
    plan = livewatch.replay_plan({"creator_id": cid, "started": t, "duration": 3000}, st)
    assert plan and not plan["skip"] and plan["cap_left"] == 2 and plan["clips"] == 1
    (a, b), = plan["skip_ranges"]
    assert a <= 160 and b >= 185             # the clip (100 s in + 30 s cut start + 30-55 s), in replay time
    full = livewatch.replay_plan({"creator_id": cid, "started": t + 80, "duration": 1050}, st)
    assert full["skip"]                                      # watched nearly all of it live
    assert livewatch.replay_plan({"creator_id": cid, "started": t - 90000, "duration": 3000}, st) is None
    assert livewatch.replay_plan({"creator_id": cid, "started": None, "duration": 3000}, st) is None


def test_queue_stream_respects_the_live_watch(client, monkeypatch):
    uid = me(client)
    cid = _creator(uid, "lwqueue")
    t = time.time() - 4000
    _session_with_clip(uid, cid, t, t + 2000)
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, found) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, "kick", "lw1", "https://kick.com/lwqueue/videos/lw1", "s", t, 2100,
                                                 "replay", "found", time.time()))
    assert monitor.queue_stream(sid) is None
    assert db.q("SELECT status FROM streams WHERE id=?", (sid,), one=True)["status"] == "live_done"
    sid2 = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, found) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, "kick", "lw2", "https://kick.com/lwqueue/videos/lw2", "s2", t, 6000,
                                                  "replay", "found", time.time()))
    import pipeline
    monkeypatch.setattr(pipeline, "submit", lambda *a, **k: None)
    pid = monitor.queue_stream(sid2)
    opts = json.loads(db.get_project(pid)["options"])
    assert opts["cap_left"] == 2 and len(opts["skip_ranges"]) == 1


def test_live_alert_says_watching(client, monkeypatch):
    uid = me(client)
    cid = _creator(uid, "lwalert")
    monkeypatch.setattr(monitor, "list_streams", lambda c, st: ([], True, {}))
    monkeypatch.setattr(livewatch, "ensure", lambda c, st=None, force=False: 99)
    sent = []
    monkeypatch.setattr(monitor, "notify", lambda u, text, link="": sent.append(text))
    REAL_SCAN(cid)
    assert sent and "watching" in sent[0]
    db.set_setting(uid, "live_watch", "0")
    monkeypatch.setattr(livewatch, "ensure", lambda c, st=None, force=False: None)
    cid2 = _creator(uid, "lwalert2")
    REAL_SCAN(cid2)
    assert "replay" in sent[-1]
    db.set_setting(uid, "live_watch", "1")


def test_watch_switch_and_start_api(client):
    uid = me(client)
    cid = _creator(uid, "lwapi")
    r = client.post("/api/live", json={"kind": "creator", "creator_id": cid})
    assert r.status_code == 400 and "isn't live" in r.json()["detail"]
    st = db.get_settings(uid)
    assert livewatch.on(st)
    db.set_setting(uid, "live_watch", "0")
    assert not livewatch.on(db.get_settings(uid))
    assert livewatch.ensure(db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)) is None
    db.set_setting(uid, "live_watch", "1")
