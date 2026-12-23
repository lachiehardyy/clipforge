"""Storage tidies itself: old footage, rejected and posted clip videos go; unreviewed and approved clips never do."""
import time
from pathlib import Path

import db
from helpers import clip, me, project


def _file(rel, size=1000):
    import storage
    p = Path(storage.DATA) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    return rel


def _setup(client, monkeypatch, **st):
    import storage
    uid = me(client)
    first = db.q("SELECT id FROM users ORDER BY id LIMIT 1", one=True)["id"]
    for k, v in st.items():
        db.set_setting(first, k, v)
    monkeypatch.setattr(storage, "_busy", lambda: False)
    return uid, project(uid)


def test_tidy_removes_old_things_and_keeps_the_rest(client, monkeypatch):
    import storage
    uid, pid = _setup(client, monkeypatch, storage_cap_gb="0", footage_keep_hours="6", rejected_keep_minutes="15",
                      posted_keep_days="14")
    old, now = time.time() - 30 * 86400, time.time()
    seg_old = _file(f"cache/footage/t{pid}/old.mp4")
    seg_new = _file(f"cache/footage/t{pid}/new.mp4")
    sid_old = db.x("INSERT INTO segments(source_key, t0, t1, file, bytes, method, quality, created, used) VALUES(?,?,?,?,?,?,?,?,?)",
                   ("k", 0, 10, seg_old, 1000, "hls", "final", old, old))
    sid_new = db.x("INSERT INTO segments(source_key, t0, t1, file, bytes, method, quality, created, used) VALUES(?,?,?,?,?,?,?,?,?)",
                   ("k", 10, 20, seg_new, 1000, "hls", "final", now, now))
    rej = clip(pid, decision="rejected", file=_file(f"projects/{pid}/clips/rej.mp4"))
    db.update("clips", rej, decided=now - 16 * 60)                # rejected 16 minutes ago: goes
    rej_recent = clip(pid, decision="rejected", file=_file(f"projects/{pid}/clips/rej2.mp4"))
    db.update("clips", rej_recent, decided=now - 5 * 60)          # rejected 5 minutes ago: not yet
    unreviewed = clip(pid, file=_file(f"projects/{pid}/clips/new.mp4"))
    approved = clip(pid, decision="approved", file=_file(f"projects/{pid}/clips/ok.mp4"))
    posted = clip(pid, decision="approved", file=_file(f"projects/{pid}/clips/posted.mp4"))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created) VALUES(?,?,?,?,?)", (posted, uid, "youtube", "done", old))
    waiting = clip(pid, decision="approved", file=_file(f"projects/{pid}/clips/waiting.mp4"))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created) VALUES(?,?,?,?,?)", (waiting, uid, "youtube", "done", old))
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created) VALUES(?,?,?,?,?)", (waiting, uid, "tiktok", "queued", old))

    r = storage.tidy()
    assert r["removed"]["footage"] >= 1 and r["removed"]["rejected"] >= 1 and r["removed"]["posted"] >= 1
    assert not db.q("SELECT id FROM segments WHERE id=?", (sid_old,)) and db.q("SELECT id FROM segments WHERE id=?", (sid_new,))
    assert not (Path(storage.DATA) / seg_old).exists() and (Path(storage.DATA) / seg_new).exists()
    for cid, gone in ((rej, True), (rej_recent, False), (unreviewed, False), (approved, False), (posted, True), (waiting, False)):
        c = db.get_clip(cid)
        assert bool(c["cleared"]) == gone, cid
        assert (c["file"] is None) == gone
    assert db.get_clip(rej)["title"] == "A clip"          # the details stay


def test_cap_never_touches_unreviewed_or_approved(client, monkeypatch):
    import storage
    uid, pid = _setup(client, monkeypatch, storage_cap_gb="0.000001", rejected_keep_minutes="0", posted_keep_days="0",
                      footage_keep_hours="1000")
    keep = clip(pid, file=_file(f"projects/{pid}/clips/big.mp4", 5000))
    ok = clip(pid, decision="approved", file=_file(f"projects/{pid}/clips/big2.mp4", 5000))
    rej = clip(pid, decision="rejected", file=_file(f"projects/{pid}/clips/big3.mp4", 5000))
    storage.tidy()
    assert db.get_clip(keep)["file"] and db.get_clip(ok)["file"]
    assert db.get_clip(rej)["cleared"]


