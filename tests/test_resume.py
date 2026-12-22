"""An update restarts the app: recordings that were being clipped start again by themselves, and lose nothing."""
import time

import pytest

import db
import pipeline
import schema


@pytest.fixture()
def queued(client, monkeypatch):
    for p in db.q("SELECT id FROM projects WHERE status NOT IN ('done','error')"):
        db.update("projects", p["id"], status="error")          # earlier tests' projects stay out of the way
    calls = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, prio=1: calls.append((fn.__name__, a[0], prio)) or True)
    return calls


def _uid():
    return db.q("SELECT MAX(id) AS i FROM users", one=True)["i"]


def _project(**kw):
    f = {"user_id": _uid(), "title": "t", "source": "https://www.twitch.tv/videos/1", "kind": "url", "status": "analyzing",
         "progress": 0.5, "message": "Reviewing moments", "created": time.time(), **kw}
    return db.x(f"INSERT INTO projects({','.join(f)}) VALUES({','.join('?' * len(f))})", tuple(f.values()))


def _stream(pid, started=None, found_by=None):
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, created, found_by) VALUES(?,?,?,?,?,?)",
               (_uid(), f"c{pid}", "twitch", f"c{pid}", time.time(), found_by))
    return db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status, project_id, started, found) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (_uid(), cid, "twitch", str(pid), "u", "t", "replay", "processing", pid,
                                                 started or time.time(), time.time()))


def test_interrupted_recordings_go_back_in_line_in_their_order(queued, tmp_path):
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(b"x")
    campaign, found, trending = _project(), _project(), _project()
    sid = _stream(found)
    _stream(trending, found_by="rising")
    live = _project(source=str(cut), live_session=1, status="queued", progress=0)
    assert pipeline._resume_interrupted() == [campaign, found, trending, live]
    assert {pid: prio for _f, pid, prio in queued} == {campaign: 1, found: 5, trending: 7, live: 0}
    assert db.get_project(found)["status"] == "queued"
    s = db.q("SELECT status, attempts FROM streams WHERE id=?", (sid,), one=True)
    assert s["status"] == "processing" and not s["attempts"]        # an update is not a failed try


def test_clips_already_picked_are_kept_not_made_twice(queued):
    pid = _project(status="rendering")
    cid = db.x("INSERT INTO clips(project_id, idx, t0, t1, title, status, created) VALUES(?,?,?,?,?,?,?)",
               (pid, 1, 0, 30, "c", "rendering", time.time()))
    assert pipeline._resume_interrupted() == [] and db.get_project(pid)["status"] == "done"
    pipeline._requeue_renders()
    assert ("render_clip_row", cid, 0) in queued and db.get_clip(cid)["status"] == "queued"


def test_what_cannot_or_should_not_restart_is_left_as_before(queued, tmp_path):
    crashing = _project(resumes=pipeline.MAX_RESUMES)
    gone = _project(source=str(tmp_path / "gone.mp4"), live_session=1)
    old = _project()
    _stream(old, started=1_000_000)
    waiting = _project(status="queued", progress=0, resumes=pipeline.MAX_RESUMES)     # never started: can't be the cause
    assert pipeline._resume_interrupted() == [waiting]
    assert all(db.get_project(p)["message"] == "Interrupted" for p in (crashing, gone, old))


def test_the_update_restarts_campaign_videos_stopped_before_it(queued):
    stopped = _project(status="error", message="Interrupted")
    ancient = _project(status="error", message="Interrupted", created=time.time() - 9 * 86400)
    other = _project(status="error", message="Interrupted")
    for pid in (stopped, ancient):
        db.x("INSERT INTO campaigns(user_id, name, active, video_project_id, created) VALUES(?,?,1,?,?)", (_uid(), "c", pid, time.time()))
    schema._m26_resume()
    assert pipeline._resume_interrupted() == [stopped]
    assert db.get_project(ancient)["status"] == db.get_project(other)["status"] == "error"


def test_waiting_clips_are_in_line_before_the_workers_start(monkeypatch):
    """The first worker used to pick up a whole recording before the clips waiting to be made were back in line."""
    order = []
    monkeypatch.setattr(pipeline, "_resume_interrupted", lambda: order.append("recordings"))
    monkeypatch.setattr(pipeline, "_requeue_renders", lambda: order.append("clips"))
    monkeypatch.setattr(pipeline, "_worker", lambda *a: order.append("worker"))
    monkeypatch.setattr(pipeline, "_startup_jobs", lambda: None)
    held = pipeline.REDO_HOLD.is_set()
    try:
        pipeline.init(pipeline.DATA)
        assert order[:2] == ["recordings", "clips"]
    finally:
        if not held:
            pipeline.REDO_HOLD.clear()
