"""The on-screen hook and the post caption sum up the clip (not its first words), and the AI can't make things up."""
import captions
import localai

T = ("so yeah we were just sitting there and then Kai bet me 500 dollars I couldn't do it. Bro what are you doing! "
     "no way no way hahaha he actually did it. Are you serious right now?")


def _first_words(s, n=4):
    return " ".join(s.lower().split()[:n])


def test_without_ai_the_hook_is_a_summary_not_the_opening_words():
    cap = captions.generate(T, "so yeah we were just sitting", None, None)
    assert cap["title"] and _first_words(cap["title"]) != _first_words(T)
    assert not cap["main"].lower().startswith("so yeah we were")
    assert len(cap["title"].split()) <= 8 and cap["writer"] == "rules"


def test_grounding_catches_invented_names_numbers_and_claims():
    assert captions.grounded("Kai bet 500 dollars on THIS", T)
    assert captions.grounded("Nobody saw this coming. Kai lost it", T)
    assert not captions.grounded("Kai bet 5000 dollars", T)          # wrong number
    assert not captions.grounded("Drake was shocked", T)             # name not in the clip
    assert not captions.grounded("Kai got arrested", T)              # serious claim not in the clip


def test_ten_options_best_on_screen_and_made_up_ones_dropped(monkeypatch):
    opts = [{"text": "Drake would never 💀", "kind": "funny"},                    # name not in the clip
            {"text": "He actually took the 500 dollar bet 😳", "kind": "shocking"},
            {"text": "Wait for the end… 👀", "kind": "curiosity"},
            {"text": "Kai bet 5000 dollars 💸", "kind": "drama"},                 # wrong number
            {"text": "Bro said no way no way 😭", "kind": "reaction"},
            {"text": "I couldn't do it 😭", "kind": "relatable"}]                 # written as the streamer

    def fake(host, model, prompt, **k):
        assert "VIRAL CAPTION GENERATOR" in prompt and "Gaming" in prompt and "Transcript:" in prompt
        return {"what_happens": "Kai bet 500 dollars.", "options": opts, "top3": [1, 2, 3], "best": 1, "niche": "gaming"}
    monkeypatch.setattr(localai, "ask", fake)
    cap = captions.generate(T, "x", "host", "model", style="Gaming")
    # the model's best (option 1) was made up, so its next top-3 pick goes on screen and becomes the caption
    assert cap["writer"] == "ai" and cap["title"] == "He Actually Took The 500 Dollar Bet 😳"
    assert cap["main"] == "He actually took the 500 dollar bet 😳"
    texts = [o["text"] for o in cap["options"]]
    assert texts[:2] == ["He actually took the 500 dollar bet 😳", "Wait for the end… 👀"]
    assert "Drake would never 💀" not in texts and "Kai bet 5000 dollars 💸" not in texts and "I couldn't do it 😭" not in texts
    assert cap["alts"] == texts[1:3] and cap["options"][1].get("top")
    assert cap["tags"] == ["#gaming"] + captions.STANDARD_TAGS


def test_editing_a_caption_keeps_the_options_and_who_wrote_it():
    old = {"main": "a", "title": "A", "alts": ["b", "c"], "tags": ["#x"], "writer": "ai", "hooks": "4:writer",
           "options": [{"text": "a", "best": True}]}
    out = captions.clean({"main": "edited", "title": "A", "alts": ["b", "c"], "tags": "#x #y", "writer": "rules"}, old)
    assert out["main"] == "edited" and out["writer"] == "ai" and out["hooks"] == "4:writer" and out["options"] == old["options"]


