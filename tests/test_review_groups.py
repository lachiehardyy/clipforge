"""Review Queue grouped by the stream or video each clip came from: newest stream first, best clip first inside it."""
import json
import time

import db
import source
from helpers import clip, judge_of, me

DAY = 86400


def _no_queue_limits(uid):
    """These tests are about grouping, not about which clips the quality bar and per-stream limit hold back."""
    db.set_setting(uid, "quality_threshold", "0")
    db.set_setting(uid, "max_clips_per_stream", "0")


def _creator(uid, name="TJR"):
    return db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, created) VALUES(?,?,?,?,?,?,?)",
                (uid, name, "kick", name.lower(), f"https://kick.com/{name.lower()}", "active", time.time()))


def _stream(uid, cid, ext, title, started, duration=3 * 3600):
    return db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, found) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, "kick", ext, f"https://kick.com/video/{ext}", title, started, duration,
                                                   "replay", "done", time.time()))


def _project(uid, title, cid=None, stream_id=None, live_session=None, source_url="upload", kind="upload", ingest=None):
    pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, created, creator_id, creator_name, platform, stream_id, "
               "live_session, ingest) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (uid, title, source_url, kind, "done", time.time(), cid, "TJR" if cid else None, "kick" if cid else None,
                stream_id, live_session, json.dumps(ingest) if ingest else None))
    if stream_id:
        db.update("streams", stream_id, project_id=pid)
    return pid


def test_queue_is_grouped_by_stream_newest_first(client):
    uid = me(client)
    _no_queue_limits(uid)
    cid = _creator(uid)
    now = time.time()
    old = _stream(uid, cid, "old-1", "Day 3 of the grind", now - 2 * DAY)
    new = _stream(uid, cid, "new-1", "Bro got robbed LIVE", now - 1 * DAY)
    p_old = _project(uid, "Day 3 of the grind", cid, stream_id=old)
    p_new = _project(uid, "Bro got robbed LIVE", cid, stream_id=new)
    # a moment cut live during the newer stream is its own project, but belongs with that stream
    ls = db.x("INSERT INTO live_sessions(user_id, kind, creator_id, state, created, updated, stream_started, title) "
              "VALUES(?,?,?,?,?,?,?,?)", (uid, "creator", cid, "stopped", now - DAY + 600, now - DAY + 3000, now - DAY, "live"))
    p_live = _project(uid, "TJR live, 21:04", cid, live_session=ls)
    # a pasted link with a release date from the site, older than both streams
    p_link = _project(uid, "Some podcast", source_url="https://example.com/v/1", kind="url",
                      ingest={"released": now - 5 * DAY, "uploader": "PodGuy"})
    a = clip(p_old, judge=judge_of(90, 90, 90, 90))
    b = clip(p_old, judge=judge_of(70, 70, 70, 70))
    c = clip(p_new, judge=judge_of(75, 75, 75, 75))
    d = clip(p_live, judge=judge_of(95, 95, 95, 95))
    e = clip(p_link, judge=judge_of(99, 99, 99, 99))
    r = client.get("/api/library?status=pending&sort=stream&limit=200").json()
    assert r["total"] == 5
    order = [x["id"] for x in r["clips"]]
    assert order == [d, c, a, b, e], order       # newest stream first (live cut + replay together), best first inside
    src = {x["id"]: x["source"] for x in r["clips"]}
    assert src[d]["key"] == src[c]["key"] == f"s{new}"
    assert src[c]["title"] == "Bro got robbed LIVE" and src[c]["creator"] == "TJR"
    assert abs(src[c]["released"] - (now - DAY)) < 1 and not src[c]["estimated"]
    assert src[e]["creator"] == "PodGuy" and src[e]["title"] == "Some podcast" and not src[e]["estimated"]
    # paging still works on the grouped order
    page2 = client.get("/api/library?status=pending&sort=stream&limit=2&offset=2").json()
    assert [x["id"] for x in page2["clips"]] == [a, b]


def test_live_cut_without_a_replay_yet_is_its_own_group(client):
    uid = me(client)
    _no_queue_limits(uid)
    cid = _creator(uid, "Streamer")
    now = time.time()
    ls = db.x("INSERT INTO live_sessions(user_id, kind, creator_id, state, created, updated, stream_started, title) "
              "VALUES(?,?,?,?,?,?,?,?)", (uid, "creator", cid, "live", now - 900, now, now - 1200, "Late night chaos"))
    p1 = _project(uid, "Streamer live, 01:10", cid, live_session=ls)
    p2 = _project(uid, "Streamer live, 01:20", cid, live_session=ls)
    clip(p1), clip(p2)
    r = client.get("/api/library?status=pending&sort=stream").json()
    keys = {x["source"]["key"] for x in r["clips"]}
    assert keys == {f"l{ls}"}
    assert r["clips"][0]["source"]["title"] == "Late night chaos" and r["clips"][0]["source"]["live"]


def test_other_sorts_also_carry_the_source(client):
    uid = me(client)
    _no_queue_limits(uid)
    pid = _project(uid, "My upload")
    clip(pid)
    r = client.get("/api/library?status=pending&sort=score").json()
    s = r["clips"][0]["source"]
    assert s["key"] == f"p{pid}" and s["title"] == "My upload" and s["estimated"]


def test_release_date_from_site_info():
    assert source.released_at({"release_timestamp": 1765000000}) == 1765000000
    assert source.released_at({"timestamp": "1765000000"}) == 1765000000
    assert source.released_at({"upload_date": "20261214"}) is not None
    assert source.released_at({}) is None


def test_backfill_looks_up_pasted_links_once(client, monkeypatch):
    import engine
    import groups
    uid = me(client)
    _no_queue_limits(uid)
    pid = _project(uid, "Old link", source_url="https://example.com/v/2", kind="url")
    clip(pid)
    calls = []

    def probe(url):
        calls.append(url)
        return {"title": "Old link", "released": 1765000000.0, "uploader": "Someone"}
    monkeypatch.setattr(engine, "probe_url", probe)
    groups.backfill_release_dates(uid)
    groups.backfill_release_dates(uid)
    assert calls == ["https://example.com/v/2"]
    ing = json.loads(db.get_project(pid)["ingest"])
    assert ing["released"] == 1765000000.0 and ing["uploader"] == "Someone"
