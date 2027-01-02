"""Every post follows the community guidelines of YouTube and TikTok, on every way of posting."""
import json
import re
import subprocess
import time

import pytest

import autopost
import bufferpost
import censor
import db
import engine
import gambling
import guidelines
import handpost
import localai
import pipeline
import postplan
import publish
import publishing
import schema
import triage
from helpers import clip, me, project
from test_autopost import TEXT, _setup
from test_gambling import _looked, _says


def _w(*ws):
    return [{"w": w, "s": float(i), "e": i + 0.5} for i, w in enumerate(ws)]


def _answers(rule, right=True):
    return lambda p: {"right": right} if "Someone reported" in p else {k: k == rule for k in guidelines.RULES}


# ---------------------------------------------------------------- the sound

def test_slurs_are_muted_and_a_single_curse_word_isnt():
    assert censor.mute(_w("ban", "that", "nigga,", "bro")) == [(1.88, 2.62)]
    assert censor.mute(_w("what", "the", "fuck", "shit", "assist", "snigger")) == []
    assert len(censor.mute(_w("fuck", "this", "fucking", "shit", "motherfucker"))) == 3
    close = [{"w": "nigga", "s": 1.0, "e": 1.3}, {"w": "nigga", "s": 1.4, "e": 1.7}]
    assert len(censor.mute(close)) == 1


def _loud(path, a, b):
    r = subprocess.run([engine.ffmpeg(), "-ss", str(a), "-t", str(b - a), "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    return float(re.search(r"max_volume: (\S+) dB", r).group(1))


@pytest.fixture(scope="module")
def tone(tmp_path_factory):
    f = tmp_path_factory.mktemp("tone") / "in.mp4"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x568:r=15:d=9", "-f", "lavfi", "-i",
                    "sine=f=440:d=9", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(f)], check=True)
    return f


@pytest.mark.parametrize("cuts", [False, True])
def test_the_rendered_clip_is_silent_there_and_only_there(tone, tmp_path, monkeypatch, cuts):
    if cuts:                                  # jump cuts move everything after them forward by 2 seconds
        monkeypatch.setattr(engine, "dead_air_plan", lambda *a, **k: [(0.8, 2.0), (4.0, 7.5)])
    out = tmp_path / "o.mp4"
    engine.render_clip(tone, 1.0, 7.0, [{"w": "hey", "s": 1.2, "e": 1.5}, {"w": "nigga", "s": 5.0, "e": 5.5}], out, captions=False,
                       dead_air=cuts)
    at = 5.0 - 0.8 - (2.0 if cuts else 0)
    assert _loud(out, at + 0.05, at + 0.45) < -60
    assert _loud(out, at - 0.8, at - 0.3) > -30 and _loud(out, at + 0.8, at + 1.3) > -30


