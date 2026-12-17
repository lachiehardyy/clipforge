"""Opening ClipForge while it already runs must not start a second copy (it used to fight over the database)."""
import os
import socket
import subprocess
import sys
from pathlib import Path

import app

ROOT = Path(__file__).resolve().parent.parent


def _listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s


def test_port_in_use_is_detected():
    s = _listener()
    try:
        assert app._already_running("127.0.0.1", s.getsockname()[1]) is True
    finally:
        s.close()


def test_free_port_is_not_reported():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert app._already_running("127.0.0.1", port) is False


def test_second_copy_exits_before_touching_data(tmp_path):
    s = _listener()
    try:
        env = dict(os.environ, PORT=str(s.getsockname()[1]), CLIPFORGE_DATA=str(tmp_path / "data"),
                   NO_BROWSER="1", CLIPFORGE_NO_MONITOR="1")
        r = subprocess.run([sys.executable, "app.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    finally:
        s.close()
    assert r.returncode == 0, r.stderr
    assert "already running" in r.stdout
    assert not (tmp_path / "data" / "clipforge.db").exists()
