"""Clips you pick (or approve) get posting times in your posting hours and go up on YouTube Shorts at those times."""
import time

import alerts
import db
import postplan
import publishing
from helpers import clip, me, project


def _at(hour, minute=0, day=0):
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + day, hour, minute, 0, 0, 0, -1))


def _setup(client, n=3, **st):
    uid = me(client)
    db.save_connection(uid, "youtube", "tok", "refresh", time.time() + 3600, "Me")
    client.put("/api/settings", json={"post_from": "9", "post_until": "21", "daily_posts": "4", "sched_approved": "0", **st})
    pid = project(uid)
    return uid, [clip(pid) for _ in range(n)]


def test_picked_clips_take_the_next_free_times_and_roll_over_to_tomorrow(client):
    uid, ids = _setup(client, n=6)
    now = _at(13, 30)                          # slots are 9, 12, 15, 18: only 15:00 and 18:00 are left today
    p = postplan.plan(uid, ids, now)
    assert [t["at"] for t in p["times"]] == [_at(15), _at(18), _at(9, day=1), _at(12, day=1), _at(15, day=1), _at(18, day=1)]
    postplan.add(uid, ids[:2], "public", now)
    assert all(db.get_clip(c)["decision"] == "approved" for c in ids[:2])        # picking it approves it
    p = postplan.plan(uid, ids, now)            # the first two are taken and already scheduled
    assert {s["clip_id"] for s in p["skipped"]} == set(ids[:2])
    assert p["times"][0]["at"] == _at(9, day=1)


def test_api_preview_add_list_and_cancel(client):
    uid, ids = _setup(client)
    r = client.post("/api/schedule", json={"clip_ids": ids, "preview": True})
    assert r.status_code == 200 and len(r.json()["times"]) == 3
    assert not db.q("SELECT 1 FROM scheduled_posts WHERE user_id=?", (uid,))      # a preview changes nothing
    assert client.post("/api/schedule", json={"clip_ids": ids, "privacy": "unlisted"}).status_code == 200
    L = client.get("/api/schedule").json()
    assert L["waiting"] == 3 and L["window"] == [9, 21] and L["per_day"] == 4
    first = L["items"][0]
    assert client.delete(f"/api/schedule/{first['id']}").status_code == 200
    assert client.get("/api/schedule").json()["waiting"] == 2


def test_full_manual_and_no_youtube_refuse(client):
    uid, ids = _setup(client)
    client.put("/api/settings", json={"publish_mode": "full_manual"})
    r = client.post("/api/schedule", json={"clip_ids": ids})
    assert r.status_code == 400 and "Full manual" in r.json()["detail"]
    client.put("/api/settings", json={"publish_mode": "manual_review"})
    db.x("DELETE FROM connections WHERE user_id=?", (uid,))
    r = client.post("/api/schedule", json={"clip_ids": ids})
    assert r.status_code == 400 and "YouTube" in r.json()["detail"]


def test_sweep_posts_one_due_clip_in_hours_with_gap_and_alerts(client, monkeypatch):
    launched, pushed = [], []
    uid, ids = _setup(client)
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE user_id<>?", (uid,))     # other tests' accounts
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a) if a[1] == uid else None)
    monkeypatch.setattr(alerts, "push", lambda *a, **k: pushed.append((a, k)))
    postplan.add(uid, ids, "public", _at(8))                 # 9:00, 12:00, 15:00
    postplan.sweep(_at(8, 59))
    assert not launched                                      # not due yet
    postplan.sweep(_at(22))                                  # due, but outside posting hours
    assert not launched
    postplan.sweep(_at(12, 5))                               # two are due (Mac was asleep at 9): one at a time
    assert len(launched) == 1
    db.x("UPDATE publishes SET created=? WHERE user_id=?", (_at(12, 5), uid))
    postplan.sweep(_at(12, 6))
    assert len(launched) == 1                                # 15 minutes apart
    job = db.q("SELECT * FROM publishes WHERE user_id=? AND mode='scheduled'", (uid,), one=True)
    assert job["platform"] == "youtube" and '"yt_privacy": "public"' in job["opts"]
    db.update("publishes", job["id"], status="done", url="https://youtube.com/shorts/abc", created=_at(11))
    alerts.auto_post_result(job["id"])
    row = db.q("SELECT * FROM scheduled_posts WHERE job_id=?", (job["id"],), one=True)
    assert row["status"] == "posted"
    assert pushed and pushed[-1][1]["force"] and pushed[-1][1]["click"] == "https://youtube.com/shorts/abc"
    postplan.sweep(_at(12, 30))
    assert len(launched) == 2


