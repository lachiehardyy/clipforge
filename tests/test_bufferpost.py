"""TikTok through Buffer: connecting, uploading, posting, the 5-hashtag limit, and sending YouTube posts on to TikTok.
A stand-in for Buffer's servers checks each request the way Buffer's documentation describes them."""
import base64
import json
import time
from pathlib import Path

import pytest
import requests

import bufferpost
import db
import pipeline
import publishing
from helpers import clip, me, project

KEY = "buf_key_1"
CAP = {"title": "Chat lost it 💀", "main": "Chat really lost it 💀", "post_title": "Chat Lost It",
       "tags": ["#gaming", "#trending", "#trend", "#fyp", "#foryoupage", "#viral", "#shorts", "#ytshorts", "#youtubeshorts"]}


class R:
    def __init__(self, code=200, body=None, headers=None):
        self.status_code, self._b, self.headers = code, body, headers or {}
        self.ok, self.text = code < 400, json.dumps(body)

    def json(self):
        if self._b is None:
            raise ValueError
        return self._b


class FakeBuffer:
    def __init__(self):
        self.channels = [{"id": "ch1", "name": "vyralix", "displayName": "VYR", "service": "tiktok", "isDisconnected": False, "isLocked": False},
                         {"id": "ch9", "name": "x", "displayName": "X", "service": "twitter", "isDisconnected": False, "isLocked": False}]
        self.uploads, self.posts, self.parts = [], [], []
        self.state = {"status": "sending"}
        self.upload_code, self.post_reply, self.post_raises = 201, None, None

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        if headers["Authorization"] != "Bearer " + KEY:
            return R(200, {"errors": [{"message": "no", "extensions": {"code": "UNAUTHORIZED"}}], "data": None})
        if url == bufferpost.UPLOADS:
            meta = dict(p.split(" ") for p in headers["Upload-Metadata"].split(","))
            assert base64.b64decode(meta["organizationId"]) == b"org1" and headers["Tus-Resumable"] == "1.0.0"
            if self.upload_code != 201:
                return R(self.upload_code, {})
            if data is None:
                return R(201, None, {"Location": "/uploads/abc"})
            got = data.read()
            assert len(got) == int(headers["Upload-Length"]) and headers["Content-Type"] == "application/offset+octet-stream"
            self.uploads.append(got)
            return R(201, {"id": "asset1", "type": "video", "status": "ready"})
        assert url == bufferpost.API
        q, v = json["query"], json["variables"]
        if "createPost" in q:
            if self.post_raises:
                raise self.post_raises
            self.posts.append(v["input"])
            return R(200, {"data": {"createPost": self.post_reply or {"__typename": "PostActionSuccess", "post": {"id": "p1"}}}})
        if "channels(" in q:
            assert v == {"input": {"organizationId": "org1"}}
            return R(200, {"data": {"channels": self.channels}})
        if "post(" in q:
            assert v == {"input": {"id": "p1"}}
            return R(200, {"data": {"post": {"id": "p1", "sentAt": None, "externalLink": None, "error": None, **self.state}}})
        return R(200, {"data": {"account": {"organizations": [{"id": "org1"}]}}})

    def patch(self, url, data=None, headers=None, timeout=None):
        assert url == "https://uploads.buffer.com/uploads/abc" and int(headers["Upload-Offset"]) == sum(map(len, self.parts))
        self.parts.append(data)
        return R(200, {"id": "big", "status": "ready"})


@pytest.fixture()
def buf(monkeypatch):
    f = FakeBuffer()
    monkeypatch.setattr(requests, "post", f.post)
    monkeypatch.setattr(requests, "patch", f.patch)
    # run jobs at once instead of in a thread
    monkeypatch.setattr(publishing, "_launch", lambda jid, uid, plat, c, opts: publishing._run(
        jid, uid, plat, str(Path(pipeline.DATA) / c["file"]), opts))
    for u in db.q("SELECT user_id FROM connections WHERE platform='tiktok'"):       # other tests' accounts
        db.delete_connection(u["user_id"], "tiktok")
    return f