def test_posted_video_goes_once_it_is_up_everywhere(client, monkeypatch):
    import handpost
    import schema
    import storage
    uid, pid = _setup(client, monkeypatch, storage_cap_gb="0")
    schema._m35_posted_now()
    assert storage.settings()["posted_keep_days"] == "now"
    now = time.time()

    def posted(name, *jobs, **kw):
        cid = clip(pid, decision="approved", file=_file(f"projects/{pid}/clips/{name}.mp4"), **kw)
        for plat, state in jobs:
            db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated, mode) VALUES(?,?,?,?,?,?,?)",
                 (cid, uid, plat, state, now + 5, now + 5, "scheduled"))
        return cid

    done = posted("done", ("youtube", "done"), ("tiktok", "done"))
    only_yt = posted("yt", ("youtube", "done"))
    going = posted("going", ("youtube", "done"), ("tiktok", "processing"))
    retry = posted("retry", ("youtube", "done"), ("tiktok", "retrying"))
    failed = posted("failed", ("youtube", "done"), ("tiktok", "error"))
    by_hand = posted("hand", ("tiktok", "done"))                 # YouTube may still come
    again = posted("again", ("youtube", "done"))
    db.x("INSERT INTO scheduled_posts(user_id, clip_id, at, status, created) VALUES(?,?,?,?,?)", (uid, again, now + 9e4, "waiting", now))
    unposted = posted("new")
    kept = posted("kept", ("youtube", "done"))
    db.update("clips", kept, auto_keep=1)
    remade = posted("remade", ("youtube", "done"))
    db.x("UPDATE publishes SET created=?, updated=? WHERE clip_id=?", (now - 7200, now - 7200, remade))   # its file is newer
    camp = db.x("INSERT INTO campaigns(user_id, name, created) VALUES(?,?,?)", (uid, "C", now))
    db.x("INSERT INTO submissions(user_id, campaign_id, clip_id, status, posted_at) VALUES(?,?,?,?,?)", (uid, camp, done, "posted", now))

    storage.posted_sweep(now + 60)
    left = {c for c in (done, only_yt, going, retry, failed, by_hand, again, unposted, kept, remade) if db.get_clip(c)["file"]}
    assert left == {going, retry, failed, by_hand, again, unposted, kept, remade}
    assert db.get_clip(done)["cleared_why"] == "posted" and db.get_clip(done)["title"]
    # still listed to be submitted to its campaign, without a video to download; the other one has nothing left to do
    items = {i["clip_id"]: i for i in handpost.items(uid)}
    assert items[done]["to_submit"] and items[done]["download"] is None and "instagram" not in items[done]["platforms"]
    assert only_yt not in items and items[going]["download"]
    # what was held back goes a day later, the kept one after a week
    storage.posted_sweep(now + 86500)
    assert not db.get_clip(failed)["file"] and not db.get_clip(remade)["file"] and db.get_clip(kept)["file"]
    storage.posted_sweep(now + 8 * 86400)
    assert not db.get_clip(kept)["file"] and db.get_clip(going)["file"] and db.get_clip(again)["file"] and db.get_clip(unposted)["file"]


def test_storage_api_and_settings(client):
    r = client.get("/api/storage")
    assert r.status_code == 200
    j = r.json()
    for k in ("clips", "footage", "ai", "managed", "cap", "settings"):
        assert k in j
    assert client.put("/api/settings", json={"storage_cap_gb": "20"}).status_code == 200
    assert client.get("/api/settings").json()["storage_cap_gb"] == "20"
    assert client.post("/api/storage/tidy").status_code == 200


def test_battery_limits_workers(monkeypatch):
    import orchestrator
    import storage
    monkeypatch.setattr(storage, "on_battery", lambda: True)
    cfg = orchestrator.config({"section_workers": "4", "stage2_workers": "3"})
    assert cfg["section_workers"] == 1 and cfg["stage2_workers"] == 1
    monkeypatch.setattr(storage, "on_battery", lambda: False)
    assert orchestrator.config({"section_workers": "4"})["section_workers"] == 4
