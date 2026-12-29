"""Campaign clips are posted before anything else, on YouTube and TikTok (Lachie, 28 Dec 2026)."""
import json
import time

import pytest

import autopost
import bufferpost
import db
import guidelines
import instant
import posttimes
import publishing
import queuerules
import storage
import triage
from helpers import project
from test_autopost import _setup
from test_one_video_bar import _campaign, _checked, _clip, _creator, _env, _video_project  # noqa: F401


@pytest.fixture
def three(client, monkeypatch):
    """A generic clip, one from a campaign that follows a creator and one from a one-video campaign, all checked."""
    db.x("DELETE FROM publishes")
    uid, plain = _setup(client, score=99)
    client.put("/api/settings", json={"post_times": "0", "daily_posts": "30", "instant": "1"})
    k = _campaign(uid, video=None)
    many = _clip(project(uid, campaign_id=k, creator_id=_creator(uid, k)), 90)
    one = _clip(_video_project(uid)[0], 78)
    for c in (plain, many, one):
        _checked(c, 90)
        db.update("clips", c, autocheck=json.dumps({**json.loads(db.get_clip(c)["autocheck"]), "ok": True}))
    monkeypatch.setattr(guidelines, "may_post", lambda *a, **k: True)
    yield uid, plain, many, one
    db.x("UPDATE clips SET decision='rejected', cleared=1")
    db.x("DELETE FROM publishes")


def _turn(uid, platform="youtube"):
    st = db.get_settings(uid)
    return [c["id"] for c in autopost._ready(uid, st, autopost.settings(st=st), time.time(), platform)[1]]


def _posted(uid, n, platform="youtube", ago=3600):
    for i in range(n):
        db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
             (900000 + i, uid, platform, "done", time.time() - ago, "manual"))


def test_other_clips_wait_until_no_campaign_clip_is_left(three):
    uid, plain, many, one = three
    assert _turn(uid) == [one, many]
    db.update("clips", one, auto_posted=time.time())
    assert _turn(uid) == [many]
    db.update("clips", many, auto_posted=time.time())
    assert _turn(uid) == [plain]


def test_a_campaign_clip_that_is_nearly_ready_is_waited_for_a_stuck_one_is_not(three):
    uid, plain, many, one = three
    db.update("clips", one, auto_posted=time.time())
    db.update("clips", many, autocheck=None)                       # not checked yet
    assert _turn(uid) == []
    _checked(many, 30)                                             # its hook failed: a new one is written next
    assert triage.verdict(db.get_clip(many), autopost.settings(uid))[0] == "fix" and _turn(uid) == []
    db.update("clips", many, hook_next=time.time() + 9999)         # nothing worked for now, it's tried again in hours
    assert _turn(uid) == [plain]
    db.update("clips", many, status="rendering")
    assert _turn(uid) == []
    db.update("clips", many, created=time.time() - 2 * 86400)      # stuck there
    assert _turn(uid) == [plain]
    triage._fixing.add(many)
    assert _turn(uid) == []
    db.update("clips", many, score=77)
    assert _turn(uid) == [plain]


def test_past_ten_posts_a_day_other_clips_may_fill_in(three):
    uid, plain, many, one = three
    _posted(uid, 9)
    _posted(uid, 5, ago=90000)
    _posted(uid, 12, "tiktok")
    assert plain not in _turn(uid) and _turn(uid, "tiktok") == [one, many, plain]       # each app has its own count
    db.x("UPDATE publishes SET clip_id=clip_id+500 WHERE platform='youtube' AND created<?", (time.time() - 80000,))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created) VALUES(1,?,'youtube','done',?)", (uid, time.time()))
    assert _turn(uid) == [one, many, plain]                        # campaign clips still go first


def test_a_standout_live_moment_without_a_campaign_waits_too(three, monkeypatch):
    uid, plain, many, one = three
    monkeypatch.setattr(instant, "hot", lambda c, *a, **k: c["id"] in (plain, many))
    assert _turn(uid) == [many, one]
    _posted(uid, 10)
    assert _turn(uid) == [many, one, plain]
    db.x("DELETE FROM publishes")
    db.x("UPDATE clips SET auto_posted=1 WHERE id IN (?,?)", (many, one))
    assert _turn(uid) == [plain]


def test_ended_campaigns_hold_nothing_up(three):
    uid, plain, many, one = three
    db.x("UPDATE campaigns SET active=0 WHERE user_id=?", (uid,))
    assert plain in _turn(uid)
    assert queuerules.limits(db.get_settings(uid), db.get_clip(many)["project_id"])[0] == 85


def test_a_clip_whose_campaign_is_gone_needs_85_or_goes(three):
    uid, plain, many, one = three
    triage.clear_low(uid)
    assert not db.get_clip(one)["let_go"]                          # 78, and its campaign runs
    db.x("DELETE FROM campaigns WHERE user_id=?", (uid,))
    triage.clear_low(uid)
    assert db.get_clip(one)["let_go"] and "without a campaign need 85" in db.get_clip(one)["let_go_why"]
    assert not db.get_clip(many)["let_go"]                         # 90


def test_tiktok_keeps_the_same_order_and_never_waits_for_what_it_has(three, monkeypatch):
    uid, plain, many, one = three
    db.set_setting(uid, "yt_full", str(time.time()))
    monkeypatch.setattr(posttimes, "may_start", lambda *a: True)
    monkeypatch.setattr(posttimes, "room", lambda *a: True)
    sent = []
    for _ in range(3):
        c = bufferpost.without_youtube(uid, db.get_settings(uid), time.time())[0]["id"]
        sent.append(c)
        db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
             (c, uid, "tiktok", "done", time.time(), "auto_tt"))
    db.set_setting(uid, "yt_full", "")
    assert sent == [one, many, plain]
    assert _turn(uid) == [one, many]                               # YouTube has none of them yet


def test_the_one_video_doesnt_get_old(three):
    uid, plain, many, one = three
    cfg, st, ago = autopost.settings(uid), db.get_settings(uid), time.time() - 10 * 86400
    db.set_setting(uid, "top_auto_since", "1")
    cfg = autopost.settings(uid)
    db.x("UPDATE clips SET created=? WHERE id IN (?,?,?)", (ago, plain, many, one))
    assert [c["id"] for c in autopost.candidates(uid, cfg)] == [one]
    db.x("UPDATE clips SET autocheck=NULL WHERE id IN (?,?,?)", (plain, many, one))
    assert [triage.verdict(db.get_clip(c), cfg)[0] for c in (plain, many, one)] == ["remove", "remove", "wait"]
    for c in (many, one):                                          # on TikTok already, YouTube still to come
        db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
             (c, uid, "tiktok", "done", ago, "auto_tt"))
    clear = [c["id"] for c in storage._posted_clips()]
    assert many in clear and one not in clear


def test_campaign_automation_doesnt_jump_the_line_on_youtube(three, client, monkeypatch):
    uid, plain, many, one = three
    db.x("UPDATE campaigns SET auto_publish_ok=1, joined=1 WHERE user_id=?", (uid,))
    db.update("clips", many, judge=json.dumps({"recommendation": "publish", "total": 90}))
    monkeypatch.setattr(publishing, "auto_gates", lambda *a: [])
    monkeypatch.setattr("permissions.check", lambda *a, **k: (True, ""))
    ids = lambda: [c["id"] for c, plat in publishing.auto_candidates(uid) if plat == "youtube"]
    assert many not in ids()
    client.put("/api/settings", json={"top_auto": "0"})
    assert many in ids()
