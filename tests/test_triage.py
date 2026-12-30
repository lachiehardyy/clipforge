"""The AI finishes the Review Queue: a failed hook is rewritten and checked, what still can't post is taken out."""
import json
import time

import pytest

import autopost
import db
import gambling
import localai
import pipeline
import triage
from test_autopost import CAP, GOOD, _setup, _video

BAD = {**GOOD, "hook_matches_transcript": 20, "caption_matches": 20, "misleading": True, "why": "it never happened"}


@pytest.fixture(autouse=True)
def _env(client, monkeypatch):
    for r in db.q("SELECT id FROM clips"):
        db.update("clips", r["id"], decision="rejected", cleared=1)     # earlier tests' clips stay out of the way
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("built-in", "text"))
    monkeypatch.setattr(autopost, "_last_post", lambda uid: 0)
    triage._fixing.clear()
    autopost._running.clear()


def _checked(cid, scores=BAD, problems=("the AI thinks the hook or caption could mislead viewers",), **kw):
    s = {k: v for k, v in scores.items()}
    conf = min(s[k] for k in autopost.SCORE_KEYS)
    c = db.get_clip(cid)
    db.update("clips", cid, autocheck=json.dumps({"ok": False, "confidence": conf, "problems": list(problems), "scores": [s, s],
              "screen": "A streamer at a desk", "checked": time.time(), "for": autopost._cap_key(c), "v": autopost.CHECK_V, **kw}),
              gambling=json.dumps({"v": gambling.V, "file": c["file"], "at": time.time(), "yes": False}))


def _pending(client):
    return [x["id"] for x in client.get("/api/library?status=pending&limit=200").json()["clips"]]


def _writer(*hooks):
    notes = []

    def write(c, note, ctx):
        notes.append(note)
        return {**CAP, "title": hooks[0], "main": hooks[0], "options": [{"text": h, "kind": "funny"} for h in hooks]}
    return write, notes


def test_clips_under_the_posting_score_are_deleted(client):
    uid, cid = _setup(client, score=87)
    client.put("/api/settings", json={"top_auto_score": "88"})
    assert cid in _pending(client)
    triage.sweep()
    c = db.get_clip(cid)
    assert c["let_go"] and "Rated 87" in c["let_go_why"] and c["decision"] is None
    assert not db.q("SELECT 1 FROM feedback WHERE clip_id=?", (cid,))           # not a rejection: nothing learned
    assert cid not in _pending(client)
    assert c["file"] is None and c["cleared_why"] == "let_go"                    # its video is gone straight away
    assert client.get("/api/autopost").json()["triage"]["deleted_today"] >= 1
    assert cid in [x["id"] for x in client.get("/api/library?status=let_go&limit=200").json()["clips"]]


def test_a_check_at_80_passes_once_the_bar_is_80(client):
    uid, cid = _setup(client)
    client.put("/api/settings", json={"top_auto_confidence": "90"})
    _checked(cid, {**GOOD, "caption_matches": 80}, ("the AI is only 80% sure (needs 90%): lowest on the caption matching the clip",))
    c = db.get_clip(cid)
    assert not autopost.passed(c, autopost.settings(uid)) and triage.verdict(c, autopost.settings(uid))[0] == "fix"
    client.put("/api/settings", json={"top_auto_confidence": "80"})
    assert autopost.passed(c, autopost.settings(uid)) and triage.verdict(c, autopost.settings(uid))[0] == "wait"
    _checked(cid, {**GOOD, "misleading": True})                                 # sure, but misleading: still no
    assert not autopost.passed(db.get_clip(cid), autopost.settings(uid))


