"""Live clipping sessions: any stream feed or creator; never a platform page (that would record the whole stream)."""
import time


def test_live_rules(client):
    r = client.post("/api/live", json={"kind": "url", "source": "https://www.twitch.tv/somebody/", "own": True})
    assert r.status_code == 400 and "platform page" in r.json()["detail"]
    r = client.post("/api/live", json={"kind": "file", "source": "/nope/missing.mkv", "own": True})
    assert r.status_code == 400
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