def test_rejected_clip_is_skipped_and_undoing_approval_unschedules(client, monkeypatch):
    monkeypatch.setattr(publishing, "_launch", lambda *a: None)
    uid, ids = _setup(client, n=2)
    postplan.add(uid, ids, "public", _at(8))
    client.post(f"/api/clips/{ids[1]}/decision", json={"verdict": "none"})
    assert db.q("SELECT status FROM scheduled_posts WHERE clip_id=?", (ids[1],), one=True)["status"] == "cancelled"
    db.update("clips", ids[0], decision="rejected")
    postplan.sweep(_at(9, 5))
    assert db.q("SELECT status FROM scheduled_posts WHERE clip_id=?", (ids[0],), one=True)["status"] == "skipped"


def test_approving_schedules_when_switched_on(client):
    uid, ids = _setup(client, n=2, sched_approved="1", sched_privacy="unlisted")
    client.post(f"/api/clips/{ids[0]}/decision", json={"verdict": "approved"})
    r = db.q("SELECT * FROM scheduled_posts WHERE clip_id=?", (ids[0],), one=True)
    assert r and r["status"] == "waiting" and r["privacy"] == "unlisted"
    client.delete(f"/api/schedule/{r['id']}")
    # approved somewhere else (e.g. publishing by hand flow), picked up by the minute sweep; a cancelled one stays off
    db.update("clips", ids[1], decision="approved", decided=time.time())
    postplan.add_approved(uid)
    assert db.q("SELECT status FROM scheduled_posts WHERE clip_id=?", (ids[1],), one=True)["status"] == "waiting"
    assert db.q("SELECT status FROM scheduled_posts WHERE clip_id=?", (ids[0],), one=True)["status"] == "cancelled"


def test_switched_off_approving_does_not_schedule(client):
    uid, ids = _setup(client, n=1, sched_approved="0")
    client.post(f"/api/clips/{ids[0]}/decision", json={"verdict": "approved"})
    assert not db.q("SELECT 1 FROM scheduled_posts WHERE clip_id=?", (ids[0],))


def test_change_time_by_hand_and_post_now(client, monkeypatch):
    launched = []
    uid, ids = _setup(client, n=3)
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE user_id<>?", (uid,))
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a) if a[1] == uid else None)
    postplan.add(uid, ids, "public", _at(8))
    rows = db.q("SELECT * FROM scheduled_posts WHERE user_id=? ORDER BY at", (uid,))
    # a past time is refused; a later time outside posting hours is kept and goes up then
    r = client.put(f"/api/schedule/{rows[0]['id']}", json={"at": time.time() - 3600})
    assert r.status_code == 400 and "passed" in r.json()["detail"]
    postplan.move(uid, rows[0]["id"], _at(23), now=_at(8))
    postplan.sweep(_at(23, 1))
    assert len(launched) == 1 and launched[0][3]["id"] == rows[0]["clip_id"]
    # Post now ignores the time and the hours
    assert client.post(f"/api/schedule/{rows[2]['id']}/now").status_code == 200
    assert len(launched) == 2
    assert db.q("SELECT status FROM scheduled_posts WHERE id=?", (rows[2]["id"],), one=True)["status"] == "posting"
    r = client.post(f"/api/schedule/{rows[2]['id']}/now")
    assert r.status_code == 400
    assert client.put(f"/api/schedule/{rows[2]['id']}", json={"at": time.time() + 3600}).status_code == 400


def test_waiting_reason_is_explained(client):
    uid, ids = _setup(client, n=1)
    postplan.add(uid, ids, "public", _at(8))
    it = postplan.listing(uid, now=_at(22))["items"][0]
    assert it["why"] == "Waiting for your posting hours"
    it = postplan.listing(uid, now=_at(9, 30))["items"][0]
    assert it["why"] == "Going up within a minute"


def test_redo_waits_for_new_render_and_old_post_deleted_then_reposts(client, monkeypatch):
    import pipeline
    import publish
    launched, rendered = [], []
    uid, ids = _setup(client, n=1)
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE user_id<>?", (uid,))
    cid = ids[0]
    db.update("clips", cid, version=2, decision="approved")
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, created, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", "https://youtube.com/shorts/OLDvid123", _at(7), "scheduled"))
    monkeypatch.setattr(pipeline, "submit", lambda fn, c, prio=1: rendered.append(c))
    monkeypatch.setattr(publishing, "_launch", lambda *a: launched.append(a) if a[1] == uid else None)
    there = {"v": True}
    monkeypatch.setattr(publish, "fresh_token", lambda *a: "tok")
    monkeypatch.setattr(publish, "youtube_exists", lambda tok, vid: there["v"] if vid == "OLDvid123" else None)
    r = client.post("/api/schedule/redo", json={"clip_ids": [cid]})
    assert r.status_code == 200 and rendered == [cid] and r.json()["redo"][0]["old"].endswith("OLDvid123")
    row = db.q("SELECT * FROM scheduled_posts WHERE clip_id=? AND status='waiting'", (cid,), one=True)
    assert row["replaces_url"] and row["min_version"] == 3
    when_ = max(row["at"], _at(9)) + 60
    postplan.sweep(when_)
    assert not launched                                      # still rendering
    assert postplan.listing(uid, when_)["items"][-1]["why"] == "Making the fixed version…"
    db.update("clips", cid, status="ready", version=3)
    postplan.sweep(when_)
    assert not launched                                      # the old post is still on YouTube
    assert db.q("SELECT message FROM scheduled_posts WHERE id=?", (row["id"],), one=True)["message"] == postplan.WAIT_DELETE
    there["v"] = False
    postplan.sweep(when_ + 400)
    assert len(launched) == 1                                # deleted: the fixed version goes up (a repost is allowed)
    assert db.q("SELECT status FROM scheduled_posts WHERE id=?", (row["id"],), one=True)["status"] == "posting"


