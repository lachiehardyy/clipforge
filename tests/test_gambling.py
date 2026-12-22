"""Gambling is never posted: words, the stream around the clip, the picture, and every way ClipForge uploads."""
import json
import time

import pytest

import autopost
import bufferpost
import db
import gambling
import localai
import pipeline
import postplan
import publishing
import schema
import triage
from helpers import clip, me, project
from test_autopost import CAP, TEXT, _setup, _video


def _says(pid, *lines, every=2.0):
    """A transcript where each (second, text) line is spoken."""
    d = pipeline.project_dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    words = [{"w": w, "s": t + i * 0.3, "e": t + i * 0.3 + 0.2} for t, text in lines for i, w in enumerate(text.split())]
    (d / "transcript.json").write_text(json.dumps(sorted(words, key=lambda w: w["s"])))


def _looked(cid, yes, what="a slot machine"):
    c = db.get_clip(cid)
    db.update("clips", cid, gambling=json.dumps({"v": gambling.V, "file": c["file"], "at": time.time(), "yes": yes, "what": what}))


@pytest.mark.parametrize("said", [
    "Wow. 15, bro. Alright. I'm gonna let y'all do blackjack and lock in on your own hands",       # Adin, 22 Dec
    "What you want to do? Hit or stay? Hit or stay. You got to get seven",
    "put it on roulette bro", "we're on Rainbet today", "go to stake.com", "he bet $500 on it", "I hit a max win",
    "that parlay is cooked"])
def test_gambling_words(client, said):
    assert gambling.why(db.get_clip(clip(project(me(client)), text=said)))


@pytest.mark.parametrize("said", [
    TEXT, "All right, bet. Let's go", "I bet you can't do it", "there's a lot at stake", "which slot is the shotgun in",
    "keep a poker face", "that's a double down on what he said", "I'm all in on this relationship", "better than that"])
def test_everyday_words_are_fine(client, said):
    assert gambling.why(db.get_clip(clip(project(me(client)), text=said))) is None


def test_hook_and_post_title_count(client):
    c = db.get_clip(clip(project(me(client)), text=TEXT, cap={**CAP, "post_title": "Adin Left Speechless By This Blackjack Luck"}))
    assert "Blackjack" in gambling.why(c)


def test_stream_title_blocks_every_clip(client):
    pid = project(me(client))
    cid = clip(pid, text=TEXT)
    for title, bad in (("Akademiks VS Tylil talk while gambling", True), ("SLOTS then just chatting", True), ("GAME DAY", False)):
        db.update("projects", pid, title=title)
        assert bool(gambling.why(db.get_clip(cid))) is bad, title


def test_gambling_around_the_clip_or_all_through_the_stream(client):
    pid = project(me(client))
    cid = clip(pid, text=TEXT, t0=1000.0, t1=1030.0)
    _says(pid, (0, "hello chat"), (850, "hit or stay"), (900, "blackjack"), (1200, "hit or stay"), (7200, "bye"))
    assert "around this moment" in gambling.why(db.get_clip(cid))
    # a podcast that talked about it an hour later is fine
    _says(pid, (0, "hello chat"), (5000, "gambling"), (5010, "a casino"), (5050, "blackjack"), (9000, "bye"))
    gambling._words.clear()
    assert gambling.why(db.get_clip(cid)) is None
    _says(pid, (0, "hello chat"), *[(2000 + 60 * k, "hit or stay") for k in range(30)], (5400, "bye"))
    gambling._words.clear()
    assert "all through" in gambling.why(db.get_clip(cid))


def test_moments_caught_live_share_what_the_stream_was_about(client):
    uid = me(client)
    sid = db.x("INSERT INTO live_sessions(id, user_id, kind, source, state, created, updated) VALUES(?,?,?,?,?,?,?)",
               (987654, uid, "creator", "x", "live", time.time(), time.time()))
    a, b = project(uid), project(uid)
    for p in (a, b):
        db.update("projects", p, live_session=sid)
    _says(a, *[(5 * k, "hit or stay") for k in range(9)])
    _says(b, (0, TEXT))
    assert gambling.why(db.get_clip(clip(b, text=TEXT)))