def test_a_finished_clip_is_muted_without_rendering_it_again(client, tone):
    uid, cid = _setup(client)
    db.update("clips", cid, file=f"projects/x/{cid}-own.mp4")          # (the other tests share clip.mp4)
    c = db.get_clip(cid)
    f = pipeline.DATA / c["file"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(tone.read_bytes())
    _says(c["project_id"], (c["t0"] + 3.8, "nigga"))
    db.update("clips", cid, uncensored=3)
    assert cid not in [x["id"] for x in autopost.candidates(uid)]
    assert "still be heard" in guidelines.refusal(db.get_clip(cid))
    assert pipeline.censor_waiting() == [] and db.get_clip(cid)["uncensored"] is None
    assert _loud(f, 4.05, 4.15) < -60 < _loud(f, 5, 6)
    assert guidelines.refusal(db.get_clip(cid)) is None


def test_a_slur_that_cant_be_muted_is_never_posted_even_by_hand(client):
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    _says(c["project_id"], (c["t0"] + 3, "nigga"))
    db.update("clips", cid, uncensored=3, jumpcut=json.dumps({"cuts": 4}))
    pipeline.censor_waiting()
    assert db.get_clip(cid)["uncensored"] == 2
    with pytest.raises(ValueError, match="slur"):
        publishing.start(uid, db.get_clip(cid), "youtube", {"title": "x"}, how="manual")


def test_the_update_looks_at_every_clip_that_has_a_video(client):
    uid, cid = _setup(client)
    schema._m36_guidelines()
    assert db.get_clip(cid)["uncensored"] == 3


def test_going_back_to_a_version_from_before_slurs_were_muted_checks_it_again(client, monkeypatch):
    uid, cid = _setup(client)
    db.update("clips", cid, file=f"projects/x/{cid}-own.mp4")          # (the other tests share clip.mp4)
    c = db.get_clip(cid)
    f = pipeline.DATA / c["file"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    old = {**pipeline._settings_of(c)}
    old.pop("muted")
    seen = []
    monkeypatch.setattr(pipeline, "_censor_clip", lambda c, remake: seen.append(c["uncensored"]))
    for s in (old, pipeline._settings_of(c)):
        v = db.x("INSERT INTO clip_versions(clip_id, version, file, settings, created) VALUES(?,?,?,?,?)", (cid, 1, c["file"], json.dumps(s), 1))
        pipeline.revert_clip(cid, v)
    assert seen == [3]


# ---------------------------------------------------------------- the words and the AI

def test_words_against_the_rules(client):
    pid = project(me(client))
    for said, bad in (("go kill yourself bro", True), ("kys", True), ("I will kill you in this game", False), (TEXT, False)):
        assert bool(guidelines.reason(db.get_clip(clip(pid, text=said)))) is bad, said


def test_the_ai_has_to_say_it_twice(client):
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    assert guidelines.look(c, ask=_answers("none"))["ok"] is True
    assert guidelines.look(c, ask=_answers("threat", right=False))["ok"] is True
    assert guidelines.reason(db.get_clip(cid)) is None
    guidelines.look(c, ask=_answers("threat"))
    assert "threatens" in guidelines.reason(db.get_clip(cid))
    assert triage.verdict(db.get_clip(cid), autopost.settings(uid))[0] == "remove"
    db.update("clips", cid, transcript="something else")          # changed since: that answer doesn't count any more
    assert guidelines.seen(db.get_clip(cid)) is None

    with pytest.raises(RuntimeError):
        guidelines.judge(db.get_clip(cid), lambda p: {})

    def down(p):
        raise TimeoutError
    assert guidelines.look(db.get_clip(cid), ask=down)["ok"] is False and guidelines.reason(db.get_clip(cid)) is None


def test_sexual_talk_about_a_minor_needs_an_age_not_a_second_opinion(client):
    pid = project(me(client))
    for said, rule in (("She's fifteen but bro look at that body", "minor"), ("She's twenty five, look at that body", None)):
        assert guidelines.judge(db.get_clip(clip(pid, text=said)), _answers("minor", right=False)) == rule, said


def test_automatic_posts_wait_for_the_ai(client, monkeypatch):
    uid, cid = _setup(client)
    _looked(cid, False)
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("h", kind))
    started = []
    monkeypatch.setattr(guidelines, "_look_bg", lambda i, st: (started.append(i), gambling._busy.clear()))
    assert guidelines.may_post(db.get_clip(cid), {}) is False
    time.sleep(.2)
    assert started == [cid]
    guidelines.look(db.get_clip(cid), ask=_answers("none"))
    assert guidelines.may_post(db.get_clip(cid), {}) is True
    guidelines.look(db.get_clip(cid), ask=_answers("hate"))
    assert guidelines.state(db.get_clip(cid), {})[0] == "block"


def test_no_way_of_posting_gets_past_it(client, monkeypatch):
    uid, cid = _setup(client)
    monkeypatch.setattr(publishing, "_launch", lambda *a: pytest.fail("uploaded"))
    guidelines.look(db.get_clip(cid), ask=_answers("sexual"))
    c = db.get_clip(cid)
    assert cid not in [x["id"] for x in autopost.candidates(uid)]
    assert "guidelines" in postplan._why_not(uid, c)
    for how in ("manual", "auto", "auto_top", "auto_tt", "scheduled"):
        for plat in ("youtube", "tiktok"):
            with pytest.raises(ValueError, match="community guidelines"):
                publishing.start(uid, c, plat, {"title": "x"}, how=how)
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, next_try, mode) VALUES(?,?,'youtube','retrying',?,1,'manual')",
               (cid, uid, time.time()))
    publishing.retry_sweep()
    assert db.q("SELECT status FROM publishes WHERE id=?", (jid,), one=True)["status"] == "error"