def test_failed_hook_is_rewritten_and_rendered_only_when_it_passes(client, monkeypatch):
    uid, cid = _setup(client)
    db.update("clips", cid, cards=json.dumps([{"text": CAP["title"], "t0": 0, "t1": 3}]))
    _checked(cid)
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: jobs.append((fn, a)))
    write, notes = _writer("The friend in a costume said that 😭", "Chat was scared of a costume 😭")
    asked = []

    def ask(prompt, temp):
        asked.append(prompt)
        return dict(BAD if "said that" in prompt.lower().split("on-screen hook:")[1][:60] else GOOD)
    assert triage.fix(db.get_clip(cid), db.get_settings(uid), ask=ask, write=write)
    c = db.get_clip(cid)
    assert "it never happened" in notes[0] and CAP["main"] in notes[0]          # told what was wrong
    assert len(asked) == 2 and all("A streamer at a desk" in p for p in asked)
    assert json.loads(c["cap"])["main"] == "Chat was scared of a costume 😭"
    assert json.loads(c["cards"])[0]["text"] == json.loads(c["cap"])["title"] == c["title"]
    assert c["status"] == "queued" and len(jobs) == 1 and c["let_go"] is None
    assert autopost.check_of(c) is None                                         # the finished clip is checked in full


def test_a_good_clip_never_gets_a_plain_title_the_best_hook_is_used(client, monkeypatch):
    uid, cid = _setup(client)
    db.update("clips", cid, cards=json.dumps([{"text": CAP["title"]}]))
    _checked(cid)                                                               # the hook it has is made up
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: jobs.append((fn, a)))
    best, other = "Chat was NOT ready for a costume 😭", "Chat was scared of a costume 😭"
    write, notes = _writer("A costume had chat stressed 😭", other, best)
    st, cfg = db.get_settings(uid), autopost.settings(uid)

    def ask(prompt, t):
        hook = prompt.split("On-screen hook:")[1][:60].lower()
        return dict(BAD) if "stressed" in hook else {**GOOD, "engaging": 70 if "not ready" in hook else 55}
    assert not triage.fix(db.get_clip(cid), st, ask=ask, write=write)
    c = db.get_clip(cid)
    assert len(notes) == triage.TRIES and not c["let_go"] and c["file"] and not jobs
    assert json.loads(c["cap"])["title"] == CAP["title"]                        # still matches what's on the video
    assert triage.verdict(c, cfg)[0] == "later" and triage.verdict(c, cfg, time.time() + triage.LATER + 1)[0] == "fix"
    assert triage.fix(c, st, ask=ask, write=write)
    c = db.get_clip(cid)
    cap = json.loads(c["cap"])
    assert len(notes) == triage.ALL_TRIES and len(jobs) == 1 and not c["let_go"]
    assert cap["main"] == best and json.loads(c["cards"])[0]["text"] == cap["title"]
    triage._fixing.clear()
    db.update("clips", cid, status="ready")
    res = autopost.run_check(db.get_clip(cid), st, ask=lambda *a: pytest.fail("already judged"), look=lambda j: {})
    assert res["ok"] and res["confidence"] == 70
    db.update("clips", cid, autocheck=json.dumps(res))
    assert autopost.passed(db.get_clip(cid), cfg)
    assert not autopost.is_settled({**cap, "main": "Kai got arrested 😭"})          # changed by hand: checked like any other


def test_a_clip_is_not_made_again_for_ever(client, monkeypatch):
    """Clip 582, 29 Dec 2026: every new hook passed when it was written, failed after the render, and 56 renders followed."""
    uid, cid = _setup(client)
    db.update("clips", cid, cards=json.dumps([{"text": CAP["title"]}]), version=1)
    _checked(cid)
    jobs, hooks = [], ["Chat was scared of a costume 😭", "Chat was NOT ready for a costume 😭"]
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: jobs.append((fn, a)))
    monkeypatch.setattr(pipeline, "render_clip_row", lambda i: db.update("clips", i, status="ready", version=db.get_clip(i)["version"] + 1))
    st, cfg = db.get_settings(uid), autopost.settings(uid)
    for n in range(12):
        c = db.get_clip(cid)
        if autopost.passed(c, cfg) or triage.verdict(c, cfg)[0] != "fix":
            break
        triage.fix(c, st, ask=lambda p, t: dict(GOOD), write=_writer(hooks[n % 2])[0])
        fn, a = jobs[-1]
        fn(*a)
        res = autopost.run_check(db.get_clip(cid), st, ask=lambda p, t: dict(BAD), look=lambda j: {"what": "A streamer at a desk"})
        db.update("clips", cid, autocheck=json.dumps({**res, "retry": False}))
    c = db.get_clip(cid)
    assert len(jobs) == triage.ALL_TRIES and autopost.passed(c, cfg) and not c["let_go"]
    # turned down for something else after all (a hashtag, say): hours until the next go, not minutes
    _checked(cid)
    assert c["hook_next"] > time.time() + triage.LATER and triage.verdict(db.get_clip(cid), cfg)[0] == "later"


