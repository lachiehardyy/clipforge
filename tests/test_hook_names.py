"""Hooks name the streamer and guests ("No way Kai said that to Speed 😭"), tease the payoff instead of repeating a
line, and Claude writes them when an Anthropic API key is saved (the local AI takes over when it can't)."""
import captions
import claudewriter
import localai

T = ("Yo why you looking at me like that. Bro you smell like outside. I been outside all day bro, I just came from the "
     "gym. Nah chat he really smell like outside. That's crazy bro I'm going home. Sit down sit down I'm playing.")
KAI = {"name": "Kai Cenat", "handle": "kaicenat"}
TITLE = "SPEED PULLED UP TO THE STREAM 😭 ft IShowSpeed"


def _reply(texts, best=1):
    return {"what_happens": "Kai roasted Speed.", "options": [{"text": t, "kind": "funny"} for t in texts],
            "top3": [1, 2, 3], "best": best, "niche": "irl"}


def test_streamer_and_guest_found_from_creator_and_stream_title():
    ppl = captions.people(KAI, TITLE, T)
    assert [(p["name"], p["call"], p["role"]) for p in ppl] == [("Kai Cenat", "Kai", "streamer"),
                                                                ("IShowSpeed", "Speed", "guest")]


def test_everyday_words_are_not_taken_for_streamers_from_speech_alone():
    ppl = captions.people({"name": "Some Podcast"}, "Episode 12", "I need more Speed and a Case of water, Duke said hi")
    assert [p["name"] for p in ppl] == ["Some Podcast"]
    # but a name that can't be an ordinary word counts when it's said
    ppl = captions.people({"name": "Some Podcast"}, "Episode 12", "bro I was with IShowSpeed yesterday")
    assert [p["call"] for p in ppl] == ["Some Podcast", "Speed"]


def test_named_hook_passes_even_when_names_are_not_said(monkeypatch):
    prompts = []

    def fake(host, model, prompt, **k):
        prompts.append(prompt)
        return _reply(["No way Kai said that to Speed 😭", "Speed was NOT ready 💀", "Wait for Speed's reaction 😭"])
    monkeypatch.setattr(localai, "ask", fake)
    cap = captions.generate(T, "", "h", "writer", creator=KAI, source_title=TITLE)
    assert cap["main"] == "No way Kai said that to Speed 😭" and cap["people"] == ["Kai", "Speed"]
    assert 'Kai Cenat (the streamer' in prompts[0] and 'call them "Speed"' in prompts[0] and TITLE in prompts[0]
    assert "make someone watch to the END" in prompts[0]
    # without knowing who's in it, the same names are made up and dropped
    monkeypatch.setattr(localai, "ask", lambda *a, **k: _reply(["No way Kai said that to Speed 😭", "Bro got roasted 💀"]))
    cap = captions.generate(T, "", "h", "writer")
    assert cap["main"] == "Bro got roasted 💀"


def test_a_line_repeated_from_the_transcript_is_not_used():
    assert captions._hook_problem("Bro you smell like outside 💀", T)
    assert captions._hook_problem("He really smell like outside chat 😭", T)
    assert not captions._hook_problem("Chat agreed he smelled like outside 💀", T)


def test_claude_writes_hooks_when_a_key_is_saved(monkeypatch):
    seen = {}

    def claude(key, prompt):
        seen["key"] = key
        return _reply(["No way Kai said that to Speed 😭", "Speed almost left over this 😭", "Kai violated Speed 💀"])
    monkeypatch.setattr(claudewriter, "ask", claude)
    monkeypatch.setattr(claudewriter, "_state", {"until": 0.0, "error": "", "last_ok": 0.0})
    monkeypatch.setattr(localai, "ask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("local AI not needed")))
    cap = captions.generate(T, "", "h", "writer", creator=KAI, source_title=TITLE, claude_key="sk-test")
    assert seen["key"] == "sk-test" and cap["model"] == "claude" and cap["main"].startswith("No way Kai")


def test_local_ai_takes_over_when_claude_fails(monkeypatch):
    import anthropic
    import httpx2

    def boom(key, prompt):
        raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
    monkeypatch.setattr(claudewriter, "ask", boom)
    monkeypatch.setattr(claudewriter, "_state", {"until": 0.0, "error": "", "last_ok": 0.0})
    monkeypatch.setattr(localai, "ask", lambda *a, **k: _reply(["Speed was NOT ready for this 💀"]))
    cap = captions.generate(T, "", "h", "writer", creator=KAI, source_title=TITLE, claude_key="sk-test")
    assert cap["model"] == "writer" and cap["main"] == "Speed was NOT ready for this 💀"
    assert not claudewriter.usable() and "internet" in claudewriter.status()["error"]


def test_hooks_redo_treats_claude_as_best():
    import pipeline
    v = pipeline.HOOKS_VERSION
    assert pipeline._hooks_done({"cap": '{"hooks": "%s:claude"}' % v}, f"{v}:writer")
    assert not pipeline._hooks_done({"cap": '{"hooks": "%s:writer"}' % v}, f"{v}:claude")
    assert pipeline._hooks_label({"model": "claude", "writer": "ai"}) == f"{v}:claude"


def test_names_from_how_creators_are_saved_and_podcast_guests_from_titles():
    def who(cr, title):
        return [(p["call"], p["role"]) for p in captions.people(cr, title, "")]
    assert who({"name": "lacy - All Videos sorted by Date", "handle": "lacy"},
               "lacy - All Videos sorted by Date live, 10:48: W-I-N.") == [("Lacy", "streamer")]
    assert who({"name": "Kai Cenat Live", "handle": "@KaiCenatLive"}, "") == [("Kai", "streamer")]
    assert who({"name": "PowerfulJRE", "handle": "@joerogan"}, "Joe Rogan Experience #2598 - Dave Smith") == \
        [("Joe Rogan", "streamer"), ("Dave Smith", "guest")]
    assert who({"name": "TheoVon", "handle": "@TheoVon"}, "Gary Owen | This Past Weekend w/ Theo Von #701") == \
        [("Theo", "streamer"), ("Gary Owen", "guest")]
    # a live clip's made-up title isn't shown to the AI as the stream title
    assert "Stream title" not in captions.people_brief(captions.people({"handle": "lacy"}, "lacy live, 10:48: hi"),
                                                       "lacy live, 10:48: hi")
