"""Curse words are starred out in everything that is shown or posted, on every way of posting."""
import json
import time

import pytest

import censor
from test_autopost import _setup


@pytest.mark.parametrize("raw,want", [
    ("No Way Jason Said Ban That Nigga 😭", "No Way Jason Said Ban That Ni*** 😭"), ("Holy Fuck, This Just Jumped!", "Holy Fu**, This Just Jumped!"),
    ("what the FUCKING motherfucker", "what the FU***** motherfu****"), ("bullshit, dumbass and that bitch's bag", "bullsh**, dumba** and that bi***'s bag"),
    ("He called him a fag 💀", "He called him a f** 💀"), ("Wild one #fuck #fyp", "Wild one #fyp"), ("n*ggas sh1t", "n***** sh**")])
def test_words_are_starred(raw, want):
    assert censor.text(raw) == want and censor.found(raw)
    assert censor.text(want) == want and not censor.found(want)       # doing it twice changes nothing


@pytest.mark.parametrize("line", [
    "Nigeria won it all, the snigger of the night", "First class assist to pass the glass", "A cocktail for Hancock's peacock", "The Maine coon took over",
    "Shiitake document, cucumber, circumstances", "New shoes from Phoenix 😳", "Dickens in Scunthorpe", "2 * 3 ** 4", "Kai lost his niece's bag #fyp #viral"])
def test_ordinary_words_stay(line):
    assert censor.text(line) == line and not censor.found(line)


def test_hooks_come_out_starred_and_still_pass_the_name_check(monkeypatch):
    import captions
    import localai
    said = "yo ban that nigga right now, he keeps sending these unfunny links, what the fuck man"
    monkeypatch.setattr(localai, "ask", lambda *a, **k: {
        "options": [{"text": "Bro said ban that nigga over unfunny links 😭", "kind": "funny"}], "best": 1, "top3": [1],
        "post_title": "Bro said ban that nigga over unfunny links 😭", "what_happens": "x"})
    cap = captions.generate(said, host="h", model="text")
    assert cap["writer"] == "ai" and "Ni***" in cap["title"] and "Ni***" in cap["post_title"]
    assert not censor.found(json.dumps(cap))
    names = captions.untitle(cap["title"], cap["main"], said)
    assert captions._hook_problem(names, said) == ""
    assert not censor.found(captions.clean({"main": "fuck", "title": "This shit is wild", "tags": ["#fuck", "#fyp"]})["title"])
    assert captions.clean({"main": "x", "tags": ["#fuck", "#fyp"]})["tags"] == ["#fyp"]


def test_the_video_shows_starred_words(monkeypatch):
    import engine
    got = {}
    monkeypatch.setattr(engine, "_render_clip", lambda v, a, b, words, out, **k: got.update(words=words, cards=k["cards"]))
    engine.render_clip("v", 0, 1, [{"w": "Fuck,", "s": 0, "e": .5}, {"w": "night", "s": .5, "e": 1}], "o", cards=[{"text": "This nigga 😭", "start": 0, "end": 1}])
    assert [w["w"] for w in got["words"]] == ["Fu**,", "night"] and got["words"][0]["e"] == .5
    assert got["cards"][0]["text"] == "This ni*** 😭"


def test_every_post_is_starred_also_by_hand_and_on_a_retry(client, monkeypatch):
    import db
    import publishing
    uid, cid = _setup(client)
    sent = []
    monkeypatch.setattr(publishing, "_run", lambda jid, u, plat, path, opts: sent.append(opts))
    body = {"title": "This nigga 😭", "description": "What the fuck\n\n#shit #fyp"}
    for how in ("manual", "auto", "scheduled"):
        publishing.start(uid, db.get_clip(cid), "youtube", {**body, "repost": True}, how=how)
    j = db.q("SELECT * FROM publishes ORDER BY id DESC LIMIT 1", one=True)
    db.update("publishes", j["id"], status="error", opts=json.dumps(body))           # a post made before this update
    publishing.retry_now(db.q("SELECT * FROM publishes WHERE id=?", (j["id"],), one=True))
    time.sleep(.3)
    assert len(sent) == 4 and all(o["title"] == "This ni*** 😭" and o["description"] == "What the fu**\n\n#fyp" for o in sent)


def test_older_clips_wait_until_their_video_is_made_again(client, monkeypatch):
    import autopost
    import db
    import pipeline
    import publishing
    uid, cid = _setup(client)
    cap = {**json.loads(db.get_clip(cid)["cap"]), "title": "This Nigga Thought Bro Was Getting Robbed 😭"}
    db.update("clips", cid, uncensored=1, cap=json.dumps(cap), cards=json.dumps([{"text": cap["title"], "start": 0, "end": 3}]))
    assert cid not in [c["id"] for c in autopost.candidates(uid)]
    with pytest.raises(ValueError, match="curse word"):
        publishing.start(uid, db.get_clip(cid), "youtube", {"title": "x"}, how="auto")
    line = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, **k: line.append((fn, a)))
    monkeypatch.setattr(pipeline, "_can_remake", lambda p: True)
    db.update("projects", db.get_clip(cid)["project_id"], status="done")
    assert cid in pipeline.censor_waiting() and line == [(pipeline._render_censored, (cid,))]
    c = db.get_clip(cid)
    assert c["status"] == "queued" and c["uncensored"] == 1 and "Ni***" in c["cards"] and "Ni***" in c["cap"]
    # the recording is gone: it is never posted by itself
    monkeypatch.setattr(pipeline, "render_clip_row", lambda i: db.update("clips", i, status="ready"))
    pipeline._render_censored(cid)
    assert db.get_clip(cid)["uncensored"] == 2 and cid not in [c["id"] for c in autopost.candidates(uid)]


def test_a_clean_older_clip_can_post_at_once(client):
    import autopost
    import db
    import pipeline
    uid, cid = _setup(client)
    db.update("clips", cid, uncensored=1)
    assert pipeline.censor_waiting() == [] and db.get_clip(cid)["uncensored"] is None
    assert cid in [c["id"] for c in autopost.candidates(uid)]


def test_campaign_posting_skips_a_clip_whose_hook_failed_the_check(client, monkeypatch):
    import autopost
    import db
    import publishing
    uid, cid = _setup(client)
    pid = db.get_clip(cid)["project_id"]
    k = db.x("INSERT INTO campaigns(user_id, name, active, joined, auto_publish_ok, created) VALUES(?,?,1,1,1,?)", (uid, "c", time.time()))
    db.update("projects", pid, campaign_id=k)
    db.update("clips", cid, judge=json.dumps({"recommendation": "publish", "total": 95}), qc=json.dumps({"ok": True}), qa="pass")
    monkeypatch.setattr(publishing, "auto_gates", lambda *a: [])
    monkeypatch.setattr("rules.platform_allowed", lambda *a: (True, ""))
    monkeypatch.setattr("permissions.check", lambda *a, **k: (True, ""))
    ids = lambda: [c["id"] for c, _ in publishing.auto_candidates(uid)]
    client.put("/api/settings", json={"top_auto": "0"})          # (on, YouTube gets it from autopost.py)
    assert cid in ids()
    db.update("clips", cid, autocheck=json.dumps({"ok": False, "problems": ["the AI also liked a made-up hook"], "for": autopost._cap_key(db.get_clip(cid)),
                                                 "v": autopost.CHECK_V}))
    assert cid not in ids()