def test_what_the_vision_ai_has_to_say(client):
    uid, cid = _setup(client)

    def run(stills, describe="A man on a video call.", table="No", game="A chat website."):
        """stills: the answer about each of the 5 stills."""
        n = iter(stills)
        def ask(jpg, q):
            return next(n) if q == gambling.PROMPT else describe if q == gambling.DESCRIBE else game if q == gambling.GAME else table
        gambling.look(db.get_clip(cid), {}, ask=ask)
        return gambling.seen(db.get_clip(cid))["yes"]

    Y, N = {"gambling": True, "what": "a blackjack table"}, {"gambling": "false"}
    assert run([N] * 5) is False and gambling.why(db.get_clip(cid)) is None
    assert run([Y, Y, N, N, N]) is False                                           # a purple video call, 22 Dec
    assert run([N, Y, N, N, N], describe='A live stream on a website called "Rainbet."') is True
    assert run([N, Y, N, N, N], table="Yes, it is a card table with a dealer.") is True
    assert run([Y, N, Y, Y, Y], game="The game on the screen is CloudRally.") is False     # a neon arcade game, 22 Dec
    assert run([N, Y, N, N, N], game="The game on the screen is Blackjack.") is True
    assert run([Y, N, Y, Y, N], table="Yes.") is True and "blackjack table" in gambling.why(db.get_clip(cid))
    assert run([N, N, {}, N, N]) is None                                           # not a clear answer: looked at again
    assert run([N, N]) is None                                                     # the AI stopped halfway
    # a new version of the video is looked at again
    _looked(cid, True)
    db.update("clips", cid, file=_video("projects/auto/again.mp4"))
    assert gambling.seen(db.get_clip(cid)) is None


def test_clips_the_first_picture_check_got_wrong_come_back(client, tmp_path):
    import schema
    pid = project(me(client))
    rec = tmp_path / "cut.mp4"
    rec.write_bytes(b"x")
    pic, words = "Gambling: the picture shows a casino or betting site.", 'Gambling: "hit or stay" is in the clip.'
    a, b, gone = clip(pid, text=TEXT), clip(pid, text=TEXT), clip(project(me(client)), text=TEXT)
    db.update("projects", pid, source=str(rec))
    for c, why in ((a, pic), (b, words), (gone, pic)):
        db.update("clips", c, let_go=time.time(), let_go_why=why, cleared=time.time(), cleared_why="let_go", file=None,
                  gambling=json.dumps({"v": 1, "file": "x", "yes": True}))
    schema._m29_gambling_look()
    c = db.get_clip(a)
    assert (c["let_go"], c["cleared"], c["gambling"], c["status"]) == (None, None, None, "queued")
    assert db.get_clip(b)["let_go"] and db.get_clip(gone)["let_go"]
    db.update("clips", a, status="ready")


def test_nothing_uploads_it(client, monkeypatch):
    monkeypatch.setattr(publishing, "_launch", lambda *a: pytest.fail("uploaded"))
    uid, cid = _setup(client)
    db.update("clips", cid, transcript="hit or stay " + TEXT, decision="approved")
    c = db.get_clip(cid)
    for plat in ("youtube", "tiktok"):
        with pytest.raises(ValueError, match="gambling"):
            publishing.start(uid, c, plat, {})
    assert client.post(f"/api/clips/{cid}/publish", json={"platforms": ["youtube"]}).status_code == 409
    assert autopost.candidates(uid) == []
    assert "gambling" in postplan.plan(uid, [cid])["skipped"][0]["why"]
    # already scheduled before the rule, and a failed upload waiting to try again
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, manual) VALUES(?,?,?,?,?,?,?,1)",
         (uid, cid, "youtube", time.time() - 5, "public", "waiting", time.time()))
    postplan.sweep()
    r = db.q("SELECT * FROM scheduled_posts WHERE clip_id=?", (cid,), one=True)
    assert r["status"] == "skipped" and "gambling" in r["message"]
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, next_try, mode) VALUES(?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "retrying", time.time(), time.time() - 1, "auto_top"))
    publishing.retry_sweep()
    assert db.q("SELECT status FROM publishes WHERE id=?", (jid,), one=True)["status"] == "error"


