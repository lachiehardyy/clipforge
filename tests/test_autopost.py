"""Top clips (85+) posted to YouTube Shorts by themselves, the caption check, the phone alert, and the 2-hour keep."""
import json
import subprocess
import time
from pathlib import Path

import alerts
import autopost
import db
import engine
import pipeline
import publishing
import schema
import storage
from helpers import clip, me, project

TEXT = ("chat was so scared bro they thought I was getting robbed for real, there's somebody outside the door "
        "and I'm like no way no way, then it was just my friend in a costume")
CAP = {"title": "Chat thought bro was getting robbed 💀", "main": "Chat really thought bro was getting robbed 💀 wait for it",
       "tags": ["#trending", "#trend", "#fyp", "#foryoupage", "#viral", "#shorts", "#ytshorts", "#youtubeshorts", "#irl"],
       "writer": "ai"}
GOOD = {"hook_matches_transcript": 92, "hook_matches_screen": 88, "caption_matches": 90, "engaging": 91,
        "misleading": False, "why": "fits"}


def _video(rel="projects/auto/clip.mp4", secs=24):
    p = Path(pipeline.DATA) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        subprocess.run([engine.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=180x320:rate=10:duration={secs}",
                        "-pix_fmt", "yuv420p", "-y", str(p)], check=True, capture_output=True)
    return rel


def _setup(client, score=88, cap=CAP, t1=40.0, **kw):
    uid = me(client)
    db.save_connection(uid, "youtube", "tok", "refresh", time.time() + 3600, "Me")
    client.put("/api/settings", json={"top_auto": "1"})
    db.set_setting(uid, "top_auto_since", str(int(time.time()) - 60))
    cid = clip(project(uid), text=TEXT, t1=t1, cap=cap, file=_video(), qc={"ok": True, "checks": []}, **kw)
    db.update("clips", cid, score=score)
    return uid, cid


def _fake_ai(scores=GOOD, decoy=10):
    def ask(prompt, temp):
        if autopost.DECOY in prompt:
            return {**scores, "hook_matches_transcript": decoy}
        return dict(scores)
    return ask, (lambda jpgs: {"what": "A streamer at a desk looks shocked at a person in a green costume at the door."})


def test_switching_on_counts_only_new_clips_and_migration_turns_it_on(client):
    uid = me(client)
    old = clip(project(uid), text=TEXT, cap=CAP, file=_video(), qc={"ok": True})
    db.update("clips", old, score=95)
    db.save_connection(uid, "youtube", "tok", "refresh", time.time() + 3600, "Me")
    assert autopost.settings(uid)["top_auto"] == "0"
    schema._m13_top_autopost()                       # Lachie's Mac: YouTube connected, so it is switched on
    cfg = autopost.settings(uid)
    assert cfg["top_auto"] == "1" and float(cfg["top_auto_since"]) > 0
    db.update("clips", old, created=time.time() - 3600)
    assert autopost.candidates(uid) == []            # made before it was switched on: never posted by itself
    client.put("/api/settings", json={"top_auto": "0"})
    assert autopost.settings(uid)["top_auto"] == "0"


def test_only_85_plus_ready_long_unrejected_clips(client):
    uid, cid = _setup(client)
    low = clip(project(uid), text=TEXT, cap=CAP, file=_video(), qc={"ok": True}); db.update("clips", low, score=84)
    short = clip(project(uid), text=TEXT, cap=CAP, file=_video(), t1=25.0, qc={"ok": True}); db.update("clips", short, score=90)
    rej = clip(project(uid), text=TEXT, cap=CAP, file=_video(), decision="rejected", qc={"ok": True}); db.update("clips", rej, score=95)
    ids = [c["id"] for c in autopost.candidates(uid)]
    assert cid in ids and low not in ids and short not in ids and rej not in ids


def test_caption_check_passes_only_when_sure(client):
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    ask, look = _fake_ai()
    r = autopost.run_check(c, ask=ask, look=look)
    assert r["ok"] and r["confidence"] == 88 and "costume" in r["screen"], r
    # unsure on one score -> no
    r = autopost.run_check(c, ask=_fake_ai({**GOOD, "engaging": 70})[0], look=look)
    assert not r["ok"] and "only 70% sure" in r["problems"][0]
    # it liked a made-up hook too -> its scores can't be trusted
    r = autopost.run_check(c, ask=_fake_ai(decoy=80)[0], look=look)
    assert not r["ok"] and any("made-up hook" in p for p in r["problems"])
    r = autopost.run_check(c, ask=_fake_ai({**GOOD, "misleading": True})[0], look=look)
    assert not r["ok"] and any("mislead" in p for p in r["problems"])


