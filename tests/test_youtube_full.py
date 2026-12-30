"""YouTube refuses more videos from the channel for now: the clip is kept and tried again (26 Dec 2026)."""
import time

import alerts
import autopost
import db
import postplan
import publish
import publishing
from test_triage import GOOD, _checked, _setup

MSG = f"YouTube upload start failed (400): The user has {publish.FULL}."


def _job(uid, cid, status="error", msg=MSG, mode="auto_top"):
    j = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, stage, message, created, mode) VALUES(?,?,?,?,?,?,?,?)",
             (cid, uid, "youtube", status, "upload", msg, time.time() - 1800, mode))
    return j


def test_the_message_is_what_youtube_really_sends(monkeypatch, tmp_path):
    class R:
        ok, status_code, text = False, 400, ""

        def json(self):
            return {"error": {"code": 400, "message": "The user has exceeded the number of videos they may upload."}}
    monkeypatch.setattr(publish.requests, "post", lambda *a, **k: R())
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    try:
        publish.youtube_upload("t", str(f), "a", "b")
        assert False
    except publish.PublishError as e:
        assert str(e) == MSG


def test_top_clip_is_kept_and_tried_again_after_the_wait(client, monkeypatch):
    uid, cid = _setup(client)
    client.put("/api/settings", json={"phone_alerts_all": "0"})
    _checked(cid, GOOD, ())
    sent, posted = [], []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append(a[1]))
    monkeypatch.setattr(autopost, "post", lambda u, c, cfg, **k: posted.append(c["id"]))
    notes = lambda: db.q("SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND text LIKE '%taking more videos%'", (uid,), one=True)["n"]
    for _ in range(2):
        db.update("clips", cid, auto_posted=time.time())
        alerts.auto_post_result(_job(uid, cid))
    assert notes() == 1 and sent == [] and not db.get_clip(cid)["auto_posted"]
    assert cid in [c["id"] for c in autopost.candidates(uid)]
    autopost.sweep()
    assert posted == []
    autopost.sweep(now=time.time() + publishing.FULL_WAIT + 5)
    assert posted == [cid]
    db.update("clips", cid, auto_posted=time.time())
    alerts.auto_post_result(_job(uid, cid, "done", "Uploaded"))
    assert not publishing.yt_full(db.get_settings(uid))


def test_scheduled_clip_keeps_its_place(client, monkeypatch):
    db.x("DELETE FROM scheduled_posts")       # earlier tests' clips
    db.x("UPDATE clips SET decision='rejected' WHERE decision='approved'")
    uid, cid = _setup(client)
    client.put("/api/settings", json={"post_times": "0", "post_from": "0", "post_until": "24"})
    now = time.time()
    jid = _job(uid, cid, mode="scheduled")
    sid = db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, job_id, posted, manual) "
               "VALUES(?,?,?,?,?,?,?,?,?,1)", (uid, cid, "youtube", now - 60, "public", "posting", now, jid, now))
    alerts.auto_post_result(jid)
    row = lambda: db.q("SELECT * FROM scheduled_posts WHERE id=?", (sid,), one=True)
    assert row()["status"] == "waiting" and row()["job_id"] is None
    assert "tries again" in postplan.listing(uid)["items"][0]["why"]
    import guidelines
    monkeypatch.setattr(guidelines, "may_post", lambda *a, **k: True)
    started = []
    monkeypatch.setattr(publishing, "start", lambda u, c, p, b, how=None: started.append(c["id"]) or jid)
    postplan.sweep()
    assert started == []
    postplan.sweep(now + publishing.FULL_WAIT + 5)
    assert started == [cid] and row()["status"] == "posting"


def test_tried_sooner_when_a_video_turns_a_day_old(client):
    uid, cid = _setup(client)
    now = time.time()
    assert publishing.full_until(uid, now) == now + publishing.FULL_WAIT
    old = _job(uid, cid, "done", "Uploaded")
    for age, wait in ((86400 - 1800, 1800 + 120), (86400 - 60, publishing.FULL_SOON), (3600, publishing.FULL_WAIT)):
        db.update("publishes", old, created=now - age)          # 30 minutes to go, a minute to go, many hours to go
        assert abs(publishing.full_until(uid, now) - now - wait) < 1
    db.update("publishes", old, created=now - 86400 + 60)
    alerts.auto_post_result(_job(uid, cid))
    st = db.get_settings(uid)
    assert publishing.yt_full(st, time.time() + 800) and not publishing.yt_full(st, time.time() + 1000)
    st["yt_full"] = str(time.time() + 5000)                     # a newer refusal without a time: the full wait
    assert publishing.yt_full(st, time.time() + 6000)