def test_renders_left_queued_by_a_restart_are_put_back_in_line(client, monkeypatch):
    import pipeline
    uid = me(client)
    pid = project(uid)
    a, b = clip(pid), clip(pid)
    db.update("clips", a, status="queued")
    db.update("clips", b, status="rendering")
    p2 = project(uid)
    db.update("projects", p2, status="error")
    c = clip(p2)
    db.update("clips", c, status="queued")
    sent = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, cid, **k: sent.append(cid))
    pipeline._requeue_renders()
    assert a in sent and b in sent and c not in sent
    assert db.get_clip(c)["status"] == "ready"          # its project didn't finish: back to its last video


def test_a_deleted_post_youtube_still_lists_counts_as_gone(monkeypatch):
    import publish

    class R:
        def __init__(self, code, body=None):
            self.status_code, self.ok, self._b = code, code < 400, body

        def json(self):
            return self._b

    def ask(items, public=200, api=200):
        def get(url, **k):
            if "oembed" in url:
                if isinstance(public, Exception):
                    raise public
                return R(public)
            return R(api, {"items": items})
        monkeypatch.setattr(publish.requests, "get", get)
        return publish.youtube_exists("tok", "abc")
    up = [{"status": {"uploadStatus": "processed", "privacyStatus": "public"}}]
    assert ask(up) is True and ask([]) is False
    assert ask(up, public=404) is False                          # deleted, but still listed to its owner
    assert ask([{"status": {"uploadStatus": "deleted"}}]) is False
    assert ask([{"status": {"uploadStatus": "processed", "privacyStatus": "private"}}]) is False
    assert ask(up, public=OSError()) is True and ask(up, public=500) is True      # not sure: never post twice
    assert ask(up, api=403) is None and ask(up, public=404, api=403) is False


def test_a_waiting_repost_keeps_its_video_and_gets_it_back_if_it_is_gone(client, monkeypatch):
    """Clip 191: over the storage limit, its video was cleared as "posted" while its corrected version waited to go up."""
    import pipeline
    import storage
    rendered = []
    uid, ids = _setup(client, n=1)
    cid = ids[0]
    db.update("clips", cid, version=5, file=f"projects/1/clips/{cid}_v5.mp4", auto_posted=_at(7))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, created, mode) VALUES(?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", "https://youtube.com/shorts/OLDvid191", _at(7), "auto_top"))
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE status='waiting'")
    sid = db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, replaces_url, min_version) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (uid, cid, "youtube", _at(23), "public", "waiting", _at(8),
                                             "https://youtube.com/shorts/OLDvid191", 5))
    assert cid not in [c["id"] for c in storage._posted_clips()]
    monkeypatch.setattr(pipeline, "submit", lambda fn, c, prio=1: rendered.append((fn.__name__, c, prio)))
    postplan._remake_missing()
    assert not rendered                                      # its video is there
    db.update("clips", cid, file=None, cleared=_at(8), cleared_why="posted")
    postplan._remake_missing()
    postplan._remake_missing()                               # once: it's in line now
    assert rendered == [("render_clip_row", cid, 0)] and db.get_clip(cid)["status"] == "queued"
    db.update("clips", cid, status="ready", file="x.mp4")
    db.update("scheduled_posts", sid, status="posted")
    assert cid in [c["id"] for c in storage._posted_clips()]        # up now: may be cleared like any posted clip


def test_the_picture_check_doesnt_wait_for_a_free_slot(client, monkeypatch):
    """Clips 191 and 308: the check only started once no top clip had posted for 15 minutes, and top clips took each slot."""
    import guidelines
    looked = []
    uid, ids = _setup(client, n=2)
    db.x("UPDATE scheduled_posts SET status='cancelled' WHERE status='waiting'")
    now = _at(9)
    for cid, at in ((ids[0], now - 60), (ids[1], now + 5 * 3600)):
        db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created) VALUES(?,?,?,?,?,?,?)",
             (uid, cid, "youtube", at, "public", "waiting", now))
    monkeypatch.setattr(postplan, "_last_auto_post", lambda u: now - 60)      # a top clip has just gone up
    monkeypatch.setattr(guidelines, "may_post", lambda c, st, t=None: looked.append(c["id"]))
    postplan.sweep(now)
    assert ids[0] in looked and ids[1] not in looked
