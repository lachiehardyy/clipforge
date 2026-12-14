"""Social Intelligence: humour types, dated trends, recorded performance, and the learned ranker."""
import json
import random
import time

import db
import intel
from helpers import clip, judge_of, me, project


def test_humour_categories():
    keys = [h["key"] for h in intel.humour("Bro what is happening, no way! That was so clutch, let's go")]
    assert "reaction" in keys and "flex" in keys and "chaos" in keys
    assert intel.humour("the weather is mild today") == []


def test_trends_have_source_and_expiry(client, app_module):
    r = client.post("/api/trends", json={"term": "Skibidi", "category": "slang", "days": 3})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["source"] == "manual" and t["state"] == "active" and t["expires"] > time.time() + 2 * 86400
    assert client.post("/api/trends", json={"term": "x"}).status_code == 400
    uid = me(client)
    assert "skibidi" in intel.active_terms(uid)
    assert "skibidi" not in intel.active_terms(uid, now=time.time() + 4 * 86400)       # expired = no longer counts
    (app_module.DATA / "trends_cache.json").write_text(json.dumps({"geo": "AU", "t": time.time(), "terms": ["big footy final"]}))
    assert intel.sync_google(uid, app_module.DATA, "AU") == 1
    rows = {x["term"]: x for x in client.get("/api/trends").json()}
    assert rows["big footy final"]["source"] == "google_trends" and "Google Trends" in rows["big footy final"]["evidence"]


def test_performance_records_validate(client):
    uid = me(client)
    cid = clip(project(uid), judge_of(70, 60, 50, 40))
    assert client.post(f"/api/clips/{cid}/performance", json={}).status_code == 400
    assert client.post(f"/api/clips/{cid}/performance", json={"views": -5}).status_code == 400
    assert client.post(f"/api/clips/{cid}/performance", json={"watch_pct": 140}).status_code == 400
    r = client.post(f"/api/clips/{cid}/performance", json={"platform": "tiktok", "views": "1200", "likes": 80, "earnings": 2.5})
    assert r.status_code == 200, r.text
    assert r.json()["judge_total"] == judge_of(70, 60, 50, 40)["total"]
    ov = client.get("/api/overview").json()
    assert ov["views"] == 1200 and ov["earnings"] == 2.5


def test_ranker_needs_enough_outcomes_and_keeps_versions(client):
    uid = me(client)
    pid = project(uid)
    rnd = random.Random(1)
    out = client.post("/api/intel/train").json()
    assert out["trained"] is False and out["needed"] == 30
    for i in range(48):           # this person approves strong hooks and ignores trend fit
        h, t = rnd.randint(20, 95), rnd.randint(20, 95)
        cid = clip(pid, judge_of(h, 50, 50, t))
        verdict = "approved" if h > 58 else "rejected"
        db.x("INSERT INTO feedback(user_id, clip_id, verdict, created) VALUES(?,?,?,?)", (uid, cid, verdict, time.time()))
        db.update("clips", cid, decision=verdict)
    out = client.post("/api/intel/train").json()
    assert out["trained"] is True, out
    assert out["weights"]["hook"] > out["weights"]["trend"]
    s = client.get("/api/intel").json()
    assert s["versions"] and s["versions"][0]["name"] == out["name"]
    assert s["outcomes"] == 48
    if out["active"]:
        assert intel.active_weights(uid)[1] == out["name"]
    assert client.post("/api/score_versions/0/activate").status_code == 200
    assert intel.active_weights(uid)[1] == "judge-1"