def test_only_made_up_hooks_means_more_rounds_not_a_plain_title(client):
    uid, cid = _setup(client)
    _checked(cid)
    db.update("clips", cid, hook_tries=triage.ALL_TRIES)
    write, notes = _writer("Chat was scared of a costume 😭")
    st = db.get_settings(uid)
    assert not triage.fix(db.get_clip(cid), st, ask=lambda p, t: dict(BAD), write=write)
    c = db.get_clip(cid)
    assert len(notes) == 1 and not c["let_go"] and c["hook_next"] > time.time() + triage.LATER
    assert json.loads(c["cap"])["title"] == CAP["title"]
    assert triage.fix(c, st, ask=lambda p, t: {**GOOD, "engaging": 60}, write=write)
    assert autopost.is_settled(json.loads(db.get_clip(cid)["cap"]))


def test_the_hook_it_had_is_used_when_that_is_the_best(client):
    uid, cid = _setup(client)
    db.update("clips", cid, hook_tries=triage.ALL_TRIES - 1, version=3)
    _checked(cid, {**GOOD, "hook_matches_screen": 70}, ("the AI is only 70% sure (needs 80%): lowest on the hook matching what's on screen",))
    st = db.get_settings(uid)
    assert triage.fix(db.get_clip(cid), st, ask=lambda p, t: dict(BAD), write=_writer("Chat was scared of a costume 😭")[0])
    c = db.get_clip(cid)
    cap = json.loads(c["cap"])
    assert cap["title"] == CAP["title"] and autopost.is_settled(cap) and c["status"] == "ready"


def test_later_rounds_wait_for_claude(client, monkeypatch):
    import claudeplan
    uid, cid = _setup(client)
    client.put("/api/settings", json={"claude_plan": "on"})
    _checked(cid)
    db.update("clips", cid, hook_tries=triage.TRIES)
    monkeypatch.setattr(claudeplan, "usable", lambda spare=0: False)
    write, notes = _writer("Chat was scared of a costume 😭")
    st = db.get_settings(uid)
    assert not triage.fix(db.get_clip(cid), st, ask=lambda p, t: dict(GOOD), write=write)
    assert not notes and db.get_clip(cid)["hook_next"] > time.time()
    db.update("clips", cid, created=time.time() - triage.CLAUDE_WAIT - 60)          # not for ever
    assert triage.fix(db.get_clip(cid), st, ask=lambda p, t: dict(GOOD), write=write) and notes


def test_good_clips_deleted_for_their_text_come_back_once(client, monkeypatch):
    uid, cid = _setup(client)
    pid = db.get_clip(cid)["project_id"]
    db.update("clips", cid, let_go=time.time(), let_go_why="The AI couldn't write a hook that's true to the clip. No.", file=None,
              cleared=time.time(), cleared_why="let_go", cards=json.dumps([{"text": "x"}]), hook_tries=2)
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: jobs.append((fn, a)))
    db.update("projects", pid, live_session=1, source="/gone.mp4")
    st, cfg = db.get_settings(uid), autopost.settings(uid)
    assert triage.bring_back(uid, st, cfg) == []                                # caught live, recording gone
    db.update("projects", pid, live_session=None)
    db.update("clips", cid, score=70)
    assert triage.bring_back(uid, st, cfg) == []                                # not good enough anyway
    db.update("clips", cid, score=90)
    assert triage.bring_back(uid, st, cfg) == [cid] and db.get_settings(uid)["text_deletes_back"] == "1"
    c = db.get_clip(cid)
    assert c["status"] == "queued" and c["let_go"] is None and c["hook_tries"] == 0
    monkeypatch.setattr(pipeline, "render_clip_row", lambda i: db.update("clips", i, status="error", error="404"))
    fn, a = jobs[0]
    fn(*a)                                                                      # the replay was taken down
    c = db.get_clip(cid)
    assert c["let_go"] and c["status"] == "ready" and c["let_go_why"] == triage.GONE


