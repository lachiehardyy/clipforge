"""Pytest setup: a throwaway data folder, no background monitor, no network."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_DATA = Path(tempfile.mkdtemp(prefix="clipforge-test-"))
(_DATA / "ytdlp_checked").touch()          # skip the daily yt-dlp self-update
os.environ.update(CLIPFORGE_DATA=str(_DATA), CLIPFORGE_NO_MONITOR="1", NO_BROWSER="1", ALLOW_SIGNUP="1")


@pytest.fixture(scope="session")
def app_module():
    import app
    import monitor
    monitor.identify = lambda plat, handle, url, st: ({"name": handle, "channel_id": "x-" + handle}, None)
    monitor.scan_creator = lambda cid, manual=False: {"skipped": "test"}
    import livewatch
    livewatch.resolve_live = lambda url, max_height=1080: None      # nobody is ever live in tests (no network)
    return app


@pytest.fixture()
def client(app_module):
    from fastapi.testclient import TestClient
    import uuid
    c = TestClient(app_module.app)
    r = c.post("/api/signup", json={"username": "u" + uuid.uuid4().hex[:10], "password": "password123"})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture(autouse=True)
def within_guidelines(request, monkeypatch):
    """The AI has read every clip and found nothing against the community guidelines. test_guidelines.py tests the reading."""
    if request.module.__name__ != "test_guidelines":
        import guidelines
        monkeypatch.setattr(guidelines, "seen", lambda c: {"ok": True, "rule": None})
