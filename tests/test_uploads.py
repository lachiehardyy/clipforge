"""Podcasters (Theo Von, Joe Rogan) don't stream: they upload. ClipForge reads both a YouTube channel's Streams and
Videos tabs, works out what each channel posts, and clips uploads exactly like finished streams."""
import time

import db
import engine
import monitor
import scout
from helpers import me

DAY = 1797465600       # 2026-12-17 00:00 UTC


def _creator(uid, handle):
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created) VALUES(?,?,?,?,?,?,?,?)",
               (uid, handle, "youtube", "@" + handle, f"https://www.youtube.com/@{handle}", "active", 1, time.time()))
    return db.q("SELECT * FROM creators WHERE id=?", (cid,), one=True)


def test_upload_only_channel_is_found_and_marked_videos(client, monkeypatch):
    uid = me(client)
    c = _creator(uid, "podguy")
    monkeypatch.setattr(scout, "youtube", lambda *a: None)

    def fake(url, opts, limit=150):
        if url.endswith("/streams"):
            raise RuntimeError("ERROR: [youtube:tab] @podguy: This channel does not have a streams tab")
        if url.endswith("/videos"):
            return {"channel_id": "UCpod", "channel": "Pod Guy",
                    "entries": [{"id": "ep1xxxxxxxx", "url": "https://www.youtube.com/watch?v=ep1xxxxxxxx"}]}
        return {"id": "ep1xxxxxxxx", "title": "Episode 1", "duration": 5400, "timestamp": DAY,
                "live_status": "not_live", "webpage_url": "https://www.youtube.com/watch?v=ep1xxxxxxxx"}
    monkeypatch.setattr(engine, "extract_limited", fake)
    items, live, info = monitor.list_streams(c, db.get_settings(uid))
    assert not live and info["name"] == "Pod Guy"
    assert [(i["ext_id"], i["state"], i["kind"]) for i in items] == [("ep1xxxxxxxx", "replay", "video")]
    assert monitor.posts_kind(items) == "videos"
    row = monitor._upsert(c, items[0])
    assert row["kind"] == "video" and row["state"] == "replay"
    st = db.get_settings(uid)
    assert [r["id"] for r in monitor.to_clip(c, [row], st)] == [row["id"]]      # clipped like a finished stream


def test_both_tabs_merged_and_one_tab_failing_is_not_an_error(client, monkeypatch):
    uid = me(client)
    c = _creator(uid, "mixed")
    monkeypatch.setattr(scout, "youtube", lambda *a: None)

    def fake(url, opts, limit=150):
        if url.endswith("/streams"):
            return {"channel_id": "UCm", "entries": [{"id": "strmxxxxxxx", "url": "https://www.youtube.com/watch?v=strmxxxxxxx"}]}
        if url.endswith("/videos"):
            return {"channel_id": "UCm", "entries": [{"id": "strmxxxxxxx", "url": "https://www.youtube.com/watch?v=strmxxxxxxx"},
                                                    {"id": "vidxxxxxxxx", "url": "https://www.youtube.com/watch?v=vidxxxxxxxx"}]}
        vid = url.rsplit("=", 1)[1]
        return {"id": vid, "title": vid, "duration": 4000, "timestamp": DAY + (100 if vid.startswith("v") else 0),
                "live_status": "was_live" if vid.startswith("s") else "not_live"}
    monkeypatch.setattr(engine, "extract_limited", fake)
    items, _, _ = monitor.list_streams(c, db.get_settings(uid))
    assert [(i["ext_id"], i["kind"]) for i in items] == [("vidxxxxxxxx", "video"), ("strmxxxxxxx", "stream")]
    assert monitor.posts_kind(items) == "both"
    assert monitor.posts_kind([], "videos") == "videos"


def test_youtube_api_keeps_ordinary_uploads(monkeypatch):
    monkeypatch.setattr(scout, "_yt_auth", lambda *a: ({"key": "k"}, {}))

    def get(path, params, auth):
        if path == "channels":
            return {"items": [{"id": "UCx", "snippet": {"title": "X"}, "contentDetails": {"relatedPlaylists": {"uploads": "UUx"}}}]}
        if path == "playlistItems":
            return {"items": [{"contentDetails": {"videoId": "a"}}, {"contentDetails": {"videoId": "b"}}]}
        return {"items": [
            {"id": "a", "snippet": {"title": "Episode", "liveBroadcastContent": "none", "publishedAt": "2026-12-16T18:00:00Z"},
             "contentDetails": {"duration": "PT1H32M"}},
            {"id": "b", "snippet": {"title": "Stream", "liveBroadcastContent": "none", "publishedAt": "2026-12-15T18:00:00Z"},
             "contentDetails": {"duration": "PT3H"}, "liveStreamingDetails": {"actualStartTime": "2026-12-15T10:00:00Z"}}]}
    monkeypatch.setattr(scout, "_yt_get", get)
    items, live, _ = scout.youtube({"handle": "x"}, {}, 1)
    assert [(i["ext_id"], i["kind"], i["state"], i["duration"]) for i in items] == [
        ("a", "video", "replay", 5520), ("b", "stream", "replay", 10800)]