def test_footage_of_waiting_clips_is_kept(client, monkeypatch):
    import types
    import footage
    import storage
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    monkeypatch.setattr(footage, "source_for", lambda pid: types.SimpleNamespace(key=f"k{pid}"))
    seg = [db.x("INSERT INTO segments(source_key, t0, t1, file, bytes, quality, created, used) VALUES(?,?,?,?,?,?,1,1)",
                (f"k{c['project_id']}", a, b, "cache/x.mp4", 1, "final")) for a, b in ((c["t0"] - 5, c["t1"] + 5), (c["t1"] + 99, c["t1"] + 200))]
    assert storage._needed_footage() & set(seg) == {seg[0]}
    db.update("clips", cid, let_go=1)
    assert not storage._needed_footage() & set(seg)


def test_ai_not_answering_does_not_take_a_clip_out(client):
    uid, cid = _setup(client)
    _checked(cid)

    def write(c, note, ctx):
        raise TimeoutError()
    assert not triage.fix(db.get_clip(cid), db.get_settings(uid), ask=lambda p, t: {}, write=write)
    c = db.get_clip(cid)
    assert c["let_go"] is None and triage.verdict(c, autopost.settings(uid))[0] == "wait"


def test_failed_render_puts_the_old_hook_back_and_is_tried_again(client, monkeypatch):
    uid, cid = _setup(client)
    db.update("clips", cid, cards=json.dumps([{"text": CAP["title"]}]), version=1)
    _checked(cid)
    before = db.get_clip(cid)
    jobs = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: jobs.append((fn, a)))
    triage.fix(before, db.get_settings(uid), ask=lambda p, t: dict(GOOD), write=_writer("Chat was scared of a costume 😭")[0])
    monkeypatch.setattr(pipeline.engine, "render_clip", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("gone")))
    fn, a = jobs[0]
    fn(*a)                                                                      # the footage is gone, so this fails
    c = db.get_clip(cid)
    assert (c["cap"], c["cards"], c["title"]) == (before["cap"], before["cards"], before["title"])
    assert not c["let_go"] and c["render_fails"] == 1 and triage.verdict(c, autopost.settings(uid))[0] == "later"
    db.update("clips", cid, render_fails=triage.RENDER_TRIES - 1)
    triage._render(db.get_clip(cid))
    c = db.get_clip(cid)
    assert c["let_go"] and "no longer available" in c["let_go_why"] and not triage._fixing


def test_clips_you_touched_and_queues_without_auto_posting_are_left_alone(client, monkeypatch):
    uid, cid = _setup(client, score=87)
    client.put("/api/settings", json={"top_auto_score": "88"})
    client.patch(f"/api/clips/{cid}", json={"cap": CAP})
    triage.sweep()
    assert db.get_clip(cid)["let_go"] is None
    db.update("clips", cid, mine=0)
    for body in ({"queue_auto": "0"}, {"queue_auto": "1", "top_auto": "0"}):
        client.put("/api/settings", json=body)
        triage.sweep()
        assert db.get_clip(cid)["let_go"] is None
    client.put("/api/settings", json={"top_auto": "1"})
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": (None, None))  # no AI: nothing could post anyway
    triage.sweep()
    assert db.get_clip(cid)["let_go"] is None


def test_posted_clips_are_not_waiting(client):
    import queuerules
    uid, cid = _setup(client)
    n = queuerules.awaiting_count(uid)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time(), "auto"))
    assert cid not in _pending(client) and queuerules.awaiting_count(uid) == n - 1


def test_a_clip_being_uploaded_is_never_deleted(client):
    uid, cid = _setup(client, score=70)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
         (cid, uid, "tiktok", "uploading", time.time(), "manual"))
    triage.sweep()
    assert db.get_clip(cid)["let_go"] is None and db.get_clip(cid)["file"]


