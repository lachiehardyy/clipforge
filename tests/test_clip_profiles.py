"""Clip profiles: the library of 13, how each one changes the clip finder and the Viral Judge, and where they are picked."""
import copy
import json
import time

import pytest

import clip_profiles
import db
import judge
import scoring
from helpers import me

SAMPLES = {
    "gaming": "Okay last one alive. Bro this is a one v three clutch. Headshot! Headshot! No way we won! GG!",
    "education": "Did you know that octopuses have three hearts? The reason is because their blood is copper based, which means it carries less oxygen.",
    "tutorial": "Here's how to fix it. Step one, open settings. Next, turn off the cache. Pro tip, this shortcut saves time.",
    "wholesome": "I did it mom, I graduated! I'm so proud of you, thank you so much, you deserve this. Happy tears.",
    "debates": "I disagree, that's not true. With all due respect, you're wrong. Hot take: college is overrated. How can you say that?",
    "storytelling": "So one time when I was a kid, I remember my dad took me fishing. And then out of nowhere a bear showed up. "
                    "Turns out it was our neighbour in a costume. To this day he denies it.",
    "podcast": "Here's the thing. Most people don't realise the truth is that discipline beats motivation. What do you think? "
               "That's when I realised it changed my life.",
    "challenges": "Final round, ten seconds left, if I lose I'm eliminated. Pressure! So close. Comeback! We won! The winner is me!",
    "reactions": "No way. What the. Are you serious? I'm so mad, I'm done, I quit! Bro what. I'm literally crying.",
}


def _cand(text):
    words = clip_profiles._fake_words(text)
    sents = scoring.to_sentences(words)
    return words, {"start": 0.0, "end": words[-1]["e"], "dur": words[-1]["e"], "words": words, "text": text,
                   "first": " ".join(w["w"] for w in sents[0]["words"]), "last": " ".join(w["w"] for w in sents[-1]["words"]),
                   "clean_start": True, "clean_end": True}


def test_library_has_the_13_profiles_in_order():
    lib = clip_profiles.library()
    assert [p["number"] for p in lib] == list(range(1, 14))
    assert len({p["key"] for p in lib}) == 13
    names = [p["name"] for p in lib]
    assert names[0] == "Viral Moments" and names[-1] == "Content Rewards Optimiser"
    for p in lib:
        assert abs(sum(p["judge"].values()) - 1) < 0.01 and abs(sum(p["finder"].values()) - 1) < 0.01
        assert p["summary"] and p["looks_for"] and p["icon"] and p["color"].startswith("#")
    assert lib[0]["standard"] and not any(p["standard"] for p in lib[1:])


def test_viral_moments_is_unchanged():
    """Picking Viral Moments must score exactly as ClipForge did before profiles existed."""
    text = "No way bro, that was insane! He lost 50 thousand dollars on one spin. I'm dying, chat."
    words, c0 = _cand(text)
    plain = scoring.parse_brief("")
    tl0 = scoring.build_timeline(words, None, plain["style"], t_end=c0["end"])
    scoring.score_candidate(c0, 30, None, tl0, plain)
    _, c1 = _cand(text)
    prof = clip_profiles.apply(scoring.parse_brief(""), "viral")
    tl1 = scoring.build_timeline(words, None, prof["style"], t_end=c1["end"], signals=prof["_signals"])
    scoring.score_candidate(c1, 30, None, tl1, prof)
    assert (c1["subs"], c1["total"], c1["reasons"], c1["flags"]) == (c0["subs"], c0["total"], c0["reasons"], c0["flags"])
    j0 = judge.evaluate(copy.deepcopy(c0))
    j1 = judge.evaluate(copy.deepcopy(c1), profile="viral")
    assert j1["profile"]["key"] == "viral"
    for k in ("scores", "total", "weights", "recommendation", "caption_style", "audience", "duration", "weaknesses"):
        assert j0[k] == j1[k], k


def test_viral_ai_prompt_is_the_original():
    p = clip_profiles.ai_prompt("viral", "TEXT", "")
    assert p.startswith("You are an expert TikTok / Shorts clipper who edits streamer content")
    assert "value (how entertaining the payoff is)" in p and p.endswith("TRANSCRIPT:\nTEXT")


@pytest.mark.parametrize("key", sorted(SAMPLES))
def test_each_profile_wins_its_own_kind_of_moment(key):
    res = clip_profiles.try_text(SAMPLES[key])
    by = {r["key"]: r["score"] for r in res}
    assert res[0]["key"] == key, [(r["key"], r["score"]) for r in res[:4]]
    assert by[key] > by["viral"] + 5


