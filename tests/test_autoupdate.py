"""ClipForge installs new versions by itself, at a quiet moment, and goes back if one doesn't start."""
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

import autoupdate
import db
import pipeline
import publishing
import updater

ROOT = Path(__file__).resolve().parent.parent
NEW = 2099010101


@pytest.fixture()
def up(client, monkeypatch, tmp_path):
    """A newer version is out, nothing is going on, and installs are only noted."""
    db.x("UPDATE projects SET status='done'")
    db.x("DELETE FROM publishes")
    db.x("DELETE FROM scheduled_posts")
    info = {"available": True, "can_apply": True, "latest": NEW, "latest_pretty": "x"}
    done = []
    monkeypatch.setattr(autoupdate, "DATA", tmp_path)
    monkeypatch.setattr(autoupdate, "_state", {"current": updater.current_version(), "updated": 0})
    monkeypatch.setattr(autoupdate, "_installing", 0.0)
    monkeypatch.setattr(autoupdate, "_hold", False)
    monkeypatch.setattr(autoupdate, "_you", {"at": 0.0, "now": 0})
    monkeypatch.setattr(autoupdate, "_settings", lambda: {})
    monkeypatch.setattr(autoupdate, "live_now", lambda: False)
    monkeypatch.setattr(autoupdate.time, "sleep", lambda s: None)
    monkeypatch.setattr(updater, "check", lambda st, force=False: dict(info))
    monkeypatch.setattr(updater, "download", lambda st, i: Path(f"{i['latest']}.zip"))
    monkeypatch.setattr(updater, "launch", lambda port, auto=False: done.append(auto))
    yield type("Up", (), {"info": info, "done": done})
    db.x("DELETE FROM publishes")            # rows for made-up clips would confuse other tests
    db.x("DELETE FROM scheduled_posts")
    autoupdate._hold = False
    pipeline.start_held()


def settled(t):
    """The version was first seen long enough ago."""
    autoupdate.sweep(t)
    return t + autoupdate.SETTLE + 1


def test_installs_by_itself_when_quiet(up):
    t = time.time()
    assert autoupdate.sweep(t) is False                    # just seen: another version may follow
    assert autoupdate.sweep(t + autoupdate.SETTLE + 1) is True
    assert up.done == [True]
    assert autoupdate.sweep(t + autoupdate.SETTLE + 60) is True and up.done == [True]      # once, not every minute


def test_versions_close_together_go_in_one_update(up):
    t = time.time()
    autoupdate.sweep(t)
    up.info["latest"] = NEW + 1
    assert not autoupdate.sweep(t + 14 * 60)
    assert not autoupdate.sweep(t + 16 * 60)               # the second one has only been out 2 minutes
    assert autoupdate.sweep(t + 30 * 60)
    assert len(up.done) == 1


def test_versions_that_keep_coming_dont_put_it_off_for_ever(up):
    t = time.time()
    for i in range(6):
        up.info["latest"] = NEW + i
        assert not autoupdate.sweep(t + i * 600)
    up.info["latest"] = NEW + 6
    assert autoupdate.sweep(t + 3601)


def test_not_right_after_another_update(up):
    t = time.time()
    autoupdate._state["updated"] = t - 600
    assert not autoupdate.sweep(settled(t))
    assert not autoupdate.holding()
    assert autoupdate.sweep(t + autoupdate.GAP)


def test_a_restart_into_a_new_version_starts_the_wait(up):
    autoupdate._state.update(current=1, target=5, ready=1.0, tries=2)
    t = time.time()
    autoupdate.sweep(t)
    assert autoupdate._state["updated"] == t and autoupdate._state["tries"] == 0
    assert json.loads((autoupdate.DATA / "autoupdate.json").read_text())["current"] == updater.current_version()


def test_switched_off(up, monkeypatch):
    monkeypatch.setattr(autoupdate, "_settings", lambda: {"auto_update": "0"})
    t = time.time()
    assert not autoupdate.sweep(settled(t)) and not up.done


@pytest.mark.parametrize("status", ["queued", "uploading"])
def test_never_during_a_post(up, status):
    t = time.time()
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated) VALUES(1,1,'youtube',?,?,?)", (status, t, t + 1000))
    assert not autoupdate.sweep(settled(t))
    autoupdate._state["ready"] = t - autoupdate.MAX_WAIT * 2          # however long it has waited
    assert not autoupdate.sweep(t + autoupdate.SETTLE + 70)
    db.x("UPDATE publishes SET status='done'")
    assert autoupdate.sweep(t + autoupdate.SETTLE + 130)