def test_update_lowers_only_the_90_bar(client):
    import schema
    uid, _ = _setup(client)
    for was, now in (("90", "80"), ("95", "95")):
        db.set_setting(uid, "top_auto_confidence", was)
        schema._m22_triage()
        assert db.get_settings(uid)["top_auto_confidence"] == now


def test_live_clip_whose_recording_is_gone_is_taken_out_without_writing_hooks(client, tmp_path):
    uid, cid = _setup(client)
    db.update("clips", cid, cards=json.dumps([{"text": CAP["title"]}]))
    _checked(cid)
    cut = tmp_path / "1_1_10.mp4"
    db.update("projects", db.get_clip(cid)["project_id"], live_session=1, source=str(cut))
    cfg = autopost.settings(uid)
    assert triage.verdict(db.get_clip(cid), cfg)[0] == "remove"
    cut.write_bytes(b"x")
    assert triage.verdict(db.get_clip(cid), cfg)[0] == "fix"


def test_live_recording_is_kept_while_its_clip_may_need_a_new_hook(client, tmp_path):
    import os
    import livewatch
    uid, cid = _setup(client)
    d = tmp_path / "live" / "cuts"
    d.mkdir(parents=True)
    cut = d / "1_1_10.mp4"
    cut.write_bytes(b"x")
    os.utime(cut, (time.time() - 5 * 3600,) * 2)
    db.update("projects", db.get_clip(cid)["project_id"], live_session=1, source=str(cut))
    livewatch.tidy_cuts(tmp_path)
    assert cut.exists()
    triage.let_go(cid, "x")
    livewatch.tidy_cuts(tmp_path)
    assert not cut.exists()


def test_alerts_only_for_youtube_posts_and_content_rewards(client, monkeypatch):
    import alerts
    import schema
    uid, cid = _setup(client)
    db.set_setting(uid, "phone_alerts_all", "1")
    schema._m23_fewer_alerts()
    sent = []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append(a[1]))
    alerts.forward(uid, "3 clips ready to review")
    for plat, status, want in (("youtube", "error", 0), ("tiktok", "done", 0), ("youtube", "done", 1)):
        for mode in ("auto", "auto_top", "scheduled"):
            sent.clear()
            alerts.auto_post_result(db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) "
                                         "VALUES(?,?,?,?,?,?)", (cid, uid, plat, status, time.time(), mode)))
            assert len(sent) == want, (plat, status, mode, sent)
    sent.clear()
    for url, want in (("https://contentrewards.com/x", 1), ("https://reachclipping.com/x", 0)):
        camp = db.x("INSERT INTO campaigns(user_id, name, submit_url, created) VALUES(?,?,?,?)", (uid, "BWW", url, time.time()))
        sid = db.x("INSERT INTO submissions(user_id, campaign_id, clip_id, platform, status, posted_at, created) "
                   "VALUES(?,?,?,?,?,?,?)", (uid, camp, cid, "youtube", "posted", time.time(), time.time()))
        for _ in range(2):                                                      # marked twice: one alert
            assert client.patch(f"/api/submissions/{sid}", json={"status": "submitted"}).status_code == 200
        assert len(sent) == want
        sent.clear()


def test_a_clip_that_passed_but_could_not_be_uploaded_is_not_deleted(client):
    uid, cid = _setup(client)
    db.update("clips", cid, created=time.time() - 9 * 86400)
    cfg = autopost.settings(uid)
    _checked(cid, GOOD, ())
    assert triage.verdict(db.get_clip(cid), cfg)[0] == "wait"
    _checked(cid, GOOD, ("the AI thinks the hook or caption could mislead viewers",))
    assert triage.verdict(db.get_clip(cid), cfg)[0] == "remove"


