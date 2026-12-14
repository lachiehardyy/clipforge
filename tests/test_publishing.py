"""Publishing jobs: modes, approval in manual review, duplicates, retries, and automation gates."""
import time

import requests

import db
import publish
import publishing
from helpers import clip, judge_of, me, project


def _connect(uid, plat="youtube"):
    db.save_connection(uid, plat, "tok", "refresh", time.time() + 3600, "Me")


def test_modes_approval_duplicates_and_instagram(client, monkeypatch):
    launched = []
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a))
    uid = me(client)
    _connect(uid)
    cid = clip(project(uid), judge_of(80, 80, 80, 80))
    body = {"platforms": ["youtube"], "rights": True, "title": "t"}
    r = client.post(f"/api/clips/{cid}/publish", json=body)
    assert r.status_code == 400 and "Approve" in r.json()["detail"]
    r = client.post(f"/api/clips/{cid}/publish", json={**body, "approve": True})
    assert r.status_code == 200, r.text
    assert db.get_clip(cid)["decision"] == "approved" and len(launched) == 1
    r = client.post(f"/api/clips/{cid}/publish", json=body)
    assert r.status_code == 409          # already being posted
    assert client.post(f"/api/clips/{cid}/publish", json={**body, "repost": True}).status_code == 200
    r = client.post(f"/api/clips/{cid}/publish", json={**body, "platforms": ["instagram"]})
    assert r.status_code == 400 and "Instagram" in r.json()["detail"]
    assert client.post(f"/api/clips/{cid}/manual-publish", json={"platform": "instagram", "url": "https://instagram.com/p/x"}).status_code == 200
    client.put("/api/settings", json={"publish_mode": "full_manual"})
    r = client.post(f"/api/clips/{cid}/publish", json={**body, "repost": True})
    assert r.status_code == 400 and "full manual" in r.json()["detail"]
    client.put("/api/settings", json={"publish_mode": "manual_review"})


def test_network_failure_before_upload_is_retried_but_not_during(client, monkeypatch, tmp_path):
    uid = me(client)
    cid = clip(project(uid))
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, attempts, max_attempts) VALUES(?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "queued", time.time(), 0, 3))

    def no_net(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(publish, "fresh_token", no_net)
    publish.run_publish(jid, uid, "youtube", str(tmp_path / "x.mp4"), {})
    j = db.q("SELECT * FROM publishes WHERE id=?", (jid,), one=True)
    assert j["status"] == "retrying" and j["next_try"] > time.time() and j["attempts"] == 1
    relaunch = []
    monkeypatch.setattr(publishing, "_launch", lambda *a: relaunch.append(a))
    publishing.retry_sweep(now=j["next_try"] + 1)
    assert relaunch and db.q("SELECT status FROM publishes WHERE id=?", (jid,), one=True)["status"] == "queued"

    monkeypatch.setattr(publish, "fresh_token", lambda *a: "tok")
    monkeypatch.setattr(publish, "youtube_upload", no_net)
    publish.run_publish(jid, uid, "youtube", str(tmp_path / "x.mp4"), {})
    j = db.q("SELECT * FROM publishes WHERE id=?", (jid,), one=True)
    assert j["status"] == "error" and "may or may not" in j["message"]          # never auto-retried: could duplicate


def test_automation_is_off_and_gated(client):
    uid = me(client)
    camp = client.post("/api/campaigns", json={"name": "Auto"}).json()
    db.update("campaigns", camp["id"], auto_publish_ok=1, joined=1)
    clip(project(uid, campaign_id=camp["id"]), judge_of(95, 95, 95, 95, rec="publish"), qc={"ok": True, "checks": []})
    st = client.get("/api/publishing").json()
    assert st["mode"] == "manual_review" and not all(g["ok"] for g in st["gates"])
    assert st["would_post"] == []
    client.put("/api/settings", json={"publish_mode": "campaign_auto"})
    st = client.get("/api/publishing").json()
    gate = {g["label"]: g for g in st["gates"]}
    assert gate["Campaign automation switched on"]["ok"]
    assert not gate["Learned ranker trained on enough of your decisions"]["ok"] and st["would_post"] == []
    insta = next(p for p in st["platforms"] if p["key"] == "instagram")
    assert insta["upload"] is False and "official API" in insta["note"]
    # every gate passes: a learned ranker from 30+ decisions, a connected account, a joined campaign marked OK
    db.x("INSERT INTO score_versions(user_id, name, kind, weights, trained_on, metrics, active, created) VALUES(?,?,?,?,?,?,?,?)",
         (uid, "learned-1", "ranker", '{"hook":0.4,"engagement":0.25,"viral":0.2,"trend":0.15}', 31, "{}", 1, time.time()))
    _connect(uid, "tiktok")
    st = client.get("/api/publishing").json()
    assert all(g["ok"] for g in st["gates"]) and [w["platform"] for w in st["would_post"]] == ["tiktok"]
    db.update("campaigns", camp["id"], joined=0)          # not joined (by you, on the campaign site) = never auto-posts
    assert client.get("/api/publishing").json()["would_post"] == []
    client.put("/api/settings", json={"publish_mode": "manual_review"})