def test_profiles_judge_the_same_moment_differently():
    res = {r["key"]: r["score"] for r in clip_profiles.try_text(SAMPLES["gaming"])}
    assert res["gaming"] - res["education"] >= 15


def test_wholesome_penalises_mean_words():
    kind = "I did it, I graduated! Thank you so much, I'm so proud of you."
    mean = kind + " Shut up you idiot, you're trash."
    a = {r["key"]: r for r in clip_profiles.try_text(kind)}["wholesome"]
    b = {r["key"]: r for r in clip_profiles.try_text(mean)}["wholesome"]
    assert b["score"] < a["score"]
    assert any("Mean or angry" in f for f in b["flags"])


def test_trend_aware_uses_your_trends():
    text = "Bro is aura farming so hard right now. This is peak. Let him cook."
    without = {r["key"]: r["score"] for r in clip_profiles.try_text(text)}
    with_t = {r["key"]: r["score"] for r in clip_profiles.try_text(text, ["aura farming"])}
    assert with_t["trend_aware"] > without["trend_aware"]
    assert with_t["trend_aware"] - without["trend_aware"] > with_t["viral"] - without["viral"]


def test_storytelling_accepts_a_payoff_at_the_end():
    cand = {"start": 0, "end": 40, "text": "So one time I remember. And then the twist.", "peak_t": 39.5, "subs": {}}
    std = judge.detect_hook(dict(cand))
    story = judge.detect_hook(dict(cand), late_ok=True)
    assert not std["delivers"] and story["delivers"]


def test_campaign_fit_and_rewards_optimiser():
    camp = {"id": None, "name": "Energy drink", "min_len": 10, "max_len": 60, "active": 1,
            "brief": "Clip the streamer trying the energy drink and reacting to the flavour.", "restrictions": "gambling"}
    good_text = "Okay trying the energy drink now. No way, this flavour is insane! Bro I love it."
    bad_text = "Okay one more gambling spin. No way, I lost it all on the slots! Bro this is insane."
    _, good = _cand(good_text)
    _, bad = _cand(bad_text)
    for c in (good, bad):
        c["subs"] = {"hook": 70, "flow": 70, "value": 70, "trend": 60}
    fg = clip_profiles.campaign_fit(good, camp)
    fb = clip_profiles.campaign_fit(bad, camp)
    assert fg["score"] > fb["score"] and fb["broke"] and not fg["broke"]
    jg = judge.evaluate(copy.deepcopy(good), profile="rewards", campaign=camp)
    jb = judge.evaluate(copy.deepcopy(bad), profile="rewards", campaign=camp)
    assert jg["campaign_fit"]["score"] == fg["score"]
    assert jg["total"] > jb["total"]
    assert "May break a campaign restriction" in jb["weaknesses"] and jb["recommendation"] != "publish"
    # an ended campaign is not eligible
    ended = dict(camp, end_date="2020-01-01")
    je = judge.evaluate(copy.deepcopy(good), profile="rewards", campaign=ended)
    assert not je["campaign_fit"]["eligible"] and je["recommendation"] != "publish"
    # with no campaign it says so and scores like Viral Moments
    jn = judge.evaluate(copy.deepcopy(good), profile="rewards")
    assert "no campaign" in jn["explain"]["profile"] and "campaign_fit" not in jn


def test_rewards_brief_steers_the_finder():
    camp = {"name": "Energy drink", "brief": "Clip the moments with the energy drink.", "restrictions": "gambling", "min_len": 0, "max_len": 0}
    b = clip_profiles.apply(scoring.parse_brief(""), "rewards", camp)
    assert "energy" in b["want"] and "drink" in b["want"] and "gambling" in b["avoid"]
    assert "Energy drink" in b["text"]


def test_local_ai_gets_the_profile_prompt(monkeypatch):
    seen = []
    monkeypatch.setattr(scoring.localai, "ask", lambda host, model, prompt, **kw: seen.append(prompt) or
                        {"hook": 80, "flow": 80, "value": 80, "trend": 80, "title": "T", "reason": "R"})
    _, c = _cand(SAMPLES["gaming"])
    c["subs"], c["reasons"], c["total"] = {"hook": 50, "flow": 50, "value": 50, "trend": 50}, [], 50
    scoring.llm_refine([c], "builtin", "text", brief="", profile="gaming", weights=clip_profiles.get("gaming").finder)
    assert "gaming highlights editor" in seen[0] and c["llm"] and c["total"] == 65


