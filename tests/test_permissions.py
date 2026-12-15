import json
from datetime import date, timedelta

import db
import permissions

TODAY = date.today()


def _creator(client, name):
    r = client.post("/api/creators", json={"name": name, "platform": "twitch"})
    assert r.status_code == 200, r.text
    return r.json()


def _campaign(client, name="Camp"):
    r = client.post("/api/campaigns", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_new_creator_has_no_permission(client):
    c = _creator(client, "nopermguy")
    assert c["permission"] == 0 and c["permissions"] == []
    ok = client.get("/api/permissions/check", params={"creator_id": c["id"]}).json()
    assert ok["ok"] is False


def test_direct_permission_record_and_platforms(client):
    c = _creator(client, "directguy")
    r = client.post(f"/api/creators/{c['id']}/permissions", json={
        "basis": "direct", "source": "DM from creator", "evidence": "discord msg 123",
        "platforms": ["tiktok"], "editing": "cuts, captions"})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["in_force"] and rec["state"] == "active" and rec["platforms"] == ["tiktok"]
    chk = lambda **p: client.get("/api/permissions/check", params={"creator_id": c["id"], **p}).json()["ok"]
    assert chk() and chk(platform="tiktok") and not chk(platform="youtube")
    creators = {x["id"]: x for x in client.get("/api/creators").json()}
    assert creators[c["id"]]["permission"] == 1


def test_validation_errors(client):
    c = _creator(client, "badinput")
    url = f"/api/creators/{c['id']}/permissions"
    assert client.post(url, json={"basis": "vibes", "source": "x"}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": ""}).status_code == 400
    assert client.post(url, json={"basis": "campaign", "source": "x", "campaign_ids": []}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "granted": "2026-05-01", "expires": "2026-04-01"}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "platforms": ["myspace"]}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "expires": "31/12/2026"}).status_code == 400


def test_campaign_basis_only_covers_its_campaigns(client):
    c = _creator(client, "campguy")
    a, b = _campaign(client, "A"), _campaign(client, "B")
    r = client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "campaign", "source": "Content Rewards A",
                                                                   "campaign_ids": [a]})
    assert r.status_code == 200, r.text
    assert permissions.check(c["id"], campaign_id=a)[0]
    assert not permissions.check(c["id"], campaign_id=b)[0]


def test_expired_and_future_records_do_not_count(client):
    c = _creator(client, "expiry")
    url = f"/api/creators/{c['id']}/permissions"
    past = (TODAY - timedelta(days=1)).isoformat()
    fut = (TODAY + timedelta(days=5)).isoformat()
    r = client.post(url, json={"basis": "direct", "source": "old", "granted": "2020-01-01", "expires": past}).json()
    assert r["state"] == "expired" and not r["in_force"]
    r = client.post(url, json={"basis": "direct", "source": "later", "granted": fut}).json()
    assert r["state"] == "not_started"
    assert not permissions.check(c["id"])[0]
    r = client.post(url, json={"basis": "direct", "source": "now", "expires": fut}).json()
    assert r["state"] == "expiring" and permissions.check(c["id"])[0]


def test_revoke_keeps_record(client):
    c = _creator(client, "revoker")
    rec = client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "direct", "source": "x"}).json()
    r = client.delete(f"/api/permissions/{rec['id']}").json()
    assert r["status"] == "revoked" and not r["in_force"]
    assert len(client.get(f"/api/creators/{c['id']}/permissions").json()) == 1
    assert db.q("SELECT permission FROM creators WHERE id=?", (c["id"],), one=True)["permission"] == 0


def test_cannot_touch_someone_elses_records(client, app_module):
    from fastapi.testclient import TestClient
    c = _creator(client, "mine")
    rec = client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "direct", "source": "x"}).json()
    other = TestClient(app_module.app)
    other.post("/api/signup", json={"username": "intruder" + str(rec["id"]), "password": "password123"})
    assert other.delete(f"/api/permissions/{rec['id']}").status_code == 404
    assert other.get(f"/api/creators/{c['id']}/permissions").status_code == 404


def test_legacy_tick_creates_and_revokes_records(client):
    c = _creator(client, "legacy")
    out = client.patch(f"/api/creators/{c['id']}", json={"permission": True, "permission_note": "campaign X"}).json()
    assert out["permission"] == 1 and out["permissions"][0]["source"] == "campaign X"
    out = client.patch(f"/api/creators/{c['id']}", json={"permission": False}).json()
    assert out["permission"] == 0 and out["permissions"][0]["status"] == "revoked"


def test_stream_processing_requires_a_record(client):
    c = _creator(client, "streamer")
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status) VALUES(?,?,?,?,?,?,?,?)",
               (uid, c["id"], "twitch", "v1", "https://www.twitch.tv/videos/1", "t", "replay", "found"))
    r = client.post(f"/api/streams/{sid}/process", json={"rights": True})
    assert r.status_code == 400 and "permission" in r.json()["detail"].lower()
    import monitor
    assert monitor.queue_stream(sid) is None
    assert db.q("SELECT status FROM streams WHERE id=?", (sid,), one=True)["status"] == "waiting_permission"


def test_expiry_sweep_notifies_once(client):
    c = _creator(client, "sweeper")
    soon = (TODAY + timedelta(days=2)).isoformat()
    client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "direct", "source": "x", "expires": soon})
    sent = []
    notify = lambda uid, text, link="": sent.append(text)
    permissions.expiry_sweep(notify)
    permissions.expiry_sweep(notify)
    mine = [t for t in sent if "sweeper" in t]
    assert len(mine) == 1 and "expires" in mine[0]
    later = (TODAY + timedelta(days=3)).isoformat()
    permissions.expiry_sweep(notify, today=later)
    assert len([t for t in sent if "sweeper" in t and "expired" in t]) == 1
    assert db.q("SELECT permission FROM creators WHERE id=?", (c["id"],), one=True)["permission"] == 0


def test_link_import_is_opt_in_and_needs_a_permission(client):
    c = _creator(client, "linkguy")
    assert c["link_import"] is False
    r = client.patch(f"/api/creators/{c['id']}", json={"link_import": True})
    assert r.status_code == 400 and "needs a permission" in r.json()["detail"]
    a = _campaign(client, "LinkCamp")
    client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "campaign", "source": "CR", "campaign_ids": [a]})
    r = client.patch(f"/api/creators/{c['id']}", json={"link_import": True})
    assert r.status_code == 200 and r.json()["link_import"] is True
    client.patch(f"/api/creators/{c['id']}", json={"link_import": False})
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status) VALUES(?,?,?,?,?,?,?,?)",
               (uid, c["id"], "twitch", "v9", "https://www.twitch.tv/videos/9", "t", "replay", "found"))
    r = client.post(f"/api/streams/{sid}/process", json={"rights": True})
    assert r.status_code == 400 and "Link import is off" in r.json()["detail"]
    assert client.patch(f"/api/creators/{c['id']}", json={"link_import": True}).json()["link_import"] is True


def test_adhoc_link_import_off_by_default(client):
    r = client.post("/api/projects/url", json={"url": "https://example.com/v.mp4", "rights": True})
    assert r.status_code == 400 and "switched off" in r.json()["detail"]