def test_rules_reject_fallback_hooks_missing_tags_and_made_up_facts(client):
    ask, look = _fake_ai()
    for cap, why in (({**CAP, "writer": "rules"}, "built-in rules"),
                     ({**CAP, "tags": CAP["tags"][1:]}, "#trending"),
                     ({**CAP, "title": "Chat thought bro was getting robbed"}, "no emoji"),
                     ({**CAP, "title": "Bro got arrested by police live 💀"}, "not in the clip"),
                     ({**CAP, "title": "I thought I was getting robbed 💀"}, "I/my")):
        uid, cid = _setup(client, cap=cap)
        r = autopost.run_check(db.get_clip(cid), ask=ask, look=look)
        assert not r["ok"] and any(why in p for p in r["problems"]), (why, r["problems"])


def test_no_ai_means_no_automatic_post(client, monkeypatch):
    import localai
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": (None, None))
    uid, cid = _setup(client)
    r = autopost.run_check(db.get_clip(cid))
    assert not r["ok"] and "no AI" in r["problems"][0]
    st = client.get("/api/autopost").json()
    assert st["on"] and any("built-in AI" in n for n in st["needs"])


def _sweep_until_posted(monkeypatch, launched):
    ask, look = _fake_ai()
    real = autopost.run_check
    monkeypatch.setattr(autopost, "run_check", lambda c, st=None: real(c, st, ask=ask, look=look))
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a))
    monkeypatch.setattr(autopost, "_last_post", lambda uid: 0)
    for _ in range(40):
        autopost.sweep()
        for _ in range(100):
            if not autopost._running.is_set():
                break
            time.sleep(0.05)
        if launched:
            return


def test_sweep_checks_posts_alerts_and_deletes_after_two_hours(client, monkeypatch):
    for r in db.q("SELECT id FROM clips WHERE auto_posted IS NULL"):     # earlier tests' clips stay out of the way
        db.update("clips", r["id"], created=0)
    uid, cid = _setup(client, score=91)
    launched = []
    _sweep_until_posted(monkeypatch, launched)
    assert launched, db.get_clip(cid)["autocheck"]
    jid, _u, plat, c, opts = launched[0]
    assert plat == "youtube" and c["id"] == cid and opts["yt_privacy"] == "public"
    assert opts["title"] == CAP["title"] and "#youtubeshorts" in opts["description"]
    job = db.q("SELECT * FROM publishes WHERE id=?", (jid,), one=True)
    assert job["mode"] == "auto_top" and db.get_clip(cid)["auto_posted"]
    # out of the Review Queue, shown above it instead
    pend = client.get("/api/library?status=pending&limit=200").json()["clips"]
    assert cid not in [x["id"] for x in pend]

    # the upload finished: the phone alert opens the post
    db.update("publishes", jid, status="done", url="https://youtube.com/shorts/abc", updated=time.time())
    sent = []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append((a, k)))
    alerts.auto_post_result(jid)
    (a, k), = sent
    assert a[1] == "Posted to YouTube Shorts 🎉" and k["click"] == "https://youtube.com/shorts/abc" and k["force"]
    assert "Delete it on YouTube" in a[2]
    rec = client.get("/api/autopost").json()["recent"]
    assert rec[0]["id"] == cid and rec[0]["url"].endswith("abc") and rec[0]["goes"]

    # "Keep in ClipForge" keeps its video; without it, it goes straight away
    client.post(f"/api/clips/{cid}/autopost-keep", json={"keep": True})
    storage.posted_sweep()
    assert db.get_clip(cid)["file"]
    client.post(f"/api/clips/{cid}/autopost-keep", json={"keep": False})
    path = Path(pipeline.DATA) / db.get_clip(cid)["file"]
    storage.posted_sweep()
    c = db.get_clip(cid)
    assert c["file"] is None and c["cleared_why"] == "auto_posted" and not path.exists()
    lib = client.get("/api/library?limit=200").json()["clips"]
    assert cid not in [x["id"] for x in lib]
    # never posted again by itself
    assert cid not in [x["id"] for x in autopost.candidates(uid)]


def test_failed_upload_goes_back_to_the_queue(client, monkeypatch):
    uid, cid = _setup(client)
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, message, created, mode) VALUES(?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "error", "YouTube said no", time.time(), "auto_top"))
    db.update("clips", cid, auto_posted=time.time())
    sent = []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append((a, k)))
    alerts.auto_post_result(jid)
    assert sent == []                       # the phone only hears about clips that went up...
    client.put("/api/settings", json={"phone_alerts_all": "1"})
    alerts.auto_post_result(jid)            # ...unless "send everything else" is on
    client.put("/api/settings", json={"phone_alerts_all": "0"})
    assert sent and "failed" in sent[0][0][1] and db.get_clip(cid)["auto_posted"] is None
    assert cid not in [x["id"] for x in autopost.candidates(uid)]       # not tried again by itself


