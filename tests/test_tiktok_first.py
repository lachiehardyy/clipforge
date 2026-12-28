"""TikTok keeps posting while YouTube takes no clips (28 Dec 2026)."""
import time

import autopost
import bufferpost
import db
import guidelines
import posttimes
import pytest
import storage
from test_bufferpost import _connect, _on_youtube, _tt, buf  # noqa: F401
from test_triage import GOOD, _checked, _setup


@pytest.fixture
def two(client, buf, monkeypatch):  # noqa: F811
    """A clip that has passed, a connected TikTok, and a YouTube that is full."""
    uid, cid = _setup(client)
    client.put("/api/settings", json={"post_times": "0", "daily_posts": "30"})
    _connect(client, uid)
    # a real video file for the upload
    p = _on_youtube(uid)
    db.x("DELETE FROM publishes WHERE clip_id=?", (p,))
    db.update("clips", cid, file=db.get_clip(p)["file"])
    db.update("clips", p, let_go=time.time())
    _checked(cid, GOOD, ())
    monkeypatch.setattr(guidelines, "may_post", lambda *a, **k: True)
    return uid, cid


def _full(uid, on=True):
    db.set_setting(uid, "yt_full", str(time.time()) if on else "")


def test_only_while_youtube_takes_nothing_and_never_twice(two, buf):  # noqa: F811
    uid, cid = two
    _full(uid, False)
    bufferpost.sweep()
    assert _tt(cid) == []                                       # YouTube works: it goes there first
    _full(uid)
    bufferpost.sweep()
    assert [j["mode"] for j in _tt(cid)] == ["auto_tt"] and len(buf.posts) == 1
    db.update("publishes", _tt(cid)[0]["id"], status="done", created=time.time() - 7200, updated=time.time() - 7200)
    bufferpost.sweep()
    assert len(_tt(cid)) == 1
    # YouTube gets it later, and TikTok not again
    _full(uid, False)
    assert cid in [c["id"] for c in autopost.candidates(uid)]
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, opts, url) VALUES(?,?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time(), "auto_top", '{"yt_privacy": "public"}', "https://youtube.com/shorts/z"))
    bufferpost.sweep()
    assert len(_tt(cid)) == 1


def test_signed_out_of_youtube_counts_too(two, buf):  # noqa: F811
    uid, cid = two
    db.set_setting(uid, "posting_stopped", str(time.time()))
    bufferpost.sweep()
    assert len(_tt(cid)) == 1


def test_waits_for_checks_times_the_gap_the_number_and_the_switch(two, buf, client, monkeypatch):  # noqa: F811
    uid, cid = two
    _full(uid)
    now, st = time.time(), lambda: db.get_settings(uid)
    ids = lambda: [c["id"] for c in bufferpost.without_youtube(uid, st(), now)]
    assert ids() == [cid]
    monkeypatch.setattr(posttimes, "may_start", lambda *a: False)
    assert ids() == []
    monkeypatch.undo()
    monkeypatch.setattr(guidelines, "may_post", lambda *a, **k: False)
    assert ids() == []
    monkeypatch.setattr(guidelines, "may_post", lambda *a, **k: True)
    s = db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created) VALUES(?,?,?,?,?,?,?)",
             (uid, cid, "youtube", now + 9999, "public", "waiting", now))
    assert ids() == []
    db.x("DELETE FROM scheduled_posts WHERE id=?", (s,))
    other = _on_youtube(uid)                                    # one posted today
    client.put("/api/settings", json={"daily_posts": "1"})
    assert ids() == []
    client.put("/api/settings", json={"daily_posts": "30"})
    assert ids() == [cid] and other != cid


def test_its_video_stays_for_youtube(two, monkeypatch):
    uid, cid = two
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "tiktok", "done", time.time(), time.time(), "auto_tt"))
    assert cid not in [c["id"] for c in storage._posted_clips()]
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time(), time.time(), "auto_top"))
    assert cid in [c["id"] for c in storage._posted_clips()]
