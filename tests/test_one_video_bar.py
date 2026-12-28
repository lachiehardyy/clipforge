"""A campaign about one chosen video gets as many clips as its own rules allow; everything else keeps the normal bar."""
import json
import time

import pytest

import autopost
import db
import footage
import gambling
import localai
import orchestrator
import pipeline
import queuerules
import rules
import triage
from helpers import clip, me, project
from test_autopost import CAP, GOOD, TEXT, _setup, _video

VID = "https://www.twitch.tv/videos/2965361933"


@pytest.fixture(autouse=True)
def _env(client, monkeypatch):
    for r in db.q("SELECT id FROM clips"):
        db.update("clips", r["id"], decision="rejected", cleared=1)     # earlier tests' clips stay out of the way
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("built-in", "text"))
    monkeypatch.setattr(autopost, "_last_post", lambda uid: 0)
    triage._fixing.clear()
    autopost._running.clear()


def _campaign(uid, video=VID, **kw):
    f = {"user_id": uid, "name": "One stream", "active": 1, "video_url": video, "created": time.time(), **kw}
    return db.x(f"INSERT INTO campaigns({','.join(f)}) VALUES({','.join('?' * len(f))})", tuple(f.values()))


def _video_project(uid, **kw):
    k = _campaign(uid, **kw)
    pid = project(uid, campaign_id=k)
    db.update("projects", pid, source=VID, options=json.dumps({"campaign_video": True, "min_len": 20.0, "max_len": 0}))
    db.update("campaigns", k, video_project_id=pid)
    return pid, k


def _creator(uid, camp):
    return db.x("INSERT INTO creators(user_id, name, platform, handle, status, campaign_id, created) VALUES(?,?,?,?,?,?,?)",
                (uid, "Jason", "twitch", "j" + str(camp), "active", camp, time.time()))


def _clip(pid, score, **kw):
    cid = clip(pid, text=TEXT, cap=CAP, file=_video(), qc={"ok": True, "checks": []}, judge={"total": score}, **kw)
    db.update("clips", cid, score=score)
    return cid


def _checked(cid, conf, **kw):
    s = {**GOOD, "engaging": conf, **kw}
    c = db.get_clip(cid)
    db.update("clips", cid, autocheck=json.dumps({"ok": False, "confidence": conf, "scores": [s, s], "screen": "x", "checked": time.time(),
              "problems": ["the AI thinks the hook or caption could mislead viewers"] if kw.get("misleading") else [],
              "for": autopost._cap_key(c), "v": autopost.CHECK_V}),
              gambling=json.dumps({"v": gambling.V, "file": c["file"], "at": time.time(), "yes": False}))


def test_which_projects_count(client):
    uid = me(client)
    one, k1 = _video_project(uid)
    many = _campaign(uid, video=None)
    stream = project(uid, campaign_id=many, creator_id=_creator(uid, many))
    pasted = project(uid, campaign_id=many)                       # pasted by hand, but the campaign follows a creator
    files = project(uid, campaign_id=_campaign(uid, video=None))  # approved videos given one by one, no creators
    ended, _ = _video_project(uid, end_date="2020-01-01")
    off, _ = _video_project(uid, active=0)
    assert queuerules.video_projects(uid) == {one, files}
    st = db.get_settings(uid)
    assert queuerules.limits(st, one) == (78, 30)
    for pid in (stream, pasted):                                  # a campaign, but not one video: the normal number of clips
        assert queuerules.limits(st, pid) == (78, 3)
    for pid in (ended, off, project(uid)):
        assert queuerules.limits(st, pid) == queuerules.limits(st) == (85, 3)
    client.put("/api/settings", json={"video_more": "0"})
    assert queuerules.video_projects(uid) == set()


def test_queue_keeps_more_of_that_video_only(client):
    uid = me(client)
    client.put("/api/settings", json={"quality_threshold": "86", "judge_min_score": "70"})
    pid, _ = _video_project(uid)
    good = [_clip(pid, s) for s in (82, 81, 80, 79, 79, 78)]
    low = _clip(pid, 77)
    normal = [_clip(project(uid), s) for s in (85, 79)]
    shown = {x["id"] for x in client.get("/api/library?status=pending&limit=200").json()["clips"]}
    assert set(good) <= shown and low not in shown and not shown & set(normal)
    assert queuerules.held_back(uid) == {low, *normal}


def test_posts_at_the_easier_bar_and_first(client):
    uid, other = _setup(client, score=95)
    client.put("/api/settings", json={"top_auto_score": "85", "top_auto_confidence": "80"})
    cfg = autopost.settings(uid)
    pid, _ = _video_project(uid)
    a, b, low = _clip(pid, 78), _clip(pid, 80), _clip(pid, 77)
    plain = _clip(project(uid), 84)
    assert [c["id"] for c in autopost.candidates(uid)] == [b, a, other]
    for cid in (a, plain, other):
        _checked(cid, 70)
    assert autopost.passed(db.get_clip(a), cfg)
    assert not autopost.passed(db.get_clip(other), cfg)                     # 70% sure isn't enough for other clips
    assert triage.verdict(db.get_clip(a), cfg)[0] == "wait"
    assert triage.verdict(db.get_clip(plain), cfg)[0] == "remove"
    assert triage.verdict(db.get_clip(low), cfg)[0] == "remove"
    _checked(a, 70, misleading=True)                                        # untrue is never fine
    assert not autopost.passed(db.get_clip(a), cfg)