def test_one_alert_when_youtube_signs_out_and_the_clip_is_tried_again(client, monkeypatch):
    import alerts
    uid, cid = _setup(client)
    client.put("/api/settings", json={"phone_alerts_all": "0"})
    sent = []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append(a[1]))

    def job(status, stage, msg):
        db.update("clips", cid, auto_posted=time.time())
        alerts.auto_post_result(db.x("INSERT INTO publishes(clip_id, user_id, platform, status, stage, message, created, mode) "
                                     "VALUES(?,?,?,?,?,?,?,?)", (cid, uid, "youtube", status, stage, msg, time.time(), "auto_top")))
    job("error", "auth", "YouTube token refresh failed (503): try later")          # YouTube's own trouble: not signed out
    assert sent == [] and not db.get_settings(uid).get("posting_stopped")
    for _ in range(2):
        job("error", "auth", "YouTube token refresh failed (400): Token has been expired or revoked.")
    assert len(sent) == 1 and "sign in to YouTube" in sent[0]
    assert cid in [c["id"] for c in autopost.candidates(uid)]                      # nothing was uploaded: tried again...
    _checked(cid, GOOD, ())
    posted = []
    monkeypatch.setattr(autopost, "post", lambda u, c, cfg: posted.append(c["id"]))
    autopost.sweep()
    assert not posted                                                              # ...but not straight away
    autopost.sweep(now=time.time() + autopost.SIGNED_OUT_WAIT + 5)
    assert posted == [cid]
    job("error", "upload", "The connection failed during the upload")              # may be on YouTube: never again
    assert cid not in [c["id"] for c in autopost.candidates(uid)]
    job("done", "done", "Uploaded")
    assert not db.get_settings(uid).get("posting_stopped") and len(sent) == 2


def test_posting_does_not_wait_for_hooks_being_written(client, monkeypatch):
    """22 Dec: 4 clips that had passed sat unposted because a new hook was started every minute before posting ran."""
    uid, cid = _setup(client)
    _checked(cid, GOOD, ())
    posted = []
    monkeypatch.setattr(autopost, "post", lambda u, c, cfg: posted.append(c["id"]))
    autopost._running.set()                                  # the AI is busy with another clip's hook
    autopost.sweep()
    assert posted == [cid]


def _checks(cid, *bad):
    db.update("clips", cid, qa="fail", checks=json.dumps([{"label": b, "ok": False} for b in bad]))


def test_clip_of_an_ended_campaign_still_posts_and_is_not_submitted(client):
    import campaigns
    import rules
    uid, cid = _setup(client)
    cfg = autopost.settings(uid)
    _checked(cid, GOOD, ())
    _checks(cid, rules.ENDED)
    assert cid in [c["id"] for c in autopost.candidates(uid)] and triage.verdict(db.get_clip(cid), cfg)[0] == "wait"
    camp = db.x("INSERT INTO campaigns(user_id, name, end_date, created) VALUES(?,?,?,?)", (uid, "Over", "2020-01-01", time.time()))
    db.update("projects", db.get_clip(cid)["project_id"], campaign_id=camp)
    assert campaigns.on_posted(uid, cid, "youtube", "https://youtube.com/shorts/x") is None
    _checks(cid, "Required hashtags in caption")
    assert cid not in [c["id"] for c in autopost.candidates(uid)]
    assert triage.verdict(db.get_clip(cid), cfg) == ("remove", "It breaks a campaign rule: Required hashtags in caption.")


def _streamed(cid, day, **kw):
    import monitor
    t = monitor.clip_since({"clip_since": day}) + 3600
    c = db.get_clip(cid)
    db.x("INSERT INTO streams(user_id, creator_id, ext_id, title, started, project_id) VALUES(?,?,?,?,?,?)",
         (1, 0, f"x{cid}", "s", t, c["project_id"]))


def test_old_waiting_clips_are_deleted_once_and_the_rest_stays(client):
    import schema
    ids = {}
    for name, day in (("old", "2026-12-21"), ("new", "2026-12-22"), ("approved", "2026-12-20"), ("campaign", "2026-12-20"),
                      ("mine", "2026-12-20"), ("posted", "2026-12-20")):
        uid, ids[name] = _setup(client)
        _streamed(ids[name], day)
    uid, ids["unknown"] = _setup(client)
    db.update("clips", ids["approved"], decision="approved")
    db.update("clips", ids["mine"], mine=1)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
         (ids["posted"], uid, "youtube", "done", time.time(), "auto_top"))
    camp = db.x("INSERT INTO campaigns(user_id, name, active, created) VALUES(?,?,?,?)", (uid, "Runs", 1, time.time()))
    db.update("projects", db.get_clip(ids["campaign"])["project_id"], campaign_id=camp)
    client.put("/api/settings", json={"clip_since": "2026-12-21", "top_auto": "0"})      # posting switched off: still done
    schema._m32_newest_first()
    assert db.get_settings(uid)["clip_since"] == "2026-12-22"
    triage.sweep()
    assert [n for n, i in ids.items() if db.get_clip(i)["let_go"]] == ["old"] and db.get_clip(ids["old"])["file"] is None
    uid, late = _setup(client)
    _streamed(late, "2026-12-20")
    triage.sweep()
    assert not db.get_clip(late)["let_go"]                                      # once, not for ever
    client.put("/api/settings", json={"clip_since": "2026-12-16"})