def test_hand_post_page_has_it_while_it_stays(client):
    import handpost
    uid, cid = _setup(client)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, created, updated, mode) VALUES(?,?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", "https://youtube.com/shorts/x", time.time(), time.time(), "auto_top"))
    db.update("clips", cid, auto_posted=time.time())
    assert cid in [i["clip_id"] for i in handpost.items(uid)]
    assert json.loads(json.dumps(client.get("/api/autopost").json()))["youtube"] is True


def test_editing_the_caption_needs_a_new_check(client):
    uid, cid = _setup(client)
    ask, look = _fake_ai()
    db.update("clips", cid, autocheck=json.dumps(autopost.run_check(db.get_clip(cid), ask=ask, look=look)))
    assert autopost.check_of(db.get_clip(cid))["ok"]
    db.update("clips", cid, cap=json.dumps({**CAP, "title": "Chat was not ready for this 😭"}))
    assert autopost.check_of(db.get_clip(cid)) is None


def test_title_case_hook_naming_the_streamer_passes_the_rules(client):
    """Lachie's 80+ clips were all skipped: the on-screen hook is Title Case, so every capitalised word looked like a
    name that isn't in the transcript, and the streamer's name (which the hook writer is allowed to use) wasn't known."""
    text = ("alright I'm gonna let you guys pick your one, who is it, pick your one, no way you picked him, "
            "he can't even shoot bro")
    cap = {"title": "No Way Lacy Picked That Player 😭", "main": "No way Lacy picked that player 😭",
           "tags": CAP["tags"], "writer": "ai"}
    c = {"transcript": text, "t0": 0, "t1": 30}
    assert autopost.rule_problems(c, cap, (), "")
    assert autopost.rule_problems(c, cap, (), "lacy - All Videos sorted by Date live") == []
    # a name that's neither said nor the streamer still stops it
    bad = {**cap, "title": "No Way Drake Picked That Player 😭", "main": "No way Drake picked that player 😭"}
    assert autopost.rule_problems(c, bad, (), "Lacy")


def test_old_checks_are_redone_after_the_fix(client):
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    db.update("clips", cid, autocheck=json.dumps({"ok": False, "problems": ["hook: x"], "for": autopost._cap_key(c),
                                                  "checked": time.time()}))
    assert autopost.check_of(db.get_clip(cid)) is None


def test_title_case_post_title_passes_the_rules(client):
    """After post titles arrived (Dec 20) every clip with one was skipped: the title is a separate line in Title Case,
    so words like "Told" and "Haircut" looked like names that aren't in the transcript."""
    text = ("oh my god I gotta get a haircut, I'm getting a haircut on stream tonight chat, I'm looking rough king")
    cap = {"title": "No Way Kai Said He'd Get A Haircut 😭", "main": "No way Kai said he'd get a haircut 😭",
           "post_title": "Kai Told Chat He's Getting A Haircut For The Stream 😭", "tags": CAP["tags"], "writer": "ai"}
    c = {"transcript": text, "t0": 0, "t1": 30}
    assert autopost.rule_problems(c, cap, (), "Kai Cenat Kai") == []
    # numbers and serious claims that aren't in the clip still stop it
    assert autopost.rule_problems(c, {**cap, "post_title": "Kai Paid 5000 For A Haircut 😭"}, (), "Kai Cenat Kai")


def test_judge_is_told_who_the_streamer_is(client, monkeypatch):
    seen = []
    uid, cid = _setup(client)
    ask, look = _fake_ai()

    def spy(prompt, temp):
        seen.append(prompt)
        return ask(prompt, temp)
    monkeypatch.setattr(autopost, "who_for", lambda c, proj=None: "Kai Cenat is the streamer")
    autopost.run_check(db.get_clip(cid), ask=spy, look=look)
    assert seen and all("Who is in it: Kai Cenat is the streamer" in p for p in seen)


def test_signing_in_to_youtube_again_ends_the_wait(client, monkeypatch):
    import app
    import publish
    from helpers import me
    uid = me(client)
    db.set_setting(uid, "posting_stopped", str(time.time()))
    app._oauth_states["s1"] = (uid, "youtube", time.time())
    monkeypatch.setattr(publish, "finish_oauth", lambda *a: None)
    client.get("/oauth/youtube/callback?code=x&state=s1", follow_redirects=False)
    assert not autopost.youtube_stopped(db.get_settings(uid), time.time())
