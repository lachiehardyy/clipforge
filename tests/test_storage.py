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