def test_one_video_campaigns_then_campaigns_then_the_newest_stream(client):
    uid, old = _setup(client, score=95)
    uid, new = _setup(client, score=86)
    uid, best = _setup(client, score=90)
    more = [_setup(client, score=81)[1] for _ in range(4)]
    video, older_video, camp, older_camp = more
    for cid, day in ((old, "2026-12-22"), (new, "2026-12-23"), (best, "2026-12-23"), (video, "2026-12-20"), (older_video, "2026-12-19"),
                     (camp, "2026-12-21"), (older_camp, "2026-12-20")):
        _streamed(cid, day)
    clips = [db.get_clip(i) for i in (old, new, best, *more)]
    pid = {i: db.get_clip(i)["project_id"] for i in more}
    assert [c["id"] for c in autopost.in_order(clips, {pid[video], pid[older_video]}, set(pid.values()))] == [
        older_video, video, camp, older_camp, best, new, old]
    assert [c["id"] for c in autopost.candidates(uid) if c["id"] in (old, new, best)] == [best, new, old]


def test_nothing_under_the_two_bars_stays_whatever_the_settings(client):
    import queuerules
    import schema
    from helpers import project
    uid, cid = _setup(client, score=90)
    pid = db.get_clip(cid)["project_id"]
    camp = db.x("INSERT INTO campaigns(user_id, name, active, video_url, created) VALUES(?,?,?,?,?)",
                (uid, "One stream", 1, "https://www.twitch.tv/videos/1", time.time()))
    video = project(uid, campaign_id=camp)
    db.update("campaigns", camp, video_project_id=video)
    client.put("/api/settings", json={"campaign_score": "65", "top_auto_score": "70", "quality_threshold": "60", "top_auto": "0"})
    assert autopost.score_bar(autopost.settings(uid), True) == 78 and queuerules.limits(db.get_settings(uid), video)[0] == 78
    assert autopost.score_bar(autopost.settings(uid)) == 85 and queuerules.limits(db.get_settings(uid), pid)[0] == 85

    def made(score, project_id=pid, **kw):
        c = {**db.get_clip(cid), "project_id": project_id, "score": score, "judge": json.dumps({"total": score}), "file": _video(), **kw}
        c.pop("id")
        return db.x(f"INSERT INTO clips({','.join(c)}) VALUES({','.join('?' * len(c))})", tuple(c.values()))
    low, low_video, edge = made(84), made(77, video), made(78, video)
    approved, mine = made(60, decision="approved"), made(60, mine=1)
    posted, planned = made(60), made(60)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created) VALUES(?,?,?,?,?)", (posted, uid, "youtube", "done", time.time()))
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, status, created) VALUES(?,?,?,?,?,?)",
         (uid, planned, "youtube", time.time() + 9e4, "waiting", time.time()))
    triage.sweep()                                  # automatic posting is off: the rule still holds
    for gone, why in ((low, "Rated 84. Clips without a campaign need 85 or more."), (low_video, "Rated 77. Campaign clips need 78 or more.")):
        c = db.get_clip(gone)
        assert c["let_go"] and c["file"] is None and c["let_go_why"] == why
    assert not any(db.get_clip(x)["let_go"] for x in (cid, edge, approved, mine, posted, planned))
    assert not {low, low_video} & set(_pending(client))
    schema._m41_campaigns_first()
    st = db.get_settings(uid)
    assert (st["top_auto_score"], st["quality_threshold"]) == ("85", "78")