def test_resolve_order():
    assert clip_profiles.resolve({"clip_profile": "gaming"}, {"clip_profile": "podcast"}, {"clip_profile": "rewards"}) == "gaming"
    assert clip_profiles.resolve({}, {"clip_profile": "podcast"}, {"clip_profile": "rewards"}) == "podcast"
    assert clip_profiles.resolve({}, {"clip_profile": None}, {"clip_profile": "rewards"}) == "rewards"
    assert clip_profiles.resolve({"clip_profile": "nope"}, None, None) == "auto"


# ---------------------------------------------------------------- picked per creator, per campaign and per video

def test_api_pick_per_creator_and_campaign(client):
    cr = client.post("/api/creators", json={"name": "gamer1", "platform": "twitch"}).json()
    assert cr["clip_profile"] is None
    r = client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": "gaming"})
    assert r.status_code == 200 and r.json()["clip_profile"] == "gaming"
    assert client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": "made-up"}).status_code == 400
    k = client.post("/api/campaigns", json={"name": "Pod", "clip_profile": "podcast"}).json()
    assert k["clip_profile"] == "podcast"
    assert client.post("/api/campaigns", json={"name": "Bad", "clip_profile": "x"}).status_code == 400
    lib = {p["key"]: p for p in client.get("/api/clip-profiles").json()["profiles"]}
    assert [c["name"] for c in lib["gaming"]["creators"]] == ["gamer1"]
    assert [c["name"] for c in lib["podcast"]["campaigns"]] == ["Pod"]
    # back to the default
    assert client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": ""}).json()["clip_profile"] is None


def test_api_try(client):
    r = client.post("/api/clip-profiles/try", json={"text": SAMPLES["education"]})
    assert r.status_code == 200 and r.json()["results"][0]["key"] == "education"
    assert client.post("/api/clip-profiles/try", json={"text": "hi"}).status_code == 400


def test_project_uses_creator_profile_then_video_pick(client, monkeypatch):
    import intel
    import pipeline
    import rules
    monkeypatch.setattr(scoring, "get_trends", lambda *a, **k: [])
    monkeypatch.setattr(intel, "sync_google", lambda *a, **k: None)
    uid = me(client)
    k = client.post("/api/campaigns", json={"name": "Talk", "clip_profile": "podcast"}).json()
    cr = client.post("/api/creators", json={"name": "streamer2", "platform": "kick"}).json()
    client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": "gaming", "campaign_id": k["id"]})
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, created, creator_id, campaign_id, options) VALUES(?,?,?,?,?,?,?,?,?)",
               (uid, "v", "x", "file", "done", time.time(), cr["id"], k["id"], "{}"))
    p = db.get_project(pid)
    assert rules.context_for_project(p)["clip_profile"] == "gaming"
    words = clip_profiles._fake_words(" ".join([SAMPLES["gaming"]] * 8))
    _c, _tl, brief, _lo, _hi = pipeline.score_pool(pid, words, None, {"target": 30}, {}, 0, words[-1]["e"])
    assert brief["profile_key"] == "gaming" and brief["weights"] == clip_profiles.get("gaming").finder
    # the creator without a profile falls back to the campaign's
    client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": ""})
    assert clip_profiles.for_project(db.get_project(pid)) == "podcast"
    # a pick for this one video wins
    db.update("projects", pid, options=json.dumps({"clip_profile": "education"}))
    _c, _tl, brief, _lo, _hi = pipeline.score_pool(pid, words, None, {"target": 30, "clip_profile": "education"}, {}, 0, words[-1]["e"])
    assert brief["profile_key"] == "education"


def test_clean_opts_keeps_a_valid_pick(app_module):
    assert app_module._clean_opts({"clip_profile": "tutorial"})["clip_profile"] == "tutorial"
    assert app_module._clean_opts({"clip_profile": "nope"})["clip_profile"] == ""


# ---------------------------------------------------------------- every profile runs on every clip

def test_every_moment_is_scored_by_every_profile():
    words, c = _cand(SAMPLES["gaming"])
    briefs = clip_profiles.briefs_for(scoring.parse_brief(""))
    assert "rewards" not in briefs and len(briefs) == 12            # no campaign: the Rewards Optimiser sits out
    base = scoring.build_timeline(words, None, {}, t_end=c["end"], signals=clip_profiles.ALL_SIGNALS)
    a = clip_profiles.score_everywhere([dict(c)], 30, None, base, briefs)[0]
    assert a["best_fit"] == "gaming" and a["profile_key"] == "gaming" and set(a["fits"]) == set(briefs)
    assert a["total"] == a["fits"]["gaming"]
    picked = clip_profiles.score_everywhere([dict(c)], 30, None, base, briefs, primary="education")[0]
    assert picked["profile_key"] == "education" and picked["best_fit"] == "gaming"
    assert picked["total"] == picked["fits"]["education"] < picked["fits"]["gaming"]
    with_camp = clip_profiles.briefs_for(scoring.parse_brief(""), {"name": "C", "brief": "drink"})
    assert "rewards" in with_camp


