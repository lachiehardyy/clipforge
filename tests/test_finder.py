"""Add a streamer by name: their real channels are added, fan pages and impostors never are, and a stream broadcast on
several of their channels at once is clipped once."""
import json
import time

import pytest

import db
import finder
import livewatch
import monitor
from helpers import me

NOW = time.time()


def acc(plat, handle, name=None, followers=0, verified=False, cid=None, links=(), last=NOW - 86400, live=False):
    return finder._acc(plat, handle, name or handle, followers, verified, cid, links, last, live)


def pick(out, sure=True):
    return [(a["platform"], a["handle"]) for a in out if a["sure"] is sure]


def kai():
    return [acc("kick", "kaicenat", "KaiCenat", 900_000, True),
            acc("twitch", "kaicenat", "KaiCenat", 19_000_000, True, "641972806", ["https://www.youtube.com/@KaiCenatLive"]),
            acc("youtube", "KaiCenat", "Kai Cenat", 7_000_000, True, "UC" + "a" * 22),
            acc("youtube", "KaiCenatLive", "Kai Cenat Live", 9_000_000, True, "UC" + "b" * 22),
            acc("youtube", "KaiCenatClips", "Kai Cenat Clips", 2_000_000, True, "UC" + "c" * 22),
            acc("youtube", "kaicenatfans", "Kai Cenat", 40_000, False, "UC" + "d" * 22)]


def test_names():
    assert finder.split_names("Kai Cenat, Speed\n- xQc\n\nkai cenat") == ["Kai Cenat", "Speed", "xQc"]
    assert finder.who("speed")[0] == "IShowSpeed" and "Speed" not in finder.who("speed")[1]
    assert finder.who("Some Newguy") == ("Some Newguy", ["Some Newguy"])


def test_real_channels_are_sure_and_fan_pages_are_not():
    name, spell = finder.who("kai cenat")
    out = finder.decide(kai(), name, spell)
    assert pick(out) == [("kick", "kaicenat"), ("twitch", "kaicenat"), ("youtube", "@KaiCenat"), ("youtube", "@KaiCenatLive")]
    assert not any("Clips" in a["name"] or "fans" in a["handle"] for a in out)


def test_unverified_or_rivalled_names_wait_for_you():
    out = finder.decide([acc("kick", "newstreamer", "NewStreamer", 500_000)], "New Streamer", ["New Streamer"])
    assert pick(out) == [] and pick(out, False) == [("kick", "newstreamer")]
    two = [acc("youtube", "bigname", "Big Name", 900_000, True, "UC" + "1" * 22),
           acc("youtube", "bigname2", "Big Name", 400_000, True, "UC" + "2" * 22)]
    assert pick(finder.decide(two, "Big Name", ["Big Name"])) == []


def test_short_common_name_needs_proof():
    lacy = [acc("twitch", "lacy", "Lacy", 900_000, True, "9"), acc("youtube", "lacy", "Lacy", 300_000, True, "UC" + "3" * 22)]
    assert pick(finder.decide(lacy, "Lacy", ["Lacy"])) == []
    # two verified channels that link to each other
    lacy[0]["links"] = ["https://youtube.com/@lacy?sub=1"]
    assert pick(finder.decide(lacy, "Lacy", ["Lacy"])) == [("twitch", "lacy"), ("youtube", "@lacy")]


def test_link_to_someone_else_proves_nothing():
    a = [acc("twitch", "bigstreamer", "BigStreamer", 900_000, True, "1", ["https://kick.com/hisfriend", "https://youtube.com/watch?v=x"]),
         acc("kick", "hisfriend", "HisFriend", 900_000, True)]
    assert pick(finder.decide(a, "Big Streamer", ["Big Streamer"])) == [("twitch", "bigstreamer")]


def test_a_channel_left_behind_is_not_added():
    old = [acc("twitch", "bigstreamer", "BigStreamer", 900_000, True, "1", last=NOW - 400 * 86400)]
    out = finder.decide(old, "Big Streamer", ["Big Streamer"])
    assert pick(out) == [] and "no stream since" in out[0]["why"]


