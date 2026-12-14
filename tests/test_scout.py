"""Official-API scouting with the HTTP calls mocked: YouTube Data API and Kick's public API."""
import scout


class R:
    def __init__(self, j, code=200):
        self._j, self.status_code, self.text = j, code, str(j)

    def json(self):
        return self._j


def test_no_credentials_means_fall_back():
    assert scout.youtube({"handle": "x"}, {}, 999999) is None
    assert scout.kick({"handle": "x"}, {}) is None


def test_youtube_lists_only_streams(monkeypatch):
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        calls.append(url.rsplit("/", 1)[1])
        if url.endswith("channels"):
            assert params["forHandle"] == "@somecreator" and params["key"] == "K"
            return R({"items": [{"id": "UC1", "snippet": {"title": "Some Creator"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if url.endswith("playlistItems"):
            return R({"items": [{"contentDetails": {"videoId": v}} for v in ("a", "b", "c")]})
        return R({"items": [
            {"id": "a", "snippet": {"title": "Live now", "liveBroadcastContent": "live"}, "contentDetails": {"duration": "P0D"},
             "liveStreamingDetails": {"actualStartTime": "2026-12-14T10:00:00Z"}},
            {"id": "b", "snippet": {"title": "Old stream", "liveBroadcastContent": "none"}, "contentDetails": {"duration": "PT2H3M4S"},
             "liveStreamingDetails": {"actualStartTime": "2026-12-12T10:00:00Z", "actualEndTime": "2026-12-12T12:03:04Z"}},
            {"id": "c", "snippet": {"title": "A normal upload", "liveBroadcastContent": "none"}, "contentDetails": {"duration": "PT30S"}},
        ]})
    monkeypatch.setattr(scout.requests, "get", get)
    items, live, info = scout.youtube({"handle": "somecreator"}, {"yt_api_key": "K"}, 1)
    assert live is True and info["channel_id"] == "UC1"
    assert [i["ext_id"] for i in items] == ["a", "b"]
    assert items[1]["state"] == "replay" and items[1]["duration"] == 2 * 3600 + 3 * 60 + 4
    assert calls == ["channels", "playlistItems", "videos"]          # about 3 quota units


def test_youtube_quota_message(monkeypatch):
    monkeypatch.setattr(scout.requests, "get", lambda *a, **k: R({"error": {"message": "quotaExceeded"}}, 403))
    try:
        scout.youtube({"handle": "x"}, {"yt_api_key": "K"}, 1)
        assert False
    except scout.ScoutError as e:
        assert "quota" in str(e)


def test_kick_live_status(monkeypatch):
    scout._kick.update(tok=None, exp=0, key=None)
    monkeypatch.setattr(scout.requests, "post", lambda url, data=None, timeout=None: R({"access_token": "T", "expires_in": 3600}))

    def get(url, params=None, headers=None, timeout=None):
        assert params == {"slug": "streamer"} and headers["Authorization"] == "Bearer T"
        return R({"data": [{"slug": "streamer", "broadcaster_user_id": 42, "stream_title": "Big stream",
                            "stream": {"is_live": True, "start_time": "2026-12-14T09:00:00Z", "viewer_count": 1200}}]})
    monkeypatch.setattr(scout.requests, "get", get)
    k = scout.kick({"handle": "Streamer"}, {"kick_client_id": "id", "kick_client_secret": "sec"})
    assert k["live"] and k["title"] == "Big stream" and k["channel_id"] == "42" and k["viewers"] == 1200