def test_campaign_rules_and_gambling_still_count(client):
    uid, _ = _setup(client)
    cfg = autopost.settings(uid)
    pid, _ = _video_project(uid)
    a, b = _clip(pid, 90), _clip(pid, 90)
    db.update("clips", a, qa="fail", checks=json.dumps([{"label": "Required hashtags in caption", "ok": False}]))
    db.update("clips", b, transcript="put it all on black, spin the roulette wheel, I bet 500 on the casino slots")
    assert not {a, b} & {c["id"] for c in autopost.candidates(uid)}
    assert "campaign rule" in triage.verdict(db.get_clip(a), cfg)[1]
    assert "Gambling" in triage.verdict(db.get_clip(b), cfg)[1]


def test_easier_is_never_stricter(client):
    uid = me(client)
    client.put("/api/settings", json={"quality_threshold": "85", "campaign_score": "90", "max_clips_per_stream": "0"})
    pid, _ = _video_project(uid)
    assert queuerules.limits(db.get_settings(uid), pid) == (85, 0)
    assert autopost.score_bar(autopost.settings(uid), True) == autopost.score_bar(autopost.settings(uid))


def test_no_maximum_length_means_yours_not_25_seconds():
    st = {"clip_min_sec": "20", "clip_max_sec": "45"}
    assert pipeline.clip_length_limits({"min_len": 20.0, "max_len": 0}, st) == (20.0, 45.0)
    assert pipeline.clip_length_limits({"min_len": 0, "max_len": 60}, st) == (20.0, 60.0)


def test_words_from_rejected_clips_dont_rule_moments_out(client, monkeypatch):
    monkeypatch.setattr(rules, "learned", lambda *a: {"want": ["zombie"], "avoid": ["money"], "weights": None})
    assert rules.apply_learning({"want": [], "avoid": ["slurs"]}, 1, avoid=False)["avoid"] == ["slurs"]
    assert "money" in rules.apply_learning({"want": [], "avoid": []}, 1)["avoid"]


def test_already_clipped_videos_are_gone_through_again(client, monkeypatch):
    uid = me(client)
    client.put("/api/settings", json={"quality_threshold": "78"})
    old, _ = _video_project(uid)
    new, _ = _video_project(uid)
    busy, _ = _video_project(uid)
    for pid, had in ((old, 80), (new, 78), (busy, 80)):
        db.update("projects", pid, ingest=json.dumps({"stage2": {"threshold": had}}))
    db.update("projects", busy, status="analyzing")
    monkeypatch.setattr(footage, "is_stream_first", lambda p: True)
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, prio=1: jobs.append((fn.__name__, a[0])) or True)
    mine = {old, new, busy}
    assert set(pipeline.look_again()) & mine == {old} and ("run_refind", old) in jobs
    assert db.get_project(old)["status"] == "analyzing"
    for _ in range(pipeline.LOOKS + 3):   # closed in the middle each time: not for ever
        db.update("projects", old, status="done")
        pipeline.look_again()
    assert jobs.count(("run_refind", old)) == pipeline.LOOKS


def test_a_second_look_cut_off_by_an_update_starts_again_until_it_has_its_clips(client, monkeypatch):
    uid = me(client)
    client.put("/api/settings", json={"quality_threshold": "78"})
    monkeypatch.setattr(footage, "is_stream_first", lambda p: True)
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, prio=1: True)
    look = {"bar": 78, "tries": 3}
    # moments were reviewed at the new bar, then the app closed before any became a clip (Sydeon's stream)
    cut, _ = _video_project(uid)
    # finished on the version before this one, which kept no note of it (Masayoshi's stream)
    fine, _ = _video_project(uid)
    for pid, msg in ((cut, "4 clips ready"), (fine, "24 new clips added")):
        db.update("projects", pid, message=msg, ingest=json.dumps({"stage2": {"threshold": 78}}),
                  options=json.dumps({"campaign_video": True, "looked_again": look}))
    assert set(pipeline.look_again()) & {cut, fine} == {cut}
    db.update("projects", cut, status="done", message="4 clips ready")
    assert cut in pipeline.look_again()              # closed again
    pipeline.looked(cut)
    db.update("projects", cut, status="done", message="4 clips ready")
    assert cut not in pipeline.look_again()


def test_looking_again_adds_to_the_clips_there_are(client, monkeypatch):
    """The real second look: moments between the bars become clips, the ones already made stay, the limit counts both."""
    uid = me(client)
    client.put("/api/settings", json={"quality_threshold": "78", "video_max": "4"})
    pid, _ = _video_project(uid)
    db.update("projects", pid, a0=0, a1=7200, duration=7200)
    kept = _clip(pid, 80, t0=100.0, t1=130.0)
    gone = _clip(pid, 76, t0=1000.0, t1=1030.0)
    db.update("clips", gone, let_go=time.time(), let_go_why="Rated 76. Clips need 80 or more to post by themselves.")
    seen = {}

    def decide(run, r0, r1, setp, T, exclude=()):
        seen["exclude"] = list(exclude)
        return []
    monkeypatch.setattr(orchestrator, "_scan", lambda *a: None)
    monkeypatch.setattr(orchestrator, "_decide", decide)
    monkeypatch.setattr(footage, "source_for", lambda p: type("S", (), {"duration": 7200})())
    orchestrator.refind_stream(pid, {}, lambda *a: None, lambda: False)
    assert seen["exclude"] == [(100.0, 130.0)]       # the one deleted only for its score may come back
    assert db.get_clip(kept)