def test_unreachable_platform_is_not_called_missing(monkeypatch):
    def down(*a):
        raise RuntimeError("HTTP 403")
    monkeypatch.setattr(finder, "kick_channel", down)
    monkeypatch.setattr(finder, "kick_search", down)
    monkeypatch.setattr(finder, "youtube_search", lambda n: [a for a in kai() if a["platform"] == "youtube"])
    monkeypatch.setattr(finder, "twitch_search", lambda n: [])
    monkeypatch.setattr(finder, "twitch_logins", lambda l: [a for a in kai() if a["platform"] == "twitch"])
    r = finder.find("Kai Cenat")
    assert r["failed"] == ["kick"] and ("twitch", "kaicenat") in pick(r["accounts"])


@pytest.fixture()
def found(monkeypatch):
    def go(accounts, name="Kai Cenat", failed=()):
        n, spell = finder.who(name)
        monkeypatch.setattr(finder, "find", lambda q: {"name": n, "accounts": finder.decide(accounts, n, spell), "failed": list(failed)})
    return go


def test_adding_by_name(client, found):
    uid = me(client)
    camp = client.post("/api/campaigns", json={"name": "Kai campaign"}).json()["id"]
    old = client.post("/api/creators", json={"name": "youtube.com/@KaiCenatLive", "campaign_id": camp}).json()
    db.update("creators", old["id"], instructions="skip ads")
    found(kai())
    r = client.post("/api/creators/by-name", json={"name": "Kai Cenat"}).json()
    assert [a["platform"] for a in r["added"]] == ["kick", "twitch", "youtube"]
    assert [a["handle"] for a in r["already"]] == ["@KaiCenatLive"]
    rows = db.q("SELECT * FROM creators WHERE user_id=?", (uid,))
    assert len(rows) == 4 and {c["person"] for c in rows} == {"kaicenat"}
    assert {c["campaign_id"] for c in rows} == {camp} and {c["instructions"] for c in rows} == {"skip ads"}
    assert {c["handle"]: c["track"] for c in rows if c["platform"] == "youtube"} == {"@KaiCenatLive": None, "@KaiCenat": "streams"}
    again = client.post("/api/creators/by-name", json={"name": "Kai Cenat"}).json()
    assert again["added"] == [] and len(again["already"]) == 4


def test_unsure_channel_is_only_added_when_picked(client, found):
    found([acc("kick", "newguy", "NewGuy", 5000)], "NewGuy", ["twitch"])
    r = client.post("/api/creators/by-name", json={"name": "NewGuy"}).json()
    assert r["added"] == [] and r["failed"] == ["twitch"] and r["missing"] == ["youtube"]
    assert db.q("SELECT COUNT(*) AS n FROM creators WHERE user_id=?", (me(client),), one=True)["n"] == 0
    c = client.post("/api/creators", json={"name": r["maybe"][0]["url"], "person": r["person"]}).json()
    assert c["platform"] == "kick" and c["handle"] == "newguy"
    assert client.post("/api/creators/by-name", json={"name": "a, b"}).status_code == 400
    assert client.post("/api/creators/by-name", json={"name": "kick.com/newguy"}).status_code == 400


def _two(uid):
    ids = [db.x("INSERT INTO creators(user_id, name, platform, handle, url, status, auto, created, person) VALUES(?,?,?,?,?,?,?,?,?)",
                (uid, "Guy", p, "guy", f"https://{p}/guy", "active", 1, NOW, "guy")) for p in ("kick", "twitch")]
    return ids


def _stream(uid, cid, plat, started, dur=7200):
    return db.x("INSERT INTO streams(user_id, creator_id, platform, ext_id, url, title, started, duration, state, status, kind) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (uid, cid, plat, f"{plat}{started}", "https://x/" + plat, "S", started, dur, "replay",
                                                  "found", "stream"))