def _connect(client, uid):
    r = client.post("/api/tiktok-buffer", json={"key": KEY})
    assert r.status_code == 200, r.text
    bufferpost._save_extra(uid, since=time.time() - 3600)
    return r.json()


def _on_youtube(uid, campaign_id=None, mode="auto_top", privacy="public", ago=60, **kw):
    p = Path(pipeline.DATA) / "projects/buf/clip.mp4"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"video" * 100)
    cid = clip(project(uid, campaign_id=campaign_id), cap=CAP, file="projects/buf/clip.mp4", qc={"ok": True}, **kw)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode, opts, url) VALUES(?,?,?,?,?,?,?,?)",
         (cid, uid, "youtube", "done", time.time() - ago, mode, json.dumps({"yt_privacy": privacy}), "https://youtube.com/shorts/a"))
    return cid


def _tt(cid):
    return db.q("SELECT * FROM publishes WHERE clip_id=? AND platform='tiktok' ORDER BY id DESC", (cid,))


def test_connect_checks_the_key_and_hides_it(client, buf):
    uid = me(client)
    assert client.post("/api/tiktok-buffer", json={"key": "wrong"}).status_code == 400
    s = _connect(client, uid)
    assert s["connected"] and s["account"] == "VYR" and KEY not in json.dumps(s)
    raw = db.q("SELECT access_token, extra FROM connections WHERE user_id=? AND platform='tiktok'", (uid,), one=True)
    assert KEY not in raw["access_token"] and KEY not in raw["extra"]
    tt = next(c for c in client.get("/api/connections").json() if c["platform"] == "tiktok")
    assert tt["connected"] and tt["via_buffer"]


def test_no_tiktok_several_or_signed_out(client, buf):
    tt = buf.channels[0]
    buf.channels = [buf.channels[1]]
    r = client.post("/api/tiktok-buffer", json={"key": KEY})
    assert r.status_code == 400 and "no TikTok" in r.json()["detail"]
    buf.channels = [tt, {**tt, "id": "ch2", "displayName": "Second"}]
    r = client.post("/api/tiktok-buffer", json={"key": KEY}).json()
    assert [c["name"] for c in r["choose"]] == ["VYR", "Second"] and not r["connected"]
    assert client.post("/api/tiktok-buffer", json={"key": KEY, "channel": "ch2"}).json()["account"] == "Second"
    buf.channels = [{**tt, "isDisconnected": True}]
    assert "signed out" in client.post("/api/tiktok-buffer", json={"key": KEY}).json()["detail"]


def test_youtube_post_goes_to_tiktok_once_with_link(client, buf):
    uid = me(client)
    _connect(client, uid)
    cid = _on_youtube(uid)
    bufferpost.sweep()
    job = _tt(cid)[0]
    assert job["status"] == "processing" and job["mode"] == "auto_tt" and len(buf.uploads) == 1
    p = buf.posts[0]
    assert (p["channelId"], p["mode"], p["schedulingType"], p["assets"]) == ("ch1", "shareNow", "automatic", [{"video": {"id": "asset1"}}])
    assert "metadata" not in p and p["text"] == "Chat really lost it 💀\n\n#explore #fyp #foryoupage #trending #foryou"
    now = time.time()
    buf.state = {"status": "sent", "sentAt": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(now))}
    bufferpost.check(_tt(cid)[0], now)                       # up, but no link yet
    db.update("publishes", job["id"], opts=json.dumps({**json.loads(job["opts"]), "asked": now}))
    buf.state = {"status": "sent", "sentAt": None, "externalLink": "https://www.tiktok.com/@v/video/1"}
    bufferpost.sweep(now + 120)
    job = _tt(cid)[0]
    assert job["status"] == "done" and job["url"].endswith("/video/1")
    bufferpost.sweep(now + 5000)
    assert len(_tt(cid)) == 1 and len(buf.posts) == 1        # never twice