def test_ai_that_copies_the_opening_or_invents_falls_back(monkeypatch):
    monkeypatch.setattr(localai, "ask", lambda *a, **k: {"hook": "so yeah we were just", "main": "Drake got banned live"})
    cap = captions.generate(T, "x", "host", "model")
    assert cap["writer"] == "rules"
    monkeypatch.setattr(localai, "ask", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    assert captions.generate(T, "x", "host", "model")["writer"] == "rules"


GRINCH = ("are two sides of the same coin. Come on. Game chill. Stay away, bro. Dude, was that good? Dude, I busted my lip. "
          "That shit hurt. That was a great performance. Oh, God, I almost got knocked out. My chat generally got scared "
          "when you showed up on screen. They thought I was getting robbed for real. For real? No, but they knew how I was "
          "from the hill. No, no, no, no. They like, oh, my God, there's a monster outside. The Grinch is outside.")


def test_lachies_example_hook_passes_and_unusable_options_are_retried(monkeypatch):
    replies = iter([{"options": [{"text": "I busted my lip and got roasted on stage"}], "best": 1},
                    {"options": [{"text": "Chat thought bro was getting robbed 💀"},
                                 {"text": "The Grinch said not today 😭"}], "top3": [1, 2], "best": 1, "niche": "irl"}])
    prompts = []
    monkeypatch.setattr(localai, "ask", lambda h, m, prompt, **k: (prompts.append(prompt), next(replies))[1])
    cap = captions.generate(GRINCH, "x", "host", "model")
    assert cap["title"] == "Chat Thought Bro Was Getting Robbed 💀" and cap["writer"] == "ai"
    assert len(prompts) == 2 and "could be used" in prompts[1]
    assert cap["tags"][0] == "#irl"


def test_examples_cant_leak_into_other_clips():
    # the style example talks about a robbery; on a clip where nobody mentions one, that hook is refused
    assert captions._hook_problem("Chat thought bro was getting robbed", T)
    assert not captions._hook_problem("Chat thought bro was getting robbed", GRINCH)
    assert captions._hook_problem("They thought I was getting robbed", GRINCH)          # copied line / first person


def test_every_caption_has_the_standard_tags_a_niche_and_campaign_tags():
    import rules
    trading = "I'm long from here, stop loss under the low, the chart is ripping, take profit at the high, nasdaq is flying"
    assert captions.generate(trading, "x")["tags"][0] == "#trading"
    assert captions.generate("one HP left in ranked, the boss is behind me, clutch", "x")["tags"][0] == "#gaming"
    cap = captions.generate("we went to the beach today and it was so nice", "x")
    assert cap["tags"][0] == "#vlog" and cap["tags"][1:] == captions.STANDARD_TAGS
    cap = rules.apply_campaign_to_caps(cap, {"campaign": {"hashtags": "#TJR #fyp"}})
    assert cap["tags"][0].lower() == "#tjr" and cap["tags"].count("#fyp") == 1 and set(captions.STANDARD_TAGS) <= set(cap["tags"])
    assert len(captions.clean(cap)["tags"]) == len(cap["tags"])


def test_writer_model_is_used_and_small_model_takes_over_when_it_is_slow(monkeypatch):
    calls = []

    def fake(host, model, prompt, **k):
        calls.append(model)
        if model == "writer":
            raise TimeoutError("too slow")
        return {"hook": "Chat said bro was cooked 💀", "main": "Chat said he was cooked 💀", "niche": "trading"}
    monkeypatch.setattr(localai, "ask", fake)
    monkeypatch.setattr(localai, "_writer_slow_until", [0.0])
    cap = captions.generate(T, "x", localai.BUILTIN, "writer")
    assert calls[0] == "writer" and "text" in calls and cap["model"] == "text" and cap["writer"] == "ai"
    assert localai._writer_slow_until[0] > 0


def test_creator_niche_wins_for_a_trader():
    trader = " ".join(["we're long here, stop loss under the low, take profit at the high, the chart looks good"] * 5)
    assert captions.niche_of_text(trader) == "trading"
    assert captions.niche_of_text("we went to the shops then played a game and went to the gym") is None
    cap = captions.generate("this slot machine is trash bro", "x", creator_niche="trading")
    assert cap["tags"][0] == "#trading"


def test_untitle_keeps_names_and_lowers_ordinary_words():
    assert captions.untitle("No Way Lacy Picked That Player 😭", "No way Lacy picked that player 😭") == \
        "No way Lacy picked that player 😭"
    assert captions.untitle("Chat thought bro was getting robbed 💀") == "Chat thought bro was getting robbed 💀"
    assert captions.untitle("Bro Wasn’t Invited? 😂", "no I just wasn't invited bro") == "Bro wasn’t invited? 😂"
