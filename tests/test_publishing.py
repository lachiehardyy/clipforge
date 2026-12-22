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


def _all_gates_pass(client, uid, n_clips=3):
    camp = client.post("/api/campaigns", json={"name": "Auto"}).json()
    db.update("campaigns", camp["id"], auto_publish_ok=1, joined=1)
    pid = project(uid, campaign_id=camp["id"])
    ids = [clip(pid, judge_of(90 + i, 90, 90, 90, rec="publish"), qc={"ok": True, "checks": []}) for i in range(n_clips)]
    db.x("INSERT INTO score_versions(user_id, name, kind, weights, trained_on, metrics, active, created) VALUES(?,?,?,?,?,?,?,?)",
         (uid, "learned-1", "ranker", '{"hook":0.4,"engagement":0.25,"viral":0.2,"trend":0.15}', 31, "{}", 1, time.time()))
    _connect(uid, "youtube")
    _connect(uid, "tiktok")
    client.put("/api/settings", json={"publish_mode": "campaign_auto"})
    return ids


def _at(hour, minute=0):
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute, 0, 0, 0, -1))


def test_daily_target_spreads_posts_across_the_day(client, monkeypatch):
    launched = []
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a))
    uid = me(client)
    others = [u["id"] for u in db.q("SELECT id FROM users WHERE id<>?", (uid,))]
    for o in others:                                    # only this test's user automates
        db.set_setting(o, "publish_mode", "manual_review")
    ids = _all_gates_pass(client, uid, n_clips=3)
    client.put("/api/settings", json={"daily_posts": "10", "post_from": "8", "post_until": "18"})
    st = db.get_settings(uid)
    assert publishing.daily_target(st) == 10 and len(publishing.slots(st)) == 10
    assert publishing.slots(st)[1] - publishing.slots(st)[0] == 3600          # 10 h / 10 posts = one an hour
    publishing.auto_sweep(now=_at(7, 30))               # before the window: nothing
    assert launched == []
    publishing.auto_sweep(now=_at(8, 1))                # first slot: best clip, to both platforms
    assert sorted(a[2] for a in launched) == ["tiktok", "youtube"] and {a[3]["id"] for a in launched} == {ids[-1]}
    db.x("UPDATE publishes SET created=? WHERE user_id=? AND mode='auto'", (_at(8, 1), uid))   # as if posted at 8:01
    assert publishing.posted_today(uid, now=_at(8, 2)) == 1
    publishing.auto_sweep(now=_at(8, 30))               # next slot is 9:00
    assert len(launched) == 2
    publishing.auto_sweep(now=_at(9, 0))
    assert len(launched) == 4 and launched[-1][3]["id"] == ids[1]
    sch = client.get("/api/publishing").json()["schedule"]
    assert sch["target"] == 10 and sch["posted_today"] == 2 and sch["ready_now"] == 1 and "fewer than 10" in sch["note"]
    client.put("/api/settings", json={"publish_mode": "manual_review"})


def test_phone_alert_after_automatic_post(client, monkeypatch):
    import alerts
    sent = []
    monkeypatch.setattr(alerts.requests, "post", lambda url, json=None, timeout=None: sent.append((url, json)) or type("R", (), {"status_code": 200, "text": ""})())
    monkeypatch.setattr(alerts, "_spawn", lambda fn: fn())
    uid = me(client)
    a = client.get("/api/alerts").json()
    assert a["topic"].startswith("clipforge-") and len(a["topic"]) == 29 and not a["enabled"]
    assert client.post("/api/alerts/test").status_code == 200 and sent[-1][1]["topic"] == a["topic"]
    cid = clip(project(uid))
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, url, message) VALUES(?,?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "done", time.time(), "auto", "https://youtu.be/abc", "Uploaded to YouTube (public)"))
    n = len(sent)
    alerts.auto_post_result(jid)                        # alerts off: in-app note only
    assert len(sent) == n
    client.put("/api/settings", json={"phone_alerts": "1"})
    alerts.auto_post_result(jid)
    assert sent[-1][1]["title"] == "Posted to YouTube" and sent[-1][1]["click"] == "https://youtu.be/abc"
    db.update("publishes", jid, status="error", message="quota")
    n = len(sent)
    alerts.auto_post_result(jid)                        # a failure stays in the app...
    assert len(sent) == n
    client.put("/api/settings", json={"phone_alerts_all": "1"})
    alerts.auto_post_result(jid)                        # ...unless you asked for everything
    client.put("/api/settings", json={"phone_alerts_all": "0"})
    assert "failed" in sent[-1][1]["title"] and sent[-1][1]["priority"] == 4
    manual = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
                  (cid, uid, "tiktok", "done", time.time(), "manual"))
    n = len(sent)
    alerts.auto_post_result(manual)                     # posts you made yourself don't buzz your phone
    assert len(sent) == n
    old = a["topic"]
    assert client.post("/api/alerts/new-topic").json()["topic"] != old


