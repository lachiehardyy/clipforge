"""Clips caught live: their cut is kept while the clip has its video, and when it is gone anyway, making the clip again
says so plainly and keeps the clip it had (19 Dec: "Render failed: ... No such file or directory ... live/cuts/36_1_45.mp4")."""
import os
import time

import db
from helpers import clip, me, project


def _live_project(uid, src):
    pid = project(uid)
    sid = db.x("INSERT INTO live_sessions(user_id, kind, state, created) VALUES(?,?,?,?)", (uid, "creator", "stopped", time.time()))
    db.update("projects", pid, source=str(src), kind="url", live_session=sid, a0=0.0, a1=90.0, duration=90.0)
    return pid


def test_make_again_says_plainly_the_live_footage_is_gone(client, tmp_path):
    import pipeline
    uid = me(client)
    pid = _live_project(uid, tmp_path / "live" / "cuts" / "36_1_45.mp4")       # never written: cleared
    cid = clip(pid, t0=20.0, t1=50.0)
    r = client.post(f"/api/clips/{cid}/render", json={"start": 20.0, "end": 50.0, "layout": "auto", "captions": True})
    assert r.status_code == 400
    assert "caught live" in r.json()["detail"] and "No such file" not in r.json()["detail"]
    assert db.get_clip(cid)["status"] == "ready"


def test_background_render_keeps_the_old_video_when_the_cut_is_gone(client, tmp_path):
    import pipeline
    uid = me(client)
    pid = _live_project(uid, tmp_path / "gone.mp4")
    old = pipeline.DATA / "projects" / str(pid) / "clips" / "old.mp4"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x")
    cid = clip(pid, t0=20.0, t1=50.0, file=str(old.relative_to(pipeline.DATA)))
    pipeline.render_clip_row(cid)
    c = db.get_clip(cid)
    assert c["status"] == "ready" and c["file"] == str(old.relative_to(pipeline.DATA))
    assert "caught live" in (c["error"] or "")


def test_clips_left_failed_get_their_video_back_at_start(client, tmp_path):
    import pipeline
    uid = me(client)
    pid = _live_project(uid, tmp_path / "gone2.mp4")
    old = pipeline.DATA / "projects" / str(pid) / "clips" / "old2.mp4"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x")
    cid = clip(pid, t0=20.0, t1=50.0, file=str(old.relative_to(pipeline.DATA)))
    pipeline.snapshot_current(cid)
    db.update("clips", cid, status="error", file="projects/x/never.mp4",
              error="Couldn't retrieve that part of the recording (ffmpeg failed: Error opening input: No such file or directory)")
    pipeline._repair_missing_footage()
    c = db.get_clip(cid)
    assert c["status"] == "ready" and c["file"] == str(old.relative_to(pipeline.DATA))


def test_cut_is_kept_while_its_clip_has_a_video(client, tmp_path):
    import livewatch
    uid = me(client)
    cuts = tmp_path / "data" / "live" / "cuts"
    cuts.mkdir(parents=True)
    keep, drop = cuts / "1_1_10.mp4", cuts / "1_2_20.mp4"
    for f in (keep, drop):
        f.write_bytes(b"x")
        os.utime(f, (time.time() - 5 * 3600, time.time() - 5 * 3600))
    p1, p2 = _live_project(uid, keep), _live_project(uid, drop)
    clip(p1)
    c2 = clip(p2)
    db.update("clips", c2, file=None, cleared=time.time(), cleared_why="rejected")
    livewatch.tidy_cuts(tmp_path / "data")
    assert keep.exists() and not drop.exists()
