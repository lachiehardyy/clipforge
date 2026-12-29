"""Posting times: automatic posts only start in the chosen hours of the week, on YouTube and TikTok."""
import json
import time

import pytest

import autopost
import bufferpost
import db
import postplan
import posttimes
import publishing
import schema
import storage
from helpers import clip, me, project

ON = {"post_times_on": "1", "post_times": json.dumps(posttimes.RECOMMENDED)}
THE_LIST = """Mon 3 6 9 13 17 21
Tue 3 6 9 14 17 22
Wed 6 10 14 17 22
Thu 6 11 14 17 22
Fri 6 10 13 16 19 22
Sat 7 10 13 17 20 23
Sun 6 9 12 15 18 21"""


def at(day, hour, minute=0):
    """December 2026: the 21st is a Monday."""
    return time.mktime((2026, 12, day, hour, minute, 0, 0, 0, -1))


@pytest.fixture()
def launched(monkeypatch):
    out = []
    monkeypatch.setattr(publishing, "_launch", lambda jid, uid, plat, c, opts: out.append((plat, c["id"], jid)))
    return out


def _on(client, **kw):
    uid = me(client)
    db.x("DELETE FROM connections")              # sweeps look at every account in the shared test database
    db.x("UPDATE settings SET value='0' WHERE key='top_auto'")
    db.save_connection(uid, "youtube", "VYR", "tok", "ref", time.time() + 9e6, {})
    posttimes.save(uid, posttimes.RECOMMENDED, True)
    for k, v in kw.items():
        db.set_setting(uid, k, v)
    return uid


def test_the_list_is_exactly_what_was_asked_for():
    want = {l.split()[0].lower(): [int(h) for h in l.split()[1:]] for l in THE_LIST.splitlines()}
    assert posttimes.RECOMMENDED == want and sum(map(len, want.values())) == 40


def test_when_a_post_may_start():
    ok = lambda *a: posttimes.may_start(ON, at(*a))
    assert ok(21, 3) and ok(21, 3, 49) and not ok(21, 3, 50) and not ok(21, 4) and not ok(21, 2, 59)
    assert ok(22, 14) and not ok(21, 14)                       # Tuesday has 2 PM, Monday doesn't
    assert ok(26, 23, 30) and not ok(27, 0, 5)                 # Saturday 11 PM to midnight
    assert posttimes.may_start(ON, at(21, 3, 55), posttimes.LAST_TIKTOK)
    assert posttimes.may_start({}, at(21, 4))                  # off: any time
    both = {**ON, "post_times": json.dumps({"mon": [3, 4]})}
    assert posttimes.may_start(both, at(21, 3, 58))            # the next hour is chosen too
    assert posttimes.next_start(ON, at(27, 21, 5)) == at(28, 3)      # Sunday night -> Monday 3 AM


def test_day_slots_are_shared_and_never_over_four_an_hour():
    s = posttimes.slots(ON, at(21, 12), 8)
    assert len(s) == 8 and all(posttimes.may_start(ON, t) for t in s) and s == sorted(s)
    assert {time.localtime(t).tm_hour for t in s} == {3, 6, 9, 13, 17, 21}
    full = posttimes.slots(ON, at(23, 12), 24)                 # Wednesday has 5 hours
    assert len(full) == 20 and min(b - a for a, b in zip(full, full[1:])) == 900


def test_fifteen_a_day_fit_and_are_shared_over_every_day():
    for day in range(21, 28):
        posted = []
        for m in range(24 * 60):
            now = at(day, 0) + m * 60
            if len(posted) < 15 and posttimes.may_start(ON, now) and posttimes.room(ON, now, 15, posted) \
                    and (not posted or now - posted[-1] >= autopost.MIN_GAP):
                posted.append(now)
        hours = [time.localtime(t).tm_hour for t in posted]
        assert len(posted) == 15 and sorted(set(hours)) == posttimes.RECOMMENDED[posttimes.DAYS[(day - 21) % 7]]
        assert max(hours.count(h) for h in hours) <= 3


def test_top_clips_wait_for_a_posting_time(client, launched, monkeypatch):
    uid = _on(client, top_auto="1")
    c = db.get_clip(clip(project(uid)))
    monkeypatch.setattr(autopost, "candidates", lambda u, cfg=None, now=None, platform=None: [c] if u == uid else [])
    monkeypatch.setattr(autopost, "passed", lambda c, cfg: True)
    autopost.sweep(at(21, 4, 30))
    assert launched == []
    autopost.sweep(at(21, 6, 1))
    assert launched and launched[0][:2] == ("youtube", c["id"])