def test_what_is_left_out(client, buf):
    uid = me(client)
    _connect(client, uid)
    c1 = client.post("/api/campaigns", json={"name": "YT only", "platforms": "YouTube Shorts"}).json()
    out = [_on_youtube(uid, privacy="private"), _on_youtube(uid, mode="manual"), _on_youtube(uid, ago=7200),
           _on_youtube(uid, campaign_id=c1["id"]), _on_youtube(uid, decision="rejected")]
    by_hand = _on_youtube(uid)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
         (by_hand, uid, "tiktok", "done", time.time(), "by_hand"))
    bufferpost.sweep()
    assert not any(_tt(c) for c in out) and buf.posts == []
    ok = _on_youtube(uid)
    client.put("/api/settings", json={"tt_auto": "0"})
    bufferpost.sweep()
    assert not _tt(ok)
    client.put("/api/settings", json={"tt_auto": "1"})
    bufferpost.sweep()
    assert _tt(ok)
    second = _on_youtube(uid)
    bufferpost.sweep()                                       # 10 minutes apart
    assert not _tt(second)
    db.x("UPDATE publishes SET created=created-700 WHERE clip_id=? AND platform='tiktok'", (ok,))
    for _ in range(14):
        db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, mode) VALUES(?,?,?,?,?,?)",
             (ok, uid, "tiktok", "done", time.time() - 7200, "auto_tt"))
    bufferpost.sweep()                                       # 15 in 24 hours
    assert not _tt(second)