def test_a_youtube_post_with_gambling_does_not_go_on_to_tiktok(client):
    uid, cid = _setup(client)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, opts) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time(), "auto_top", json.dumps({"yt_privacy": "public"})))
    conn = {"since": time.time() - 60}
    assert [c["id"] for c in bufferpost.candidates(uid, conn)] == [cid]
    _looked(cid, True)
    assert bufferpost.candidates(uid, conn) == []


def test_automatic_posting_waits_for_the_picture(client, monkeypatch):
    for r in db.q("SELECT id FROM clips"):
        db.update("clips", r["id"], decision="rejected", cleared=1)     # earlier tests' clips stay out of the way
    uid, cid = _setup(client)
    up, looks = [], []
    monkeypatch.setattr(publishing, "_launch", lambda *a: up.append(a))
    monkeypatch.setattr(autopost, "passed", lambda c, cfg: True)
    monkeypatch.setattr(autopost, "_last_post", lambda u: 0)
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("h", "m"))
    monkeypatch.setattr(gambling, "_look_bg", lambda c, st: (looks.append(c), gambling._busy.clear()))
    autopost.sweep()
    for _ in range(100):
        if looks:
            break
        time.sleep(0.01)
    assert looks == [cid] and not up
    _looked(cid, False)
    autopost.sweep()
    assert len(up) == 1


def test_the_queue_lets_go_of_it(client):
    uid, cid = _setup(client)
    act, reason = triage.verdict(db.get_clip(cid), autopost.settings(uid))
    assert act != "remove"
    _looked(cid, True)
    act, reason = triage.verdict(db.get_clip(cid), autopost.settings(uid))
    assert act == "remove" and "slot machine" in reason


def test_a_short_pause_keeps_the_waiting_clips(client):
    uid, cid = _setup(client)
    since = db.get_settings(uid)["top_auto_since"]
    client.put("/api/settings", json={"top_auto": "0"})
    client.put("/api/settings", json={"top_auto": "1"})
    assert db.get_settings(uid)["top_auto_since"] == since
    client.put("/api/settings", json={"top_auto": "0"})
    db.set_setting(uid, "top_auto_paused", str(int(time.time() - 3 * 86400)))
    client.put("/api/settings", json={"top_auto": "1"})
    assert float(db.get_settings(uid)["top_auto_since"]) > float(since)
    # switched off before this version existed: the update notes when
    client.put("/api/settings", json={"top_auto": "0"})
    db.x("DELETE FROM settings WHERE key='top_auto_paused'")
    schema._m28_gambling()
    assert float(db.get_settings(uid)["top_auto_paused"]) > time.time() - 60


def test_no_clip_is_made_from_a_gambling_stream(client):
    uid = me(client)
    pid = project(uid)
    db.update("projects", pid, title="casino night")
    pick = {"start": 10, "end": 40, "text": TEXT, "auto_title": "x", "total": 99, "subs": {}, "reasons": [], "peak_t": 20}
    assert pipeline._create_clips(pid, [pick], {}, 0) == []


def test_a_scheduled_clip_that_cannot_be_checked_does_not_hold_up_the_rest(client, monkeypatch):
    uid, cid = _setup(client)
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("h", "m"))
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, manual) VALUES(?,?,?,?,?,?,?,1)",
         (uid, cid, "youtube", time.time() - 5, "public", "waiting", time.time()))
    st = db.get_settings(uid)
    assert not postplan.due(uid, st, time.time())
    _looked(cid, False)
    assert postplan.due(uid, st, time.time())
