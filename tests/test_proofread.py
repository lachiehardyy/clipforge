"""Misheard words are put right before captions, hooks and titles are made from them."""
import json

import captions
import engine
import orchestrator
import proofread as P


def W(text, t=0.0, step=0.3):
    return [{"w": w, "s": round(t + k * step, 2), "e": round(t + k * step + 0.25, 2)} for k, w in enumerate(text.split())]


def T(ws):
    return " ".join(w["w"] for w in ws)


LACY = {"handle": "lacy", "name": "lacy - All Videos sorted by Date"}
CHESS = "All right now we can play chess bro. You should take my pawn. Win the chess game. My queen is gone. "


def test_sounds():
    assert P.sound("knight") == P.sound("night") and P.sound("Lacey") == P.sound("Lacy")
    assert P.alike("dead acid", "deadass") > P.CLOSE and P.alike("pizza", "Jamal") < P.CLOSE


def _run(text, creator=LACY, title="LACY x CLIX", before="", ask=None, second=None, monkeypatch=None, podcast=False):
    pre = W(before)
    ws = pre + W(text, t=len(pre) * 0.3)
    a, b = len(pre) * 0.3, ws[-1]["e"]
    if ask:
        import claudewriter
        monkeypatch.setattr(claudewriter, "usable", lambda: True)
        monkeypatch.setattr(claudewriter, "ask", lambda *k, **kw: ask)
    ctx = P.context(ws, creator, title, podcast=podcast)
    new, fixes, _ = P.proofread(ws, [(a, b)], ctx, claude_key="sk-test" if ask else "", second=second)
    assert [w["s"] for w in new] == sorted(w["s"] for w in new)
    return T(P.inside(new, a, b)), fixes[0]


def test_a_chess_night_is_a_knight():
    got, fixes = _run("Why would you give me the night? Great job giving him the night. We played all through the night at night",
                      before=CHESS * 2)
    assert got == "Why would you give me the knight? Great job giving him the knight. We played all through the night at night"
    assert len(fixes) == 2
    assert "knight" not in _run("I will give you the night? Great.", before="we went to dinner and it was fun " * 5)[0]


def test_chat_and_the_streamers_name():
    pre = "Yo chat how are we. Chat look at this chat. "
    assert _run("Yo, Chad, give me a Lacey clip.", before=pre)[0] == "Yo, chat, give me a Lacy clip."
    assert "Chad" in _run("My friend Chad came over.", before=pre, podcast=True)[0]


def test_notes_in_captions_are_not_words():
    ws = W(">> Bro, [In Japanese] you're kidding me? [laughter] Get the [ __ ] out")
    assert T(P.strip_marks(ws)) == "Bro, you're kidding me? [laughter] Get the out"


JAMAL = "Yes it is Jamal and then Jamal said hi. Look at Jamal over there with Jamal now. "


def test_the_second_listen_wins_for_a_name_used_all_stream():
    second = W("yo Jamal is cooking dawg", t=len(JAMAL.split()) * 0.3)
    assert _run("yo Japan is cooking dawg", None, "", JAMAL, second=second)[0] == "yo Jamal is cooking dawg"
    same = W("yo Japan is cooking dawg", t=len(JAMAL.split()) * 0.3)
    assert _run("yo Japan is cooking dawg", None, "", JAMAL, second=same)[0] == "yo Japan is cooking dawg"


def test_a_line_the_captions_left_out_is_filled_in():
    caps = W("I told", 6.2) + W("You already know it. Love it. Japan is amazing", 16.8)
    heard = W("I told", 5.6) + W("So Jamal how do you feel about being in Japan right now?", 9.0) + W("You already know it love it Japan is amazing", 16.9)
    got = T(P.merge_heard(caps, heard, 5.0, 21.0))
    assert got == "I told So Jamal how do you feel about being in Japan right now? You already know it. Love it. Japan is amazing"


def test_the_ai_can_only_fix_what_sounds_alike(monkeypatch):
    ask = {"fixes": [
        {"clip": 1, "line": 1, "written": "I'm dead acid bro", "said": "I'm deadass bro", "why": "slang"},
        {"clip": 1, "line": 1, "written": "that shit is", "said": "that stuff is", "why": "polite"},
        {"clip": 1, "line": 1, "written": "is wild", "said": "is completely unacceptable", "why": "clearer"},
        {"clip": 1, "line": 1, "written": "with Mark", "said": "with Marcus", "why": "a name nobody said"},
        {"clip": 1, "line": 9, "written": "nothing like this", "said": "x", "why": ""}, "junk"]}
    got, fixes = _run("I'm dead acid bro that shit is wild with Mark today.", before="one two three four.", ask=ask, monkeypatch=monkeypatch)
    assert got == "I'm deadass bro that shit is wild with Mark today."
    assert len(fixes) == 1 and fixes[0]["said"] == "deadass"


