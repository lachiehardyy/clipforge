"""YouTube is kept to the names in yt_only, and the other clips go to TikTok alone (29 Dec 2026)."""
import time

import autopost
import bufferpost
import channel
import db
import instant
import postplan
import publishing
import storage
import triage
from test_bufferpost import buf  # noqa: F401
from test_tiktok_first import _full, two  # noqa: F401
from test_bufferpost import _tt


def _creator(uid, cid, name):
    k = db.x("INSERT INTO creators(user_id, name, platform, created) VALUES(?,?,?,?)", (uid, name, "twitch", time.time()))
    db.update("projects", db.get_clip(cid)["project_id"], creator_id=k)


def _yt(uid, cfg=None):
    st = db.get_settings(uid)
    return [c["id"] for c in autopost._ready(uid, st, autopost.settings(st=st), time.time())[1]]


def _done(cid, uid, platform, mode):
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, platform, "done", time.time(), time.time(), mode))


def test_names_match_creator_and_campaign(two):  # noqa: F811
    uid, cid = two
    pid = db.get_clip(cid)["project_id"]
    st = {"yt_only": "Quarter Jade, xChocoBars"}
    assert channel.takes(pid, {}) and channel.takes(pid, {"yt_only": " , "})
    _creator(uid, cid, "FoltynGaming")
    assert not channel.takes(pid, st)
    _creator(uid, cid, "QuarterJade")
    assert channel.takes(pid, st)
    _creator(uid, cid, "AstaBush")
    k = db.x("INSERT INTO campaigns(user_id, name, active, created) VALUES(?,?,1,?)", (uid, "Fortnite x xChocoBars / JoshSeki", time.time()))
    db.update("projects", pid, campaign_id=k)
    assert channel.takes(pid, st)


def test_other_streamers_go_to_tiktok_alone_and_then_leave_the_mac(two, buf):  # noqa: F811
    uid, cid = two
    _creator(uid, cid, "FoltynGaming")
    assert _yt(uid) == [cid]
    db.set_setting(uid, "yt_only", "Sydeon")
    assert _yt(uid) == [] and cid in [c["id"] for c in autopost.candidates(uid)]      # still checked and given a hook
    bufferpost.sweep()                                                                # YouTube works
    assert [j["mode"] for j in _tt(cid)] == ["auto_tt"]
    db.update("publishes", _tt(cid)[0]["id"], status="done", created=time.time() - 7200, updated=time.time() - 7200)
    bufferpost.sweep()
    assert len(_tt(cid)) == 1 and autopost.candidates(uid) == []
    c = next(c for c in storage._posted_clips() if c["id"] == cid)
    assert storage.posted_everywhere(c, time.time() + storage.POSTED_HOLD * 2)


def test_the_group_goes_to_youtube_first(two, buf):  # noqa: F811
    uid, cid = two
    _creator(uid, cid, "Sydeon")
    db.set_setting(uid, "yt_only", "Sydeon")
    assert _yt(uid) == [cid]
    bufferpost.sweep()
    assert _tt(cid) == []
    _full(uid)
    bufferpost.sweep()                              # YouTube is full: TikTok has it first, YouTube later
    assert len(_tt(cid)) == 1
    db.update("publishes", _tt(cid)[0]["id"], status="done")
    assert cid not in [c["id"] for c in storage._posted_clips()]


def test_counts_in_the_days_number(two, monkeypatch):  # noqa: F811
    uid, cid = two
    _creator(uid, cid, "FoltynGaming")
    _done(cid, uid, "tiktok", "auto_tt")
    now = time.time()
    assert bufferpost.alone_today(uid, db.get_settings(uid), now) == {}
    db.set_setting(uid, "yt_only", "Sydeon")
    assert list(bufferpost.alone_today(uid, db.get_settings(uid), now)) == [cid]


def test_standout_moment_goes_to_tiktok_outside_posting_times(two, buf, monkeypatch):  # noqa: F811
    import posttimes
    uid, cid = two
    _creator(uid, cid, "JasonTheWeen")
    db.set_setting(uid, "yt_only", "Sydeon")
    monkeypatch.setattr(posttimes, "may_start", lambda *a: False)
    bufferpost.sweep()
    assert _tt(cid) == []
    monkeypatch.setattr(instant, "hot", lambda c, *a, **k: c["id"] == cid)
    bufferpost.sweep()
    assert len(_tt(cid)) == 1 and db.get_clip(cid)["instant"]


def test_approving_doesnt_schedule_others_on_youtube(two):  # noqa: F811
    uid, cid = two
    _creator(uid, cid, "FoltynGaming")
    db.set_setting(uid, "sched_approved", "1")
    db.set_setting(uid, "yt_only", "Sydeon")
    assert postplan.on_decision(uid, cid, "approved") is None
    db.update("clips", cid, decision="approved", decided=time.time())
    assert postplan.add_approved(uid) is None
    assert postplan.add(uid, [cid])["times"]          # picked by hand: it goes where you send it


def test_signing_in_again_ends_the_wait(client, monkeypatch):
    import app
    import publish
    from helpers import me
    uid = me(client)
    db.set_setting(uid, "posting_stopped", str(time.time()))
    app._oauth_states["s1"] = (uid, "youtube", time.time())
    monkeypatch.setattr(publish, "finish_oauth", lambda *a: None)
    client.get("/oauth/youtube/callback?code=x&state=s1", follow_redirects=False)
    assert not autopost.youtube_stopped(db.get_settings(uid), time.time())