def test_campaign_clip_is_labelled_and_tracked(client, buf):
    uid = me(client)
    _connect(client, uid)
    camp = client.post("/api/campaigns", json={"name": "Paid", "hashtags": "#TJR"}).json()
    cid = _on_youtube(uid, campaign_id=camp["id"])
    db.update("clips", cid, cap=json.dumps({**CAP, "tags": CAP["tags"] + ["#TJR"]}))
    bufferpost.sweep()
    assert buf.posts[0]["metadata"] == {"tiktok": {"isBrandedContent": True}} \
        and buf.posts[0]["text"].endswith("\n\n#TJR #explore #fyp #foryoupage #trending")
    sent = time.time() - 90
    buf.state = {"status": "sent", "externalLink": "https://www.tiktok.com/@v/video/2",
                 "sentAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(sent))}
    bufferpost.sweep(time.time() + 60)
    s = db.q("SELECT * FROM submissions WHERE clip_id=? AND platform='tiktok'", (cid,), one=True)
    assert s["status"] == "posted" and s["post_url"].endswith("/2") and abs(s["posted_at"] - sent) < 2
    db.x("DELETE FROM submissions WHERE clip_id=?", (cid,))  # reminder tests elsewhere look at every submission


def test_sign_in_problem_stops_and_recovers(client, buf):
    uid = me(client)
    _connect(client, uid)
    cid = _on_youtube(uid)
    buf.channels[0]["isDisconnected"] = True
    bufferpost.sweep()
    assert _tt(cid)[0]["status"] == "error" and buf.posts == [] and buf.uploads == []
    assert "signed out" in client.get("/api/tiktok-buffer").json()["problem"]
    bufferpost.sweep()
    assert len(_tt(cid)) == 1                                # not hammered
    told = db.q("SELECT text FROM notifications WHERE user_id=? AND text LIKE 'TikTok posting has stopped%'", (uid,))
    assert len(told) == 1
    buf.channels[0]["isDisconnected"] = False
    assert client.post("/api/tiktok-buffer", json={"key": ""}).json()["problem"] is None      # "Check again"
    bufferpost.sweep()
    assert _tt(cid)[0]["status"] == "processing" and len(buf.posts) == 1


def test_blocked_by_tiktok_pauses_keeps_the_clip_and_sends_it_later(client, buf):
    uid = me(client)
    _connect(client, uid)
    cid = _on_youtube(uid)
    now = time.time()
    bufferpost.sweep(now)
    buf.state = {"status": "error", "error": {"message": "TikTok is not allowing this post to publish due to the TikTok "
                                                         "account being banned."}}
    bufferpost.sweep(now + 60)
    assert _tt(cid)[0]["status"] == "error" and "TikTok isn't letting" in client.get("/api/tiktok-buffer").json()["problem"]
    assert bufferpost.waiting(uid, cid)                      # so its video stays
    bufferpost.sweep(now + 3 * 3600)
    assert len(buf.posts) == 1                               # paused, not hammered
    bufferpost.sweep(now + 7 * 3600)
    assert len(buf.posts) == 2 and client.get("/api/tiktok-buffer").json()["problem"]     # not over until TikTok takes one
    buf.state = {"status": "sent", "externalLink": "https://www.tiktok.com/@v/video/9"}
    bufferpost.sweep(now + 7 * 3600 + 120)
    assert _tt(cid)[0]["status"] == "done" and client.get("/api/tiktok-buffer").json()["problem"] is None
    told = db.q("SELECT 1 FROM notifications WHERE user_id=? AND text LIKE 'TikTok posting has stopped%'", (uid,))
    assert len(told) == 1


def test_over_tiktoks_daily_limit_waits_and_sends_it_later(client, buf):
    import schema
    uid = me(client)
    _connect(client, uid)
    cid = _on_youtube(uid)
    now = time.time()
    bufferpost.sweep(now)
    buf.state = {"status": "error", "error": {"message": "This post would go over this channel's daily posting limit, so it "
                                                         "wasn't published. To publish it, retry it on another day"}}
    bufferpost.sweep(now + 60)
    assert _tt(cid)[0]["status"] == "error" and bufferpost.waiting(uid, cid)
    assert client.get("/api/tiktok-buffer").json()["problem"] is None       # nothing for you to do
    bufferpost.sweep(now + 3600)
    assert len(buf.posts) == 1
    bufferpost.sweep(now + 3 * 3600)
    assert len(buf.posts) == 2
    db.update("publishes", _tt(cid)[0]["id"], status="error", stage="buffer", message="TikTok didn't take it: daily posting limit")
    assert not bufferpost.waiting(uid, cid)                  # one refused before this version
    schema._m42_tiktok_day_full()
    assert bufferpost.waiting(uid, cid)


def test_failures(client, buf):
    uid = me(client)
    _connect(client, uid)
    cid = _on_youtube(uid)
    buf.upload_code = 503                                    # nothing posted yet: tried again later
    bufferpost.sweep()
    job = _tt(cid)[0]
    assert job["status"] == "retrying"
    buf.upload_code = 201
    publishing.retry_sweep(time.time() + 120)
    assert _tt(cid)[0]["status"] == "processing"
    buf.state = {"status": "error", "error": {"message": "Video too short"}}
    bufferpost.sweep(time.time() + 60)
    assert _tt(cid)[0]["status"] == "error" and "too short" in _tt(cid)[0]["message"]
    bufferpost.sweep(time.time() + 3000)
    assert len(_tt(cid)) == 1                                # a refused clip isn't sent again and again
    c2, buf.upload_code = _on_youtube(uid), 415
    db.x("UPDATE publishes SET created=created-700 WHERE clip_id=? AND platform='tiktok'", (cid,))
    bufferpost.sweep()
    bufferpost.sweep()
    assert [j["status"] for j in _tt(c2)] == ["error"]
    c3, buf.upload_code = _on_youtube(uid), 201              # cut off while asking to post: may be up, never repeated
    db.x("UPDATE publishes SET created=created-700 WHERE clip_id=? AND platform='tiktok'", (c2,))
    buf.post_raises = requests.Timeout("slow")
    bufferpost.sweep()
    assert _tt(c3)[0]["status"] == "error" and "may or may not" in _tt(c3)[0]["message"]


def test_phone_stays_quiet_about_tiktok(client, buf, monkeypatch):
    import alerts
    sent = []
    monkeypatch.setattr(alerts, "push", lambda *a, **k: sent.append(a))
    uid = me(client)
    client.put("/api/settings", json={"phone_alerts": "1"})
    _connect(client, uid)
    _on_youtube(uid)
    bufferpost.sweep()
    buf.state = {"status": "sent", "externalLink": "https://www.tiktok.com/@v/video/3"}
    bufferpost.sweep(time.time() + 60)
    assert sent == [] and db.q("SELECT 1 FROM notifications WHERE user_id=? AND text LIKE '%to TikTok.%'", (uid,))


def test_big_file_goes_in_parts(buf, tmp_path, monkeypatch):
    monkeypatch.setattr(bufferpost, "PART", 1000)
    f = tmp_path / "big.mp4"
    f.write_bytes(bytes(range(250)) * 10)
    assert bufferpost.upload(KEY, "org1", str(f)) == "big"
    assert [len(p) for p in buf.parts] == [1000, 1000, 500] and b"".join(buf.parts) == f.read_bytes()


def test_tiktok_gets_its_own_hashtags_after_the_campaigns():
    a = bufferpost.auto_caption
    assert a("Wild 💀\n\nCredit @x\n\n#gaming #shorts") == "Wild 💀\n\nCredit @x\n\n#explore #fyp #foryoupage #trending #foryou"
    assert a("Wild #TJR #FYP", ["#tjr", "#fyp"]).split("\n\n") == ["Wild", "#TJR #FYP #explore #foryoupage #trending"]
    assert a("Wild", ["#a", "#b", "#c", "#d", "#e"]) == "Wild\n\n#a #b #c #d #e"
    long = a("word " * 900, ["#ad"])
    assert len(long) <= 2200 and long.endswith("#ad #explore #fyp #foryoupage #trending")


def test_caption_fits_tiktok():
    t = bufferpost.fit_caption("Wild #shorts #ytshorts #trending #trend #viral #fyp #foryoupage #gaming #TJR", ["#tjr"])
    assert set(t.split()[1:]) == {"#TJR", "#gaming", "#fyp", "#viral", "#trending"}
    assert bufferpost.fit_caption("Hi #a #b") == "Hi #a #b"
    long = bufferpost.fit_caption("word " * 900 + "#a #b")
    assert len(long) <= 2200 and long.endswith("#a #b")


def test_the_size_limit_leaves_what_tiktok_still_needs(client, buf, monkeypatch):
    import storage
    uid = me(client)
    _connect(client, uid)
    waits, gone, let_go = _on_youtube(uid), _on_youtube(uid), _on_youtube(uid)
    done = _on_youtube(uid)
    db.x("INSERT INTO publishes(clip_id, user_id, platform, status, created, updated) VALUES(?,?,?,?,?,?)",
         (done, uid, "tiktok", "done", time.time(), time.time()))
    for c, why in ((gone, "posted"), (let_go, "let_go")):
        db.update("clips", c, file=None, cleared=time.time(), cleared_why=why, let_go=time.time() if why == "let_go" else None)
    monkeypatch.setattr(storage, "settings", lambda: {**storage.DEFAULTS, "storage_cap_gb": "0.000000001"})
    monkeypatch.setattr(storage, "_busy", lambda: False)
    storage.tidy()
    assert db.get_clip(waits)["file"] and not db.get_clip(done)["file"]
    # one that lost its video before TikTok had it is made again, once
    made = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, cid, prio=5: made.append(cid))
    conn = bufferpost.connection(uid)
    bufferpost._remake_lost(uid, conn, time.time())
    bufferpost._remake_lost(uid, conn, time.time())
    assert made == [gone] and db.get_clip(gone)["status"] == "queued"
