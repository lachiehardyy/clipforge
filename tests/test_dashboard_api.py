"""Endpoints the React dashboard depends on."""


def test_overview_and_lists(client):
    o = client.get("/api/overview").json()
    for k in ("creators", "monitored", "live", "new_videos", "awaiting_review", "finished", "active_campaigns", "published"):
        assert isinstance(o[k], int)
    assert o["views"] is None and o["earnings"] is None          # never invented
    assert client.get("/api/streams").json() == [] or isinstance(client.get("/api/streams").json(), list)
    assert isinstance(client.get("/api/publishes").json(), list)
    a = client.get("/api/analytics?days=8").json()
    assert a["days"] == 8 and a["views_tracked"] is False


def test_ai_status_without_ollama(client):
    r = client.get("/api/ai/status").json()
    assert "ollama" in r and isinstance(r["recommended"], list) and r["system"]["cpus"]
    assert r["ollama"]["running"] in (True, False)
    t = client.post("/api/ai/test", json={"model": "definitely-not-a-model"}).json()
    assert t["ok"] is False and t["error"]


def test_features_and_index(client):
    f = client.get("/api/features").json()
    assert f["permissions"] is True and "dead_air" in f
    assert client.get("/").status_code == 200
    r = client.get("/classic", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/"


def test_remove_old_dashboard_only_touches_old_files(app_module, tmp_path):
    for n in ("index.html", "app.js", "app2.js", "style.css", "keep.txt"):
        (tmp_path / n).write_text("x")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "index.html").write_text("new")
    assert sorted(app_module.remove_old_dashboard(tmp_path)) == ["app.js", "app2.js", "index.html", "style.css"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dist", "keep.txt"]
    assert (tmp_path / "dist" / "index.html").read_text() == "new"


def test_websocket_requires_login(app_module):
    from fastapi.testclient import TestClient
    anon = TestClient(app_module.app)
    with anon.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"type": "auth", "ok": False}


def test_library_sorts(client):
    for s in ("score", "newest", "creator", "campaign", "status"):
        assert client.get("/api/library?sort=" + s).status_code == 200
