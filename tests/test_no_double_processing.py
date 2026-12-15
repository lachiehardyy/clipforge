"""Each stream is analysed once: monitoring, the Process route, pasted links and retries can't start it twice."""
import threading

import db
import monitor
import pipeline


def _setup(client, monkeypatch, name, ext="1234567"):
    calls = []
    real = pipeline.submit

    def fake_submit(fn, *args, prio=1):
        if fn is pipeline.run_project:
            with pipeline._active_lock:
                if args[0] in pipeline._active:
                    return False
                pipeline._active.add(args[0])
            calls.append(args[0])
            return True
        return real(fn, *args, prio=prio)
    monkeypatch.setattr(pipeline, "submit", fake_submit)
    c = client.post("/api/creators", json={"name": name, "platform": "twitch"}).json()
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, duration, found) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)",
               (uid, c["id"], "twitch", ext, f"https://www.twitch.tv/videos/{ext}", "t", "replay", "found", 7200, 1))
    return uid, c, sid, calls


def _projects(uid):
    return db.q("SELECT id FROM projects WHERE user_id=?", (uid,))


def test_process_twice_makes_one_project(client, monkeypatch):
    uid, c, sid, calls = _setup(client, monkeypatch, "twice")
    a = client.post(f"/api/streams/{sid}/process", json={}).json()["project_id"]
    b = client.post(f"/api/streams/{sid}/process", json={}).json()["project_id"]
    assert a == b and len(_projects(uid)) == 1 and calls == [a]
    assert monitor.queue_stream(sid) is None and len(calls) == 1


def test_many_threads_at_once_make_one_project(client, monkeypatch):
    uid, c, sid, calls = _setup(client, monkeypatch, "racer", "2234567")
    ts = [threading.Thread(target=monitor.queue_stream, args=(sid,)) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(_projects(uid)) == 1 and len(calls) == 1


def test_pasted_link_and_monitor_share_one_project(client, monkeypatch):
    uid, c, sid, calls = _setup(client, monkeypatch, "paster", "3234567")
    r = client.post("/api/projects/url", json={"url": "https://www.twitch.tv/videos/3234567"}).json()
    assert monitor.queue_stream(sid) is None                    # monitor sees the pasted one and links it
    assert db.q("SELECT project_id FROM streams WHERE id=?", (sid,), one=True)["project_id"] == r["id"]
    again = client.post("/api/projects/url", json={"url": "https://twitch.tv/videos/3234567?t=10"}).json()
    assert again == {"id": r["id"], "existing": True} and len(_projects(uid)) == 1


def test_found_streams_start_by_themselves_once(client, monkeypatch):
    uid, c, sid, calls = _setup(client, monkeypatch, "auto", "4234567")
    short = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, duration, found) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, c["id"], "twitch", "4234568", "https://www.twitch.tv/videos/4234568",
                                                 "short", "replay", "found", 60, 2))
    skipped = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, duration, found) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, c["id"], "twitch", "4234569", "https://www.twitch.tv/videos/4234569",
                                                   "deleted by you", "replay", "skipped", 7200, 3))
    first = monitor.queue_found(uid)
    assert len(first) == 1 and monitor.queue_found(uid) == []
    st = {r["id"]: r["status"] for r in db.q("SELECT id, status FROM streams WHERE user_id=?", (uid,))}
    assert st[sid] == "processing" and st[short] == "found" and st[skipped] == "skipped"


def test_a_queued_project_is_not_queued_again():
    pid = 987654
    try:
        with pipeline._active_lock:
            pipeline._active.add(pid)
        assert pipeline.submit(pipeline.run_project, pid) is False
    finally:
        pipeline._active.discard(pid)