def test_bark_iphone_alerts(client, monkeypatch):
    import alerts
    sent = []

    class R:
        status_code = 200
        text = '{"code":200,"message":"success"}'

        def json(self):
            return {"code": 200}
    monkeypatch.setattr(alerts.requests, "post", lambda url, json=None, timeout=None: sent.append((url, json)) or R())
    monkeypatch.setattr(alerts, "_spawn", lambda fn: fn())
    uid = me(client)
    assert client.post("/api/alerts/bark", json={"url": "hello"}).status_code == 400
    r = client.post("/api/alerts/bark", json={"url": "Copied: https://api.day.app/AbCdEf12345XyZ/This%20is%20a%20test"})
    assert r.status_code == 200 and r.json()["app"] == "bark" and r.json()["enabled"] and not r.json()["all"]
    assert sent[-1][0] == "https://api.day.app/push" and sent[-1][1]["device_key"] == "AbCdEf12345XyZ"
    import monitor
    n = len(sent)
    monitor.notify(uid, "3 clips ready to review from TJR: stream", "#/p/1")
    assert len(sent) == n                               # connecting doesn't turn on every alert
    client.put("/api/settings", json={"phone_alerts_all": "1"})
    monitor.notify(uid, "3 clips ready to review from TJR: stream", "#/p/1")
    assert sent[-1][1]["body"].startswith("3 clips ready") and sent[-1][1]["level"] == "active" and "url" not in sent[-1][1]
    monitor.notify(uid, "Gave up on a stream from TJR after 3 tries: boom")
    assert sent[-1][1]["level"] == "timeSensitive"
    cid = clip(project(uid))
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, url, message) VALUES(?,?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "done", time.time(), "auto", "https://youtu.be/abc", "Uploaded"))
    alerts.auto_post_result(jid)
    assert sent[-1][1]["title"] == "Posted to YouTube" and sent[-1][1]["url"] == "https://youtu.be/abc"
    # Claude's daily campaign check: its own words and link, sent even with the other alerts off
    client.put("/api/settings", json={"phone_alerts": "0", "phone_alerts_all": "0"})
    page = "https://contentrewards.com/c/discover"
    r = client.post("/api/alerts/send", json={"title": "2 new campaigns", "message": "Tfue, $1 per 1K", "url": page})
    assert r.status_code == 200 and "AbCdEf12345XyZ" not in r.text
    assert (sent[-1][1]["title"], sent[-1][1]["body"], sent[-1][1]["url"]) == ("2 new campaigns", "Tfue, $1 per 1K", page)
    n = len(sent)
    assert client.post("/api/alerts/send", json={"title": "x"}).status_code == 400
    assert client.post("/api/alerts/send", json={"title": "x", "message": "y", "url": "javascript:1"}).status_code == 400
    assert len(sent) == n
    assert client.delete("/api/alerts/bark").json()["app"] == "ntfy"
    client.put("/api/settings", json={"phone_alerts": "0", "phone_alerts_all": "0"})


def test_youtube_posts_wait_in_post_by_hand(client):
    uid = me(client)
    cid = clip(project(uid), cap={"main": "He did NOT see that coming", "title": "t", "tags": ["gaming", "#clutch"]})
    assert client.get("/api/handpost").json()["items"] == []
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, url) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time(), "auto", "https://youtu.be/abc"))
    items = client.get("/api/handpost").json()["items"]
    assert [i["clip_id"] for i in items] == [cid]
    it = items[0]
    assert it["caption_full"] == "He did NOT see that coming\n\n#gaming #clutch" and it["download"].endswith("?dl=1")
    assert {k: p["state"] for k, p in it["platforms"].items()} == {"tiktok": "todo", "instagram": "todo"}
    assert client.get("/api/overview").json()["post_by_hand"] == 1
    assert client.post(f"/api/handpost/{cid}", json={"platform": "tiktok", "action": "posted", "url": "https://tiktok.com/@me/1"}).status_code == 200
    assert client.post(f"/api/handpost/{cid}", json={"platform": "instagram", "action": "posted", "url": "nope"}).status_code == 400
    assert client.post(f"/api/handpost/{cid}", json={"platform": "instagram", "action": "skip"}).status_code == 200
    assert client.get("/api/handpost").json()["items"] == []                    # both done: off the list
    assert client.get("/api/handpost?done=1").json()["items"][0]["platforms"]["tiktok"]["url"] == "https://tiktok.com/@me/1"
    assert client.post(f"/api/handpost/{cid}", json={"platform": "instagram", "action": "undo"}).status_code == 200
    assert client.get("/api/handpost").json()["items"][0]["platforms"]["instagram"]["state"] == "todo"
    assert publishing.duplicate(cid, "tiktok")          # posted by hand = never uploaded there again automatically