def test_a_post_that_starts_during_the_download_stops_it(up, monkeypatch):
    def download(st, i):
        db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated) VALUES(1,1,'youtube','queued',?,?)",
             (time.time(), time.time()))
        return Path("x.zip")
    monkeypatch.setattr(updater, "download", download)
    assert not autoupdate.sweep(settled(time.time()))
    assert not up.done and not autoupdate.installing()


def test_nothing_is_posted_once_the_restart_has_begun(up):
    assert autoupdate.sweep(settled(time.time()))
    with pytest.raises(ValueError, match="new version"):
        publishing.start(1, {"id": 1}, "youtube", {})


def test_not_just_before_a_scheduled_post(up):
    t = time.time()
    t2 = t + autoupdate.SETTLE + 1
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, at, status, created) VALUES(1,1,?,'waiting',?)", (t2 + 120, t))
    assert not autoupdate.sweep(settled(t))
    db.x("UPDATE scheduled_posts SET at=?", (t2 + 7200,))
    assert autoupdate.sweep(t2 + 60)


def test_not_while_you_use_it(up, client):
    assert client.put("/api/settings", json={"trends_geo": "US"}).status_code == 200
    assert time.time() - autoupdate._you["at"] < 5 and autoupdate._you["now"] == 0
    t = time.time()
    autoupdate._you["at"] = t + autoupdate.SETTLE
    assert not autoupdate.sweep(settled(t))
    client.get("/api/settings")                                       # the dashboard refreshing itself doesn't count
    autoupdate._you["at"] = t - autoupdate.YOU - 1
    assert autoupdate.sweep(t + autoupdate.SETTLE + 60)


def test_a_recording_finishes_first_but_not_for_ever(up):
    pid = db.x("INSERT INTO projects(user_id, title, source, status, created) VALUES(1,'p','x','analyzing',?)", (time.time(),))
    t = settled(time.time())
    assert not autoupdate.sweep(t) and autoupdate.holding()
    assert autoupdate.sweep(t + autoupdate.MAX_WAIT + 1)
    db.x("DELETE FROM projects WHERE id=?", (pid,))


def test_a_live_stream_is_waited_for_without_holding_other_work(up, monkeypatch):
    monkeypatch.setattr(autoupdate, "live_now", lambda: True)
    t = settled(time.time())
    assert not autoupdate.sweep(t) and not autoupdate.holding()
    assert autoupdate.sweep(t + autoupdate.LIVE_WAIT + 1)


def test_new_recordings_wait_but_live_moments_and_renders_go_on(up):
    fn = pipeline.run_project
    autoupdate._hold = True
    assert pipeline._hold_back((5, 1, fn, (1,)))
    assert not pipeline._hold_back((0, 2, fn, (2,)))
    assert not pipeline._hold_back((3, 3, print, ()))
    autoupdate._hold = False
    put = []
    real, pipeline._q = pipeline._q, type("Q", (), {"put": lambda self, j: put.append(j)})()
    try:
        pipeline.start_held()
    finally:
        pipeline._q = real
    assert put == [(5, 1, fn, (1,))] and not pipeline._held


def test_held_recordings_start_again_when_the_update_goes_away(up):
    autoupdate._hold = True
    ran = threading.Event()
    real = pipeline.run_project
    pipeline.run_project = lambda pid: ran.set()
    try:
        pipeline.submit(pipeline.run_project, 999999, prio=5)
        time.sleep(0)
        end = time.monotonic() + 5
        while not pipeline._held and time.monotonic() < end:
            pass
        assert pipeline._held and not ran.is_set()
        up.info["available"] = False
        autoupdate.sweep(time.time())
        assert ran.wait(5)
    finally:
        pipeline.run_project = real
        pipeline._active.discard(999999)


def test_a_version_that_did_not_start_is_skipped(up):
    (autoupdate.DATA / "bad_version").write_text(f"{NEW}\n")
    t = time.time()
    assert not autoupdate.sweep(settled(t)) and not up.done
    up.info["latest"] = NEW + 1
    autoupdate.sweep(t)
    assert autoupdate.sweep(t + autoupdate.SETTLE + 1)


def test_gives_up_when_installing_changes_nothing(up):
    t = settled(time.time())
    for i in range(4):
        autoupdate.sweep(t + i)
        autoupdate._installing = 0.0
    assert len(up.done) == autoupdate.TRIES


def test_a_failed_download_holds_nothing_up(up, monkeypatch):
    def no(st, i):
        raise RuntimeError("Download failed (500).")
    monkeypatch.setattr(updater, "download", no)
    assert not autoupdate.sweep(settled(time.time()))
    assert not autoupdate.holding() and not autoupdate.installing()
    assert "Download failed" in autoupdate.status({})["waiting"]