def test_derived_timeline_matches_a_full_build():
    import numpy as np
    words = clip_profiles._fake_words(" ".join(SAMPLES.values()))
    base = scoring.build_timeline(words, None, {}, t_end=words[-1]["e"] + 2, signals=clip_profiles.ALL_SIGNALS)
    for p in clip_profiles.PROFILES:
        b = clip_profiles.apply(scoring.parse_brief("funny moments"), p.key)
        full = scoring.build_timeline(words, None, b["style"], t_end=words[-1]["e"] + 2, signals=b["_signals"])
        assert np.allclose(full["heat"], scoring.derive_timeline(base, b["style"], b["_signals"])["heat"]), p.key


def test_judge_all_profiles_best_fit_or_pick():
    _, c = _cand(SAMPLES["education"])
    c["subs"] = {"hook": 60, "flow": 60, "value": 60, "trend": 40}
    j = judge.evaluate_all(dict(c))
    assert j["best_fit"] == "education" and j["profile"]["key"] == "education" and j["picked"] is None
    assert [f["score"] for f in j["fits"]] == sorted((f["score"] for f in j["fits"]), reverse=True)
    assert len(j["fits"]) == 12 and j["total"] == j["fits"][0]["score"]
    p = judge.evaluate_all(dict(c), primary="gaming")
    assert p["picked"] == "gaming" and p["profile"]["key"] == "gaming" and p["best_fit"] == "education"
    assert p["total"] == next(f["score"] for f in p["fits"] if f["key"] == "gaming")


def test_no_pick_means_best_fit_for_each_clip(client, monkeypatch):
    import intel
    import pipeline
    monkeypatch.setattr(scoring, "get_trends", lambda *a, **k: [])
    monkeypatch.setattr(intel, "sync_google", lambda *a, **k: None)
    uid = me(client)
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, created, options) VALUES(?,?,?,?,?,?,?)",
               (uid, "v", "x", "file", "done", time.time(), "{}"))
    text = " ".join([SAMPLES["gaming"]] * 6 + [SAMPLES["education"]] * 6 + [SAMPLES["storytelling"]] * 4)
    words = clip_profiles._fake_words(text)
    cands, _tl, brief, _lo, _hi = pipeline.score_pool(pid, words, None, {"target": 30}, {}, 0, words[-1]["e"])
    assert brief["profile_key"] == "auto" and cands
    assert all(len(c["fits"]) == 12 and c["profile_key"] == c["best_fit"] for c in cands)
    assert {"gaming", "education"} <= {c["best_fit"] for c in cands}


def test_old_clips_are_judged_by_every_profile(client):
    import pipeline
    from helpers import clip, project
    uid = me(client)
    pid = project(uid)
    cid = clip(pid, judge={"version": "judge-1", "total": 40, "scores": {}}, text=SAMPLES["gaming"])
    pipeline.backfill_judge()
    j = json.loads(db.q("SELECT judge FROM clips WHERE id=?", (cid,), one=True)["judge"])
    assert j["best_fit"] == "gaming" and len(j["fits"]) == 12
    lib = {p["key"]: p for p in client.get("/api/clip-profiles").json()["profiles"]}
    assert lib["gaming"]["best_fit_clips"] >= 1


def test_auto_can_be_picked_explicitly(client):
    cr = client.post("/api/creators", json={"name": "autoc", "platform": "twitch"}).json()
    assert client.patch(f"/api/creators/{cr['id']}", json={"clip_profile": "auto"}).json()["clip_profile"] == "auto"


# ---------------------------------------------------------------- your own instructions inside each clip profile

def test_notes_shape_only_their_own_profile():
    base = scoring.parse_brief("")
    note = {"instructions": "Look for speedrun world records.", "avoid": "gambling", "priorities": {"laugh": 3}}
    briefs = clip_profiles.briefs_for(base, None, {"gaming": note})
    g, e = briefs["gaming"], briefs["education"]
    assert "speedrun world records" in g["text"] and "speedrun world records" not in (e.get("text") or "")
    assert "gambling" in " ".join(g["avoid"]) and "gambling" not in " ".join(e["avoid"])
    assert g["style"].get("laugh", 1) > e["style"].get("laugh", 1)
    # no notes: the same as before notes existed
    assert clip_profiles.briefs_for(base, None, {})["gaming"] == clip_profiles.briefs_for(base, None)["gaming"]


