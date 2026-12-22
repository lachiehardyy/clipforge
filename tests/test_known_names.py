"""Hooks name streamers the way viewers know them, not by what friends call them on stream."""
import autopost
import captions
import db
import rules
from helpers import clip, me, project

CAMP = "$4,000 Fortnite Campaign: QuarterJade stream (Sydeon, QuarterJade, Masayoshi)"


def _names(creator, title, text, camp=CAMP):
    return {p["name"]: p["spoken"] for p in captions.people({"name": creator, "campaign_name": camp}, title, text)}


def test_a_first_name_counts_only_when_that_streamer_is_known_to_be_there():
    assert _names("QuarterJade", "party games", "Sydney, get in the car") == {"QuarterJade": [], "Sydeon": ["Sydney"]}
    assert _names("Sydeon", "mini games with john and jodi!!", "let's go") == {"Sydeon": [], "QuarterJade": []}
    assert "Masayoshi" not in _names("QuarterJade", "party games", "Sydney, get in the car")       # not in this clip
    for doubtful in ("Sydney Sweeney is here", "we flew to Sydney", "my Aunt Sydney called"):
        assert _names("QuarterJade", "party games", doubtful) == {"QuarterJade": []}
        assert _names("Sydeon", "party games", doubtful) == {"Sydeon": []}
    assert "Masayoshi" not in _names("QuarterJade", "party games", "John, get in the car")       # any John could be meant
    assert _names("Kai Cenat", "Sydney day 2", "Sydney is beautiful, John", camp="") == {"Kai Cenat": []}


def test_the_writer_is_told_and_what_slips_through_is_put_right():
    ppl = captions.people({"name": "QuarterJade", "campaign_name": CAMP}, "party games", "Sydney no way")
    assert 'people here say "Sydney", always write "Sydeon"' in captions.people_brief(ppl)
    cap = captions.use_known_names({"title": "No Way Sydney's Car Did That", "main": "Sydney was NOT ready", "alts": ["", "sydney"],
                                    "options": [{"text": "Wait for Sydney", "ok": True}], "tags": ["#a"]}, ppl)
    assert cap["title"] == "No Way Sydeon's Car Did That" and cap["main"] == "Sydeon was NOT ready"
    assert cap["options"] == [{"text": "Wait for Sydeon", "ok": True}] and cap["tags"] == ["#a"]
    assert captions.use_known_names({"title": "Sydney is hot"}, []) == {"title": "Sydney is hot"}


def test_a_campaign_videos_streamer_and_names_reach_the_check(client):
    uid = me(client)
    pid = project(uid)
    camp = db.x("INSERT INTO campaigns(user_id, name, created) VALUES(?,?,?)", (uid, CAMP, 1.0))
    db.update("projects", pid, campaign_id=camp, creator_name="QuarterJade", creator_id=None, title="party games")
    c = db.get_clip(clip(pid))
    c["transcript"] = "Sydney no way you hit that car"
    names = autopost.names_for(c)
    assert "Sydeon" in names and "QuarterJade" in names
    assert captions._hook_problem("no way Sydeon did that again", c["transcript"], names) == ""
    assert 'called "Sydney" in the transcript' in autopost.who_for(c)
    assert rules.context_for_project(db.get_project(pid))["creator"] is None
