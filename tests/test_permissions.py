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


def test_no_permission_needed(client):
    """Nothing is gated on a permission record any more: a brand-new creator can be clipped and published."""
    c = _creator(client, "nopermguy")
    assert c["permissions"] == [] and c["link_import"] is True
    assert client.get("/api/permissions/check", params={"creator_id": c["id"], "platform": "youtube"}).json()["ok"] is True
    assert permissions.check(c["id"], platform="tiktok", campaign_id=999)[0]
    assert permissions.link_import_ok({"id": c["id"], "link_import": 0})[0]


def test_validation_errors(client):
    c = _creator(client, "badinput")
    url = f"/api/creators/{c['id']}/permissions"
    assert client.post(url, json={"basis": "vibes", "source": "x"}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": ""}).status_code == 400
    assert client.post(url, json={"basis": "campaign", "source": "x", "campaign_ids": []}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "granted": "2026-05-01", "expires": "2026-04-01"}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "platforms": ["myspace"]}).status_code == 400
    assert client.post(url, json={"basis": "direct", "source": "x", "expires": "31/12/2026"}).status_code == 400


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


def test_stream_processing_needs_no_confirmation(client, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "submit", lambda *a, **k: True)
    c = _creator(client, "streamer")
    uid = db.q("SELECT user_id FROM creators WHERE id=?", (c["id"],), one=True)["user_id"]
    sid = db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, state, status) VALUES(?,?,?,?,?,?,?,?)",
               (uid, c["id"], "twitch", "v1", "https://www.twitch.tv/videos/1", "t", "replay", "waiting_permission"))
    r = client.post(f"/api/streams/{sid}/process", json={})
    assert r.status_code == 200, r.text
    assert r.json()["project_id"]


def test_no_expiry_reminders(client):
    c = _creator(client, "sweeper")
    soon = (TODAY + timedelta(days=2)).isoformat()
    client.post(f"/api/creators/{c['id']}/permissions", json={"basis": "direct", "source": "x", "expires": soon})
    sent = []
    assert permissions.expiry_sweep(lambda uid, text, link="": sent.append(text)) == 0 and not sent


def test_link_import_needs_no_switch(client, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "submit", lambda *a, **k: True)
    r = client.post("/api/projects/url", json={"url": "https://example.com/v.mp4"})
    assert r.status_code == 200, r.text

