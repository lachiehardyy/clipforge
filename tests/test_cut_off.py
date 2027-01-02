"""Uploads to YouTube that were cut off, e.g. because the Mac went to sleep (1 January 2027)."""
import json
import time

import pytest
import requests

import autopost
import db
import postplan
import publish
import publishing
from test_triage import GOOD, _checked, _setup

OLD = "The connection failed during the upload (Broken pipe). It may or may not have reached YouTube: check your account before trying again."


class R:
    text = ""

    def __init__(self, code=200, head=None, body=None):
        self.status_code, self.ok, self.headers, self.body = code, code < 400, head or {}, body or {}

    def json(self):
        return self.body


@pytest.fixture
def video(tmp_path, monkeypatch):
    monkeypatch.setattr(publish.time, "sleep", lambda s: None)
    monkeypatch.setattr(publish.requests, "post", lambda *a, **k: R(head={"Location": "https://up"}))
    f = tmp_path / "v.mp4"
    f.write_bytes(b"0123456789")
    return str(f)


def _puts(monkeypatch, answers):
    calls = []

    def put(url, data=None, headers=None, timeout=None):
        calls.append((headers.get("Content-Range"), data.read() if data else None))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(publish.requests, "put", put)
    return calls


def test_a_cut_off_upload_carries_on_where_it_stopped(video, monkeypatch):
    calls = _puts(monkeypatch, [requests.ConnectionError("pipe"), requests.ConnectionError("no net"), R(308, {"Range": "bytes=0-3"}), R(200, body={"id": "abc"})])
    assert publish.youtube_upload("t", video, "a", "b")[0] == "abc"
    assert calls == [(None, b"0123456789"), ("bytes */10", None), ("bytes */10", None), ("bytes 4-9/10", b"456789")]


def test_only_the_answer_got_lost(video, monkeypatch):
    calls = _puts(monkeypatch, [requests.Timeout("slow"), R(200, body={"id": "abc"})])
    assert publish.youtube_upload("t", video, "a", "b")[0] == "abc" and len(calls) == 2


def test_gives_up_and_says_so(video, monkeypatch):
    _puts(monkeypatch, [requests.ConnectionError("pipe")] * 5)
    with pytest.raises(requests.ConnectionError):
        publish.youtube_upload("t", video, "a", "b")


def test_nothing_sent_yet_is_simply_tried_again(client, video, monkeypatch):
    uid, cid = _setup(client)
    jid = db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, attempts, max_attempts) VALUES(?,?,?,?,?,?,?)",
               (cid, uid, "youtube", "queued", time.time(), 0, 3))

    def post(*a, **k):
        raise requests.Timeout("slow")
    monkeypatch.setattr(publish, "fresh_token", lambda *a: "t")
    monkeypatch.setattr(publish.requests, "post", post)
    for status in ("retrying", "retrying", "error"):
        publish.run_publish(jid, uid, "youtube", video, {})
        assert _job(jid)["status"] == status
    assert _job(jid)["stage"] == "auth"


def _job(jid):
    return db.q("SELECT * FROM publishes WHERE id=?", (jid,), one=True)


def _cut(client, monkeypatch, there, mode="auto_top", title="Big Win", before=0):
    """A clip whose upload was cut off two hours ago. there: what is on the channel (or an error)."""
    db.x("DELETE FROM publishes")
    uid, cid = _setup(client)
    _checked(cid, GOOD, ())
    at = time.time() - 7200
    add = lambda stage, t: db.x("INSERT INTO publishes(clip_id, user_id, platform, status, stage, message, created, updated, mode, opts) "
                                "VALUES(?,?,?,?,?,?,?,?,?,?)", (cid, uid, "youtube", "error", stage, OLD, t, t + 900, mode, json.dumps({"title": title})))
    for _ in range(before):
        add(publish.NOT_UP, at - 86400)
    jid = add("upload", at)
    monkeypatch.setattr(publish, "fresh_token", lambda *a: "t")

    def look(token, since):
        if isinstance(there, Exception):
            raise there
        return [{"id": "vid12345678", "at": at + 60, "state": "processed", **v} for v in there]
    monkeypatch.setattr(publish, "youtube_sent_since", look)
    publishing._cut["at"] = 0
    return uid, cid, jid