def test_same_stream_on_two_platforms_is_clipped_once(client, monkeypatch):
    import pipeline
    monkeypatch.setattr(pipeline, "submit", lambda *a, **k: True)
    uid = me(client)
    kick, tw = _two(uid)
    a, b = _stream(uid, kick, "kick", NOW - 9000), _stream(uid, tw, "twitch", NOW - 8900)
    other = _stream(uid, tw, "twitch", NOW - 90000)
    assert monitor.queue_stream(a)
    assert monitor.queue_stream(b) is None
    assert db.q("SELECT status FROM streams WHERE id=?", (b,), one=True)["status"] == "same_stream"
    assert monitor.queue_stream(other)                       # a different day's stream still counts
    assert monitor.queue_stream(b, manual=True)              # and you can still ask for it yourself


def test_watched_live_on_one_platform_covers_the_other(client):
    uid = me(client)
    kick, tw = _two(uid)
    t0 = NOW - 8000
    db.x("INSERT INTO live_sessions(user_id, kind, source, creator_id, threshold, state, created, updated, ended) "
         "VALUES(?,?,?,?,?,?,?,?,?)", (uid, "creator", "x", kick, 58, "done", t0, t0 + 7200, t0 + 7200))
    s = db.q("SELECT * FROM streams WHERE id=?", (_stream(uid, tw, "twitch", t0),), one=True)
    assert livewatch.replay_plan(s, {})["skip"]


def test_kick_answer_is_read(monkeypatch):
    monkeypatch.setattr(finder, "_kick_get", lambda u: json.loads(json.dumps({
        "id": 5, "slug": "guy", "followers_count": "12345", "verified": True, "user": {"username": "Guy", "youtube": "@guyyt"},
        "livestream": None})))
    k = finder.kick_channel("guy")
    assert (k["followers"], k["verified"], k["live"]) == (12345, True, False)
    assert finder.link_target(k["links"][0]) == ("youtube", "guyyt")


def test_lookalikes_are_hidden_and_common_nicknames_ask(monkeypatch):
    a = kai() + [acc("kick", "kaicenattv", "KaiCenatTV", 2051), acc("youtube", "KaiCenatCIips", "KaiCenatCIips", 422_000, True, "UC" + "e" * 22)]
    a[0]["verified"] = False
    a[0]["followers"] = 2051                                  # really on Kick: someone using the name
    out = finder.decide(a, *finder.who("kai cenat"))
    assert not any(x["platform"] == "kick" or "CIips" in x["name"] for x in out)
    big = [acc("twitch", "plaqueboymax", "plaqueboymax", 2_800_000, True, "1")]
    for f, v in {"kick_channel": None, "kick_search": [], "youtube_search": [], "twitch_search": [], "twitch_logins": big}.items():
        monkeypatch.setattr(finder, f, lambda *_, v=v: v)
    assert pick(finder.find("plaqueboymax")["accounts"]) and not pick(finder.find("max")["accounts"])


def test_known_star_with_a_short_name():
    a = [acc("twitch", "jynxzi", "Jynxzi", 11_000_000, True, "1"), acc("youtube", "MoreJynxzi", "More Jynxzi", 2_000_000, True, "UC" + "1" * 22)]
    assert pick(finder.decide(a, "Jynxzi", ["Jynxzi"])) == [("twitch", "jynxzi")]
    duke = finder.decide([acc("twitch", "duke", "Duke", 3_000_000, True, "2")], *finder.who("duke dennis"))
    assert [(x["handle"], x["sure"]) for x in duke] == [("duke", False)]


def test_a_channel_you_already_know_vouches_for_its_links():
    a = [acc("twitch", "lacy", "Lacy", 2_000, False, "9", ["https://youtube.com/@lacy"]),
         acc("youtube", "lacy", "Lacy", 3_000, False, "UC" + "3" * 22), acc("kick", "lacy", "Lacy", 5_000)]
    out = finder.decide(a, "Lacy", ["Lacy"], [("twitch", "lacy")])
    assert pick(out) == [("twitch", "lacy"), ("youtube", "@lacy")]
