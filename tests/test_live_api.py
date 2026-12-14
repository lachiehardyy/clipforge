"""Live clipping sessions: only your own stream or a creator you have permission for; never a platform page."""
import time


def test_live_rules(client):
    r = client.post("/api/live", json={"kind": "url", "source": "https://x.example/live.m3u8"})
    assert r.status_code == 400 and "own stream" in r.json()["detail"]
    r = client.post("/api/live", json={"kind": "url", "source": "https://www.twitch.tv/somebody/", "own": True})
    assert r.status_code == 400 and "platform page" in r.json()["detail"]
    r = client.post("/api/live", json={"kind": "file", "source": "/nope/missing.mkv", "own": True})
    assert r.status_code == 400
    c = client.post("/api/creators", json={"name": "livecr", "platform": "twitch"}).json()
    r = client.post("/api/live", json={"kind": "url", "source": "https://x.example/live.m3u8", "creator_id": c["id"]})
    assert r.status_code == 400          # no permission record
    r = client.post("/api/live", json={"kind": "rtmp_listen", "own": True, "port": 19355})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["source"].startswith("rtmp://127.0.0.1:19355/live/") and s["running"]
    assert client.post(f"/api/live/{s['id']}/stop").status_code == 200
    for _ in range(20):
        if not any(x["running"] for x in client.get("/api/live").json()):
            break
        time.sleep(0.3)
    assert not any(x["running"] for x in client.get("/api/live").json())
