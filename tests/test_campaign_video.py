"""A campaign can be about one chosen video (paste its link) and only a stretch of it (start and end times), instead of
every video its creators post. That video is clipped straight away, only inside the window, whatever its release date."""
import json
import time

import pytest

import campaigns
import db
import monitor
import pipeline
from helpers import me

VID = "https://www.youtube.com/watch?v=abcDEF12345"


@pytest.fixture()
def started(monkeypatch):
    got = []
    monkeypatch.setattr(pipeline, "submit", lambda fn, *a, prio=1: got.append(a[0]) or True)
    return got


def test_parse_clock():
    assert campaigns.parse_clock("1:02:03") == 3723
    assert campaigns.parse_clock("45:10") == 2710
    assert campaigns.parse_clock("95") == 95
    assert campaigns.parse_clock("1h2m3s") == 3723
    assert campaigns.parse_clock("2m") == 120
    assert campaigns.parse_clock("") is None and campaigns.parse_clock(None) is None
    with pytest.raises(ValueError):
        campaigns.parse_clock("soon")
    assert campaigns.url_start("https://youtu.be/abcDEF12345?t=754") == 754
    assert campaigns.url_start("https://www.twitch.tv/videos/123456?t=1h2m3s") == 3723
    assert campaigns.url_start(VID) is None


def test_campaign_video_is_clipped_once_in_its_window(client, started):
    r = client.post("/api/campaigns", json={"name": "One vid", "hashtags": "#TJR", "min_len": 20, "max_len": 60,
                                            "video_url": VID, "video_from": "1:00:00", "video_to": "1:30:00"})
    assert r.status_code == 200, r.text
    camp = r.json()
    assert camp["video_from"] == 3600 and camp["video_to"] == 5400
    pid = camp["video_project"]["id"]
    assert started == [pid]
    p = db.get_project(pid)
    o = json.loads(p["options"])
    assert p["campaign_id"] == camp["id"] and p["source"] == VID
    assert o["range_start"] == 3600 and o["range_end"] == 5400 and o["max_len"] == 60
    # saving again without changing the video or window doesn't start it again
    client.patch(f"/api/campaigns/{camp['id']}", json={"name": "One video", "video_url": VID,
                                                       "video_from": "1:00:00", "video_to": "1:30:00"})
    assert started == [pid]
    # a different window is a new job
    camp2 = client.patch(f"/api/campaigns/{camp['id']}", json={"video_url": VID, "video_from": "2:00:00",
                                                               "video_to": ""}).json()
    assert len(started) == 2 and camp2["video_project"]["id"] == started[1]
    o2 = json.loads(db.get_project(started[1])["options"])
    assert o2["range_start"] == 7200 and o2["range_end"] == 0


def test_start_time_from_link_and_bad_input(client, started):
    camp = client.post("/api/campaigns", json={"name": "Linked", "video_url": VID + "&t=600", "video_from": ""}).json()
    assert camp["video_from"] == 600
    camp = client.post("/api/campaigns", json={"name": "Linked2", "video_url": VID + "&t=1h"}).json()
    assert camp["video_from"] == 3600
    assert client.post("/api/campaigns", json={"name": "x", "video_url": "https://www.youtube.com/@someone"}).status_code == 400
    assert client.post("/api/campaigns", json={"name": "x", "video_url": VID, "video_from": "10:00",
                                               "video_to": "10:10"}).status_code == 400
    assert client.post("/api/campaigns", json={"name": "x", "video_url": VID, "video_from": "later"}).status_code == 400


def test_old_video_is_still_clipped(client, started):
    """The 16 December cut-off is for automatic tracking only: a video you chose for a campaign is clipped anyway."""
    camp = client.post("/api/campaigns", json={"name": "Old", "video_url": "https://www.twitch.tv/videos/987654321"}).json()
    assert camp["video_project"] and len(started) == 1


def test_creators_on_a_one_video_campaign_are_not_auto_clipped(client, started):
    uid = me(client)
    camp = client.post("/api/campaigns", json={"name": "Solo", "video_url": VID}).json()
    started.clear()
    cid = db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, campaign_id, created) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (uid, "s", "youtube", "@s", "https://www.youtube.com/@s", "active", 1,
                                              camp["id"], time.time()))
    db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, found) "
         "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, "youtube", "zzzOther123", "https://www.youtube.com/watch?v=zzzOther123",
                                         "other", time.time(), 7200, "replay", "found", time.time()))
    assert campaigns.one_video(camp["id"], uid)
    assert monitor.queue_found(uid) == [] and started == []
    client.patch(f"/api/campaigns/{camp['id']}", json={"video_url": ""})       # back to tracking every video
    assert not campaigns.one_video(camp["id"], uid)
    assert len(monitor.queue_found(uid)) == 1