# ---------------------------------------------------------------- paid clips

@pytest.mark.parametrize("paid", [True, False])
def test_paid_clips_are_labelled_on_youtube(tmp_path, monkeypatch, paid):
    f = tmp_path / "c.mp4"
    f.write_bytes(b"x")
    sent = {}

    class R:
        ok, status_code, headers = True, 200, {"Location": "http://up"}
        json = staticmethod(lambda: {"id": "abc"})
    monkeypatch.setattr(publish.requests, "post", lambda url, **k: sent.update(k) or R)
    monkeypatch.setattr(publish.requests, "put", lambda *a, **k: R)
    publish.youtube_upload("t", str(f), "x", "y", "public", paid=paid)
    assert ("paidProductPlacementDetails" in sent["params"]["part"]) is paid
    assert sent["json"].get("paidProductPlacementDetails") == ({"hasPaidProductPlacement": True} if paid else None)


# ---------------------------------------------------------------- posting by hand (Instagram)

def _on_youtube(uid, cid):
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, url) VALUES(?,?,'youtube','done',?,'auto','https://youtu.be/x')",
         (cid, uid, time.time()))


def _campaign(monkeypatch, **camp):
    import rules
    ctx = {"campaign": camp and {"name": "TJR", "attribution": "", **camp}}
    monkeypatch.setattr(rules, "context_for_project", lambda p, *a, **k: ctx)


TAGS = ["#gaming", "#trending", "#trend", "#fyp", "#foryoupage", "#viral", "#shorts", "#ytshorts", "#youtubeshorts"]


def test_captions_by_hand_fit_tiktok_and_instagram(client, monkeypatch):
    uid = me(client)
    cid = clip(project(uid), cap={"main": "He did NOT see that", "title": "t", "tags": TAGS})
    _on_youtube(uid, cid)
    _campaign(monkeypatch, hashtags="#TJR #tjrclips", tag_tiktok="@tjr")
    p = handpost.items(uid)[0]["platforms"]
    for k in ("tiktok", "instagram"):
        tags = re.findall(r"#\w+", p[k]["caption"])
        assert len(tags) == 5 and {"#tjr", "#tjrclips", "#gaming"} <= {t.lower() for t in tags}, p[k]
        assert not any("shorts" in t for t in tags) and p[k]["caption"].startswith("He did NOT see that")
    assert "that @tjr\n" in p["tiktok"]["caption"] and "@tjr" not in p["instagram"]["caption"]
    assert "paid partnership" in p["instagram"]["paid"] and "Branded content" in p["tiktok"]["paid"]


def test_a_clip_without_a_campaign_isnt_called_paid_and_never_gets_shorts_tags_on_instagram(client, monkeypatch):
    uid = me(client)
    cid = clip(project(uid), cap={"main": "Wild", "title": "t", "tags": ["#shorts", "#gaming"]})
    _on_youtube(uid, cid)
    _campaign(monkeypatch)
    p = handpost.items(uid)[0]["platforms"]["instagram"]
    assert p["paid"] is None and p["caption"] == "Wild\n\n#gaming"


def test_a_campaign_that_doesnt_want_instagram_isnt_offered_there(client, monkeypatch):
    uid = me(client)
    cid = clip(project(uid), cap={"main": "Wild", "title": "t", "tags": []})
    _on_youtube(uid, cid)
    _campaign(monkeypatch, hashtags="", platforms="youtube, tiktok")
    assert list(handpost.items(uid)[0]["platforms"]) == ["tiktok"]


def test_a_clip_with_a_slur_still_in_its_sound_cant_be_downloaded_to_post(client):
    uid, cid = _setup(client)
    c = db.get_clip(cid)
    _on_youtube(uid, cid)
    assert cid in [i["clip_id"] for i in handpost.items(uid)]
    _says(c["project_id"], (c["t0"] + 3, "nigga"))
    db.update("clips", cid, uncensored=3)
    assert cid not in [i["clip_id"] for i in handpost.items(uid)]
