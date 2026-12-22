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


POLLOS = {"name": "LosPollosTV - Videos sorted by Date", "handle": "lospollostv"}
SAID = "Wow, that's so cool. Alright, so, Louis, my game that I'm making. You ever seen that guy that restores broken PlayStations?"


def test_the_channels_own_streamer_is_on_camera():
    """Clip 240: "Marlon Dropped A Retro Gaming Bomb" on LosPollosTV's stream. Marlon is somebody else."""
    ppl = captions.people(POLLOS, "LATE NIGHT VIBES - NO INTRO", SAID)
    assert [(p["call"], p["role"]) for p in ppl] == [("LosPollosTV", "streamer")]
    brief, names = captions.people_brief(ppl, ""), captions.names_text(ppl, "")
    assert "The person on camera is LosPollosTV" in brief and "Marlon" not in brief + names
    assert captions._hook_problem("Marlon dropped a retro gaming bomb", SAID, names)
    assert captions._hook_problem("LosPollosTV dropped a retro gaming bomb", SAID, names) == ""
    assert captions.people({"handle": "marlon"}, "", "")[0]["call"] == "Marlon"


def test_no_streamer_goes_by_somebody_elses_name():
    """Every way of writing a name has to look like that name. The few that don't are their own channels."""
    own = {"PowerfulJRE", "JRE", "N3ON"}
    seen = {}
    for canon, (call, aliases) in captions.STREAMERS.items():
        full = "".join(ch for ch in canon.lower() if ch.isalnum())
        for a in {call, *aliases} - own:
            n = "".join(ch for ch in a.lower() if ch.isalnum())
            assert n in full or full in n or n[:4] in full or (a, canon) == ("Doc", "Dr Disrespect"), (a, canon)
            assert seen.setdefault(n, canon) == canon, a


def test_a_word_in_a_title_is_not_a_person():
    def who(title):
        return [p["call"] for p in captions.people(POLLOS, title, "")][1:]
    for title in ("Retro Speed Run", "MAX BET", "Case Opening w/ Max", "Late Night Vibes - No Intro", "Chill Stream With Chris"):
        assert who(title) == [], title
    assert who("KAI x SPEED") == ["Kai", "Speed"] and who("chess w/ Clix") == ["Clix"] and who("ft. Druski") == ["Druski"]
    ppl = captions.people(POLLOS, "", "xQc called me yesterday")
    assert "xQc (only talked about, may not be there" in captions.people_brief(ppl)
