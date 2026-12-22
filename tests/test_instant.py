"""A standout moment from a live stream skips the posting times; everything else about posting stays the same."""
import json
import queue
import threading
import time

import pytest

import autopost
import bufferpost
import claudeplan
import db
import gambling
import instant
import livewatch
import localai
import pipeline
import postplan
import posttimes
import publishing
import triage
from test_autopost import CAP, GOOD, _setup, _video
from helpers import clip, project

BIG = {"ratio": 2.08, "n": 104, "hype": 0.59}        # clip 212 on Lachie's Mac: 89 + 5.3


@pytest.fixture(autouse=True)
def _env(client, monkeypatch):
    for r in db.q("SELECT id FROM clips"):
        db.update("clips", r["id"], decision="rejected", cleared=1)
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("built-in", "text"))
    monkeypatch.setattr(publishing, "_launch", lambda *a: None)
    monkeypatch.setattr(posttimes, "may_start", lambda st, now, last=0: False)      # never a posting time
    triage._fixing.clear()
    autopost._running.clear()


def _live(uid, cid, chat=BIG, ago=300):
    """The clip was caught live and its last second was `ago` seconds ago."""
    c = db.get_clip(cid)
    sid = db.x("INSERT INTO live_sessions(user_id, kind, source, threshold, state, message, created, updated) VALUES(?,?,?,?,?,?,?,?)",
               (uid, "creator", "x", 58, "live", "", time.time(), time.time()))
    db.update("projects", c["project_id"], live_session=sid,
              options=json.dumps({"live": True, "live_wall0": time.time() - ago - c["t1"] - 1000, "live_t0": 1000, "live_chat": chat}))


def _passed(cid):
    c = db.get_clip(cid)
    db.update("clips", cid, autocheck=json.dumps({"ok": True, "confidence": 88, "problems": [], "scores": [GOOD], "checked": time.time(),
                                                  "for": autopost._cap_key(c), "v": autopost.CHECK_V}),
              gambling=json.dumps({"v": gambling.V, "file": c["file"], "at": time.time(), "yes": False}))


def _posts(cid):
    return db.q("SELECT * FROM publishes WHERE clip_id=?", (cid,))


def _ready(client, score=89, **kw):
    uid, cid = _setup(client, score=score)
    _live(uid, cid, **kw)
    _passed(cid)
    return uid, cid


def test_goes_up_outside_posting_times_and_right_after_another_post(client, monkeypatch):
    uid, cid = _ready(client)
    monkeypatch.setattr(autopost, "_last_post", lambda u: time.time() - 60)
    monkeypatch.setattr(postplan, "due", lambda *a: True)
    autopost.sweep()
    assert len(_posts(cid)) == 1 and _posts(cid)[0]["mode"] == "auto_top"
    c = db.get_clip(cid)
    assert c["instant"] and c["auto_posted"] and instant.after(c) == "5 min"
    assert autopost.recent(uid)[0]["after"] == "5 min"


@pytest.mark.parametrize("what", ["score", "quiet chat", "old", "off", "replay unknown", "daily", "most a day"])
def test_everything_else_waits(client, what):
    uid, cid = _ready(client, score=86 if what == "score" else 89, chat=None if what == "quiet chat" else BIG,
                      ago=3 * 3600 if what == "old" else 300)
    if what == "off":
        client.put("/api/settings", json={"instant": "0"})
    if what == "replay unknown":
        db.update("projects", db.get_clip(cid)["project_id"], live_session=None)
        db.update("clips", cid, score=95)
    if what in ("daily", "most a day"):
        for _ in range(instant.MAX_DAY):
            x = clip(project(uid), decision="rejected")
            if what == "daily":
                db.update("clips", x, instant=time.time())
            else:
                db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
                     (x, uid, "youtube", "done", time.time(), "auto_top"))
        if what == "most a day":
            client.put("/api/settings", json={"top_daily_max": "5"})
    autopost.sweep()
    assert not _posts(cid) and not db.get_clip(cid)["instant"]


def test_the_checks_still_apply(client, monkeypatch):
    uid, cid = _ready(client)
    c = db.get_clip(cid)
    db.update("clips", cid, gambling=json.dumps({"v": gambling.V, "file": c["file"], "at": time.time(), "yes": True, "what": "slots"}))
    autopost.sweep()
    assert not _posts(cid)
    _passed(cid)
    monkeypatch.setattr(autopost, "_check_bg", lambda *a: autopost._running.clear())
    db.update("clips", cid, autocheck=None)                 # its hook hasn't been checked yet
    autopost.sweep()
    assert not _posts(cid)
    _passed(cid)
    db.update("clips", cid, t1=25.0)                        # under 20 seconds
    autopost.sweep()
    assert not _posts(cid)


def test_a_fresh_replay_counts_on_its_score_alone(client):
    uid, cid = _setup(client, score=93)
    _passed(cid)
    pid = db.get_clip(cid)["project_id"]
    db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, status, project_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
         (uid, 1, "kick", f"r{cid}", "u", "t", time.time() - 3600, 3000, "done", pid))
    autopost.sweep()
    assert len(_posts(cid)) == 1