def _can_post(uid, cid):
    return cid in [c["id"] for c in autopost.candidates(uid)]


def test_not_on_the_channel_gets_another_turn(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [])
    assert not _can_post(uid, cid)
    publishing.cutoff_sweep()
    assert _job(jid)["stage"] == publish.NOT_UP and _can_post(uid, cid)


def test_on_the_channel_counts_as_posted(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [{"title": "Big  Win"}])
    publishing.cutoff_sweep()
    assert _job(jid)["status"] == "done" and _job(jid)["url"].endswith("vid12345678")
    assert db.get_clip(cid)["auto_posted"] and not _can_post(uid, cid)


@pytest.mark.parametrize("there", [[{"title": "Something else"}], [{"title": "Big Win", "state": "rejected"}], requests.ConnectionError("x")])
def test_not_sure_is_left_alone(client, monkeypatch, there):
    uid, cid, jid = _cut(client, monkeypatch, there)
    publishing.cutoff_sweep()
    assert _job(jid)["status"] == "error" and _job(jid)["stage"] == "upload" and not _can_post(uid, cid)


def test_a_known_post_from_then_does_not_count(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [{"title": "Other clip"}])
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, url, created) VALUES(?,?,?,?,?,?)",
         (cid + 100000, uid, "youtube", "done", "https://youtube.com/shorts/vid12345678", time.time() - 7100))
    publishing.cutoff_sweep()
    assert _job(jid)["stage"] == publish.NOT_UP


def test_third_cut_off_is_the_last(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [], before=2)
    publishing.cutoff_sweep()
    assert _job(jid)["stage"] == "upload" and "3 times" in _job(jid)["message"] and not _can_post(uid, cid)


def test_waits_half_an_hour(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [])
    db.update("publishes", jid, updated=time.time() - 60)
    publishing.cutoff_sweep()
    assert _job(jid)["stage"] == "upload"


def test_scheduled_clip_waits_for_a_new_turn(client, monkeypatch):
    uid, cid, jid = _cut(client, monkeypatch, [], mode="scheduled")
    sid = db.x("INSERT INTO scheduled_posts(user_id, clip_id, platform, at, privacy, status, created, job_id) VALUES(?,?,?,?,?,?,?,?)",
               (uid, cid, "youtube", time.time() - 7200, "public", "failed", time.time(), jid))
    publishing.cutoff_sweep()
    assert db.q("SELECT status FROM scheduled_posts WHERE id=?", (sid,), one=True)["status"] == "waiting"


def test_reads_the_channel_page_by_page(monkeypatch):
    item = lambda i, day: {"snippet": {"title": f"t{i}", "publishedAt": f"2027-01-0{day}T00:00:00Z", "resourceId": {"videoId": f"v{i}"}}}
    asked = []

    def get(url, params=None, headers=None, timeout=None):
        what = url.rsplit("/", 1)[1]
        asked.append(what)
        if what == "channels":
            return R(body={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})
        if what == "videos":
            return R(body={"items": [{"id": i, "status": {"uploadStatus": "processed"}} for i in params["id"].split(",")]})
        return R(body={"items": [item(3, 4)], "nextPageToken": "p"} if "pageToken" not in params else {"items": [item(2, 3), item(1, 1)], "nextPageToken": "q"})
    monkeypatch.setattr(publish.requests, "get", get)
    got = publish.youtube_sent_since("t", 1798848000)          # 2 January 2027
    assert [(v["id"], v["state"]) for v in got] == [("v3", "processed"), ("v2", "processed")]
    assert asked == ["channels", "playlistItems", "playlistItems", "videos"]