def test_save_and_read_notes(client):
    r = client.put("/api/clip-profiles/podcast/notes", json={"instructions": "Prefer guests over the host.", "avoid": "ads",
                                                              "priorities": {"conflict": 2, "made-up": 3}})
    assert r.status_code == 200 and r.json()["priorities"] == {"conflict": 2}
    lib = {p["key"]: p for p in client.get("/api/clip-profiles").json()["profiles"]}
    assert lib["podcast"]["has_notes"] and lib["podcast"]["notes"]["instructions"] == "Prefer guests over the host."
    assert not lib["gaming"]["has_notes"]
    assert client.put("/api/clip-profiles/nope/notes", json={}).status_code == 404
    uid = me(client)
    assert clip_profiles.notes_for(uid)["podcast"]["avoid"] == "ads"


def test_old_instructions_show_up_and_move_into_a_clip_profile(client):
    p = client.post("/api/profiles", json={"name": "Gaming clutches", "instructions": "Clutch plays, headshots and wins.",
                                           "avoid": "lobby waiting", "priorities": {"react": 3}}).json()
    cr = client.post("/api/creators", json={"name": "fps1", "platform": "twitch"}).json()
    client.patch(f"/api/creators/{cr['id']}", json={"profile_id": p["id"]})
    k = client.post("/api/campaigns", json={"name": "FPS camp", "profile_id": p["id"], "clip_profile": "rewards"}).json()
    lib = client.get("/api/clip-profiles").json()
    old = next(x for x in lib["legacy"] if x["id"] == p["id"])
    assert old["suggested"] == "gaming" and old["creators"] == ["fps1"] and old["campaigns"] == ["FPS camp"]
    assert "react" in lib["priority_keys"]

    r = client.post(f"/api/profiles/{p['id']}/merge", json={"key": "gaming"}).json()
    assert r["moved"] == {"creators": 1, "campaigns": 1}
    n = r["notes"]
    assert "Clutch plays" in n["instructions"] and n["avoid"] == "lobby waiting" and n["priorities"]["react"] == 3
    assert db.q("SELECT 1 FROM profiles WHERE id=?", (p["id"],)) == []
    c = db.q("SELECT profile_id, clip_profile FROM creators WHERE id=?", (cr["id"],), one=True)
    assert c["profile_id"] is None and not c["clip_profile"]           # still every profile (auto)
    kc = db.q("SELECT profile_id, clip_profile FROM campaigns WHERE id=?", (k["id"],), one=True)
    assert kc["profile_id"] is None and kc["clip_profile"] == "rewards"  # its own pick is kept
    assert not any(x["id"] == p["id"] for x in client.get("/api/clip-profiles").json()["legacy"])
    # moving the same text twice does not duplicate it
    p2 = client.post("/api/profiles", json={"name": "again", "instructions": "Clutch plays, headshots and wins."}).json()
    n2 = client.post(f"/api/profiles/{p2['id']}/merge", json={"key": "gaming"}).json()["notes"]
    assert n2["instructions"].count("Clutch plays") == 1
    assert client.post(f"/api/profiles/{p2['id']}/merge", json={"key": "gaming"}).status_code == 404
    p3 = client.post("/api/profiles", json={"name": "x"}).json()
    assert client.post(f"/api/profiles/{p3['id']}/merge", json={"key": "bad"}).status_code == 400


def test_scoring_uses_your_notes(client, monkeypatch):
    import intel
    import pipeline
    monkeypatch.setattr(scoring, "get_trends", lambda *a, **k: [])
    monkeypatch.setattr(intel, "sync_google", lambda *a, **k: None)
    uid = me(client)
    client.put("/api/clip-profiles/gaming/notes", json={"instructions": "Look for speedrun world records."})
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, created, options) VALUES(?,?,?,?,?,?,?)",
               (uid, "v", "x", "file", "done", time.time(), "{}"))
    words = clip_profiles._fake_words(" ".join([SAMPLES["gaming"]] * 6))
    _c, _tl, brief, _lo, _hi = pipeline.score_pool(pid, words, None, {"target": 30}, {}, 0, words[-1]["e"])
    assert "speedrun world records" in brief["_by_profile"]["gaming"]["text"]
    assert "speedrun world records" not in (brief["_by_profile"]["education"].get("text") or "")


def test_migration_8_creates_the_notes_table():
    import schema
    assert any(m[0] == 8 for m in schema.MIGRATIONS)
    assert db.q("SELECT name FROM sqlite_master WHERE name='clip_profile_notes'")