def test_scheduled_clips_move_into_posting_times_but_your_own_time_stays(client, launched):
    uid = _on(client, sched_approved="0")
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE status='waiting'")
    a, b = clip(project(uid), decision="approved"), clip(project(uid), decision="approved")
    for cid, manual in ((a, 0), (b, 1)):
        db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, manual) VALUES(?,?,?,?,?,?,?,?)",
             (uid, cid, "youtube", at(21, 11), "public", "waiting", at(21, 1), manual))
    postplan.sweep(at(21, 10, 30))
    got = {r["clip_id"]: r["at"] for r in db.q("SELECT * FROM scheduled_posts WHERE user_id=?", (uid,))}
    assert got[a] == at(21, 13) and got[b] == at(21, 11)
    postplan.sweep(at(21, 11, 1))
    assert [x[1] for x in launched] == [b]                     # 11 AM isn't a posting time, but you chose it
    db.x("UPDATE publishes SET created=? WHERE user_id=?", (at(21, 11, 1), uid))      # stamped with the real clock
    postplan.sweep(at(21, 13, 1))
    assert [x[1] for x in launched] == [b, a]


def test_scheduled_clips_go_before_top_clips(client, launched, monkeypatch):
    uid = _on(client, top_auto="1", sched_approved="0")
    top, mine = db.get_clip(clip(project(uid))), clip(project(uid), decision="approved")
    monkeypatch.setattr(autopost, "candidates", lambda u, cfg=None, now=None, platform=None: [top] if u == uid else [])
    monkeypatch.setattr(autopost, "passed", lambda c, cfg: True)
    sid = db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created) VALUES(?,?,?,?,?,?,?)",
               (uid, mine, "youtube", at(21, 6), "public", "waiting", at(21, 1)))
    autopost.sweep(at(21, 6, 1))
    assert launched == []
    db.update("scheduled_posts", sid, replaces_url="https://youtube.com/shorts/abc")
    monkeypatch.setattr(postplan, "_redo_blocker", lambda *a: postplan.WAIT_DELETE)
    autopost.sweep(at(21, 6, 2))
    assert [x[1] for x in launched] == [top["id"]]             # one that is stuck doesn't hold the others up


def test_failed_automatic_posts_try_again_in_a_posting_time(client, launched):
    uid = _on(client)
    cid = clip(project(uid))
    def job(mode):
        return db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, next_try, mode, opts) VALUES(?,?,?,?,?,?,?,?)",
                    (cid, uid, "youtube", "retrying", at(21, 3, 45), at(21, 4, 5), mode, "{}"))
    auto, hand, mine = job("auto_top"), job("manual"), job("scheduled")
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, status, created, manual, job_id) VALUES(?,?,?,?,?,?,1,?)",
         (uid, cid, "youtube", at(21, 3), "posting", at(21, 1), mine))
    publishing.retry_sweep(at(21, 4, 10))
    assert {x[2] for x in launched} == {hand, mine}
    publishing.retry_sweep(at(21, 6, 0))
    assert {x[2] for x in launched} == {hand, mine, auto}


def test_tiktok_waits_and_the_video_is_kept_for_it(client, launched, monkeypatch):
    uid = _on(client, top_auto="1")
    db.save_connection(uid, "tiktok", "VYR", "key", None, None, {"via": "buffer", "org": "o", "channel": "c", "since": at(20, 0)})
    cid = clip(project(uid))
    db.update("clips", cid, auto_posted=at(21, 3, 49))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated, mode, opts) VALUES(?,?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", at(21, 3, 49), at(21, 3, 58), "auto_top", json.dumps({"yt_privacy": "public"})))
    bufferpost.sweep(at(21, 3, 58))
    assert launched == []
    gone = lambda *a: any(c["id"] == cid and storage.posted_everywhere(c, at(*a)) for c in storage._posted_clips())
    assert not gone(21, 5, 59)                                 # TikTok still needs it
    bufferpost.sweep(at(21, 6, 0))
    assert launched and launched[0][:2] == ("tiktok", cid)
    db.x("UPDATE publishes SET status='done' WHERE clip_id=?", (cid,))
    assert gone(21, 6, 5)


def test_api_and_migration(client):
    assert client.get("/api/post-times").json()["on"] is False
    schema._m27_post_times()
    r = client.get("/api/post-times").json()
    assert r["on"] and r["hours"] == posttimes.RECOMMENDED and r["next"] > time.time()
    assert client.put("/api/post-times", json={"hours": {"mon": []}}).status_code == 400
    assert client.put("/api/post-times", json={"hours": {"mon": [24]}}).status_code == 400
    r = client.put("/api/post-times", json={"hours": {"mon": [5, 4]}, "on": True}).json()
    assert r["hours"]["mon"] == [4, 5] and r["hours"]["tue"] == []
    assert client.get("/api/schedule").json()["post_times"] and client.get("/api/publishing").json()["schedule"]["post_times"]
    db.x("UPDATE settings SET value='0' WHERE key='post_times_on'")      # the other tests' accounts share this database
