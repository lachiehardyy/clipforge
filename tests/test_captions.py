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


def test_ai_hook_and_caption_are_used_and_made_up_lines_are_replaced(monkeypatch):
    def fake(host, model, prompt, **k):
        assert "Transcript:" in prompt and "Gaming" in prompt
        return {"hook": "He actually took the 500 dollar bet", "main": "Nobody thought this would actually happen 😳",
                "funny": "Drake would never", "curious": "Wait for the end…", "hashtags": ["#kai", "#bet", "#GTA"]}
    monkeypatch.setattr(localai, "ask", fake)
    cap = captions.generate(T, "x", "host", "model", style="Gaming")
    assert cap["writer"] == "ai" and cap["title"] == "He Actually Took The 500 Dollar Bet"
    assert cap["main"].startswith("Nobody thought")
    assert cap["alts"][0] != "Drake would never"                     # swapped for the clip's own line
    assert cap["tags"] == ["#kai", "#bet"]


def test_ai_that_copies_the_opening_or_invents_falls_back(monkeypatch):
    monkeypatch.setattr(localai, "ask", lambda *a, **k: {"hook": "so yeah we were just", "main": "Drake got banned live"})
    cap = captions.generate(T, "x", "host", "model")
    assert cap["writer"] == "rules"
    monkeypatch.setattr(localai, "ask", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    assert captions.generate(T, "x", "host", "model")["writer"] == "rules"