def test_an_ai_that_rewrites_everything_is_ignored(monkeypatch):
    words = [f"word{chr(97 + k)}" for k in range(20)]
    ask = {"fixes": [{"clip": 1, "line": 1, "written": w, "said": w + "s", "why": ""} for w in words]}
    assert _run(" ".join(words) + ".", ask=ask, monkeypatch=monkeypatch)[1] == []


def test_a_broken_ai_leaves_the_words_alone(monkeypatch):
    import claudewriter

    def boom(*a, **k):
        raise RuntimeError("busy")
    monkeypatch.setattr(claudewriter, "usable", lambda: True)
    monkeypatch.setattr(claudewriter, "ask", boom)
    ws = W("hello there my friend how are you today.")
    new, fixes, _ = P.proofread(ws, [(0, 3)], P.context(ws), claude_key="sk-test")
    assert T(new) == T(ws) and fixes == [[]]


def test_titles_get_the_same_fix():
    f = [{"written": "night?", "said": "knight?"}]
    assert P.fix_text("Why Would Clix Give Lacy The Night? 👀", f) == "Why Would Clix Give Lacy The Knight? 👀"


def test_the_speech_model_is_told_what_to_expect(monkeypatch):
    ws = W(CHESS * 3)
    h = P.hints(ws, P.context(ws, LACY, "LACY x CLIX"), 0, 20)
    assert h.startswith("Lacy, Clix") and "knight" in h
    assert "knight" not in P.hints(W("we are cooking dinner " * 5), P.context([], LACY, ""), 0, 20)
    seen = {}

    class Model:
        def transcribe(self, audio, **kw):
            seen.update(kw)
            return [], type("I", (), {"language": "en"})
    monkeypatch.setitem(engine._state, "batched_ok", False)
    engine._transcribe_chunk(Model(), [0] * 16000, None, lambda f: None, hints=h)
    assert seen["hotwords"] == h


# ---------------------------------------------------------------- he and she are never guessed

SAID = "Why would you give me the knight? Great job giving him the knight."


def test_a_guessed_her_is_refused():
    names = captions.names_text(captions.people(LACY, "LACY x CLIX"), "LACY x CLIX")
    assert captions.post_title("Lacy questioned Clix giving her the knight 😭", SAID, names) == ""
    assert "guessed" in captions._hook_problem("Clix gave her the knight 😭", SAID, names)
    assert captions.pronoun_problem("Lacy asked why Clix gave him the knight", "why", names) == ""
    assert captions.pronoun_problem("She said no way", "she said no", "") == ""
    assert captions.pronoun_problem("He lost it", "wow", "Somebody New")
    assert "Lacy (the streamer, it's their channel; he/him)" in captions.people_brief(captions.people(LACY, ""), "")


# ---------------------------------------------------------------- captions are checked by listening

class _Src:
    duration = 4000

    def __init__(self, auto):
        self.info = {"captions": {"en": {"url": "x", "auto": auto}}}
        self.asked = []

    def audio_wav(self, a, b, wav, **k):
        self.asked.append((a, b))
        return {"start": a}


def _listen(tmp_path, auto, heard):
    class R:
        used_captions, cfg, pdir = True, {"stage2_model": "m"}, tmp_path
        src = _Src(auto)
        words = W("yo Japan is cooking dawg", 100)
        cancelled = staticmethod(lambda: False)
        hints = staticmethod(lambda a, b: "Jamal")

        def transcribe(self, *a):
            assert a[-1] == "Jamal"
            return heard
    r = R()
    items = [{"decision": ("accepted", ""), "sel": {"start": 100, "end": 130}}, {"decision": ("rejected", ""), "sel": {"start": 900, "end": 930}}]
    orchestrator._listen_to_picks(r, items, lambda *a: None)
    return r


def test_automatic_captions_are_replaced_and_uploaded_ones_compared(tmp_path):
    heard = W("yo Jamal is cooking dog", 100)
    r = _listen(tmp_path, True, heard)
    assert T(r.words) == "yo Jamal is cooking dog" and r.src.asked == [(80.0, 150.0)]       # only the picked moment
    assert T(_listen(tmp_path, True, W("yo", 100)).words) == "yo Japan is cooking dawg"      # it heard almost nothing: keep them
    r = _listen(tmp_path, False, heard)
    assert T(r.words) == "yo Japan is cooking dawg" and T(json.loads((tmp_path / "second.json").read_text())) == T(heard)