def test_first_in_line_for_the_check_and_for_a_new_hook(client, monkeypatch):
    uid, cid = _setup(client, score=89)
    other = clip(project(uid), text="x", cap=CAP, file=_video(), qc={"ok": True, "checks": []})
    db.update("clips", other, score=99)
    _live(uid, cid)
    asked, fixed = [], []
    monkeypatch.setattr(autopost, "_check_bg", lambda i, st: (asked.append(i), autopost._running.clear()))
    monkeypatch.setattr(triage, "_fix_bg", lambda i, st: (fixed.append(i), autopost._running.clear()))
    autopost.sweep()
    time.sleep(0.2)
    assert asked == [cid]
    c = db.get_clip(cid)                                     # it failed: its new hook doesn't wait for the other's first check
    db.update("clips", cid, autocheck=json.dumps({"ok": False, "confidence": 20, "problems": ["the AI is only 20% sure"], "checked": time.time(),
              "scores": [{**GOOD, "engaging": 20}], "for": autopost._cap_key(c), "v": autopost.CHECK_V}), cards="[]")
    triage.sweep()
    time.sleep(0.2)
    assert fixed == [cid]


def test_next_step_follows_at_once_only_for_standouts(client, monkeypatch):
    uid, cid = _ready(client)
    ran = threading.Event()
    monkeypatch.setattr(instant, "_step", ran.set)
    db.update("clips", cid, score=82)
    instant.soon(cid)
    assert not ran.wait(0.2)
    db.update("clips", cid, score=89)
    instant.soon(cid)
    assert ran.wait(2)


def test_failed_upload_and_tiktok_dont_wait_for_a_posting_time(client, monkeypatch):
    uid, cid = _ready(client)
    autopost.sweep()
    launched = []
    monkeypatch.setattr(publishing, "_launch", lambda jid, *a: launched.append(jid))
    j = _posts(cid)[0]
    db.update("publishes", j["id"], status="retrying", next_try=time.time() - 1)
    publishing.retry_sweep()
    assert launched == [j["id"]]
    db.update("publishes", j["id"], status="done", opts=json.dumps({"yt_privacy": "public"}))
    monkeypatch.setattr(bufferpost, "connection", lambda u: {"since": 1} if u == uid else None)
    monkeypatch.setattr(bufferpost, "auto_on", lambda st: True)
    monkeypatch.setattr(db, "q", (lambda real: lambda sql, a=(), one=False: [{"user_id": uid}] if "FROM connections WHERE platform='tiktok'" in sql
                                  else real(sql, a, one))(db.q))
    db.update("clips", cid, instant=None)
    bufferpost.sweep()
    assert len(launched) == 1                                # an ordinary clip waits
    db.update("clips", cid, instant=time.time())
    bufferpost.sweep()
    assert len(launched) == 2 and _posts(cid)[-1]["platform"] == "tiktok"


def test_claude_keeps_some_requests_for_them(monkeypatch):
    monkeypatch.setattr(claudeplan, "signed_in", lambda fresh=False: True)
    monkeypatch.setattr(claudeplan, "_load", lambda: {"day": claudeplan._today(), "n": claudeplan.DAILY_MAX - claudeplan.KEEP_FOR_LIVE})
    assert not claudeplan.usable()
    claudeplan.urgent(True)
    try:
        assert claudeplan.usable(claudeplan.KEEP_FOR_HOOKS)
    finally:
        claudeplan.urgent(False)
    assert not claudeplan.usable()


def test_live_moment_doesnt_wait_for_busy_workers(monkeypatch):
    monkeypatch.setattr(pipeline, "_q", queue.PriorityQueue())
    done, hold = [], threading.Event()
    threading.Thread(target=pipeline._worker, daemon=True).start()
    threading.Thread(target=pipeline._worker, args=(True,), daemon=True).start()
    pipeline.submit(lambda: (done.append("long"), hold.wait(10)), prio=5)
    time.sleep(0.2)
    pipeline.submit(lambda: done.append("next"), prio=5)
    pipeline.submit(lambda: done.append("live"), prio=0)
    time.sleep(0.4)
    assert done == ["long", "live"]
    hold.set()
    time.sleep(0.4)
    assert done == ["long", "live", "next"]
    for i in range(30):                                      # no job is left lying when the urgent worker is woken for it
        pipeline.submit(lambda i=i: done.append(i), prio=5)
    time.sleep(0.5)
    assert len(done) == 33


def test_after_15_moments_only_ones_chat_reacts_to(monkeypatch):
    w = livewatch.Watch.__new__(livewatch.Watch)
    w.cuts = [(-1000.0 * i, i) for i in range(1, livewatch.MAX_CUTS + 1)]
    w.cap, w.words, w.threshold, w.wall0 = 8, [], 58, 0.0
    w.accepted = w.waiting = lambda: 0
    heat = {"ratio": 3.1, "n": 9, "hype": 0.0}

    class Chat:
        def peak(self, a, b):
            return b - 10, heat
    w.chat = Chat()
    assert w.find_moment(500.0)
    heat["ratio"] = 3.0
    heat["hype"] = 0.0
    monkeypatch.setattr(livewatch, "EXTRA_BOOST", 7.0)
    assert w.find_moment(500.0) is None
    w.cuts = w.cuts[:5]
    assert w.find_moment(500.0)