# ---------------------------------------------------------------- the real helper scripts, on a tiny stand-in app

APP = '''import http.server, os, sys, threading
from pathlib import Path
Path("data/ran").open("a").write(Path("VERSION").read_text().strip() + "\\\\n")
%s
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def do_POST(self):
        self.send_response(200); self.end_headers(); threading.Timer(0.2, lambda: os._exit(0)).start()
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
'''.replace("\\\\n", "\\n")


def _install(tmp_path, extra, wait=20, frozen=0):
    home = tmp_path / "ClipForge"
    (home / ".venv" / "bin").mkdir(parents=True)
    (home / "Update").mkdir()
    (home / "data").mkdir()
    (home / "data" / "mine.txt").write_text("keep")
    for f in ("run_update.sh", "check_update.sh", "apply_update.sh"):
        shutil.copy(ROOT / f, home / f)
    py = home / ".venv" / "bin" / "python"
    py.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    (home / "requirements.txt").write_text("")
    (home / "app.py").write_text(APP % "")
    (home / "VERSION").write_text("2026010101\n")
    with zipfile.ZipFile(home / "Update" / "ClipForge-github-2026010102.zip", "w") as z:
        z.writestr("repo-abc/app.py", APP % extra)
        z.writestr("repo-abc/VERSION", "2026010102\n")
        z.writestr("repo-abc/requirements.txt", "")
        for f in ("run_update.sh", "check_update.sh", "apply_update.sh"):
            z.write(ROOT / f, f"repo-abc/{f}")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "HOME": str(tmp_path), "CLIPFORGE_AUTO": "1", "START_WAIT": str(wait), "NO_PROXY": "*"}
    old = subprocess.Popen([sys.executable, "app.py"], cwd=home, env=env)
    end = time.time() + 10
    while time.time() < end and socket.socket().connect_ex(("127.0.0.1", port)):
        time.sleep(0.1)
    run = subprocess.Popen(["bash", "run_update.sh", str(port)], cwd=home, env=env, start_new_session=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if frozen:                          # the Mac goes to sleep while the new version is starting
        end = time.time() + 30
        while time.time() < end and not (home / "data" / "starting").exists():
            time.sleep(0.05)
        os.killpg(run.pid, signal.SIGSTOP)
        time.sleep(frozen)
        os.killpg(run.pid, signal.SIGCONT)
    assert run.wait(90) == 0
    old.wait(10)
    end = time.time() + 10
    up = False
    while time.time() < end and not up:
        up = subprocess.run(["curl", "-s", "-m", "2", f"http://127.0.0.1:{port}/api/me"], env=env, capture_output=True).returncode == 0
        time.sleep(0.2)
    subprocess.run(["curl", "-s", "-m", "2", "-X", "POST", f"http://127.0.0.1:{port}/api/quit"], env=env, capture_output=True)
    return home, up


def test_real_update(tmp_path):
    home, up = _install(tmp_path, "")
    assert up and (home / "VERSION").read_text().strip() == "2026010102"
    assert (home / "data" / "ran").read_text().split() == ["2026010101", "2026010102"]
    assert not (home / "data" / "bad_version").exists() and (home / "data" / "mine.txt").read_text() == "keep"


def test_a_mac_that_sleeps_during_the_update_keeps_the_new_version(tmp_path):
    home, up = _install(tmp_path, "open('data/starting', 'w').close(); import time; end = time.monotonic() + 11\nwhile time.monotonic() < end: time.sleep(.1)",
                        wait=8, frozen=9)
    assert up and (home / "VERSION").read_text().strip() == "2026010102"
    assert not (home / "data" / "bad_version").exists()


def test_a_version_that_crashes_is_undone(tmp_path):
    home, up = _install(tmp_path, "raise SystemExit('broken')")
    assert up and (home / "VERSION").read_text().strip() == "2026010101"
    assert (home / "data" / "ran").read_text().split() == ["2026010101", "2026010102", "2026010101"]
    assert (home / "data" / "bad_version").read_text().strip() == "2026010102"
    assert not list((home / "Update").glob("*.zip")) and (home / "data" / "mine.txt").read_text() == "keep"


def test_update_now_is_straight_away_but_never_during_a_post(up, client):
    autoupdate._state["updated"] = time.time()                  # updated a moment ago, and you're using ClipForge: no matter
    t = time.time()
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated) VALUES(1,1,'youtube','uploading',?,?)", (t, t))
    r = client.post("/api/update/apply")
    assert r.status_code == 409 and "being posted" in r.json()["detail"] and not up.done
    db.x("UPDATE publishes SET status='done'")
    assert client.post("/api/update/apply").status_code == 200 and up.done == [False]
