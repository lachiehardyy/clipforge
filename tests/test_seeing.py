"""Hooks are written from what is seen in the clip as well as what is said."""
import base64
import json

import captions
import claudeplan
import localai
import seeing
from test_autopost import _setup
from test_claude_plan import _reply, fake  # noqa: F401  (fixture)

JPG = b"\xff\xd8jpg"
TALK = "Wait. Oh my god. No, no, no. What is that? Bro, look at this."


class Seen(seeing.Look):
    def __init__(self, text, jpgs=(JPG, JPG)):
        super().__init__(lambda: list(jpgs))
        self._text = text


def _hook(line, seen, **kw):
    return captions.generate(TALK, "", "h", "writer", creator={"name": "Kai Cenat", "handle": "kaicenat"}, look=seen, **kw)


def test_the_built_in_writer_is_told_what_is_seen(monkeypatch):
    asked = []
    line = "Kai saw the Grinch and lost it 😭"

    def ask(host, model, prompt, **k):
        asked.append(prompt)
        return _reply([line])
    monkeypatch.setattr(localai, "ask", ask)
    cap = _hook(line, Seen("1) A person in a Grinch costume stands at the door, the streamer looks shocked."))
    assert cap["main"] == line and "Grinch costume" in asked[0] and "Grinch costume" in cap["seen"]
    assert _hook(line, None)["main"] != line                    # not seen and not said: made up


def test_a_name_from_the_picture_is_never_proof(monkeypatch):
    seen = "Drake laughs and he hugs Kai, playing Fortnite."
    known = seeing.facts(seen, "Kai Cenat Kai")
    assert "Drake" not in known and "Fortnite" in known and "Kai" in known and " he " not in known
    monkeypatch.setattr(localai, "ask", lambda *a, **k: _reply(["Drake pulled up on Kai 😭"]))
    assert "Drake" not in _hook("", Seen(seen))["main"]


def test_same_event_in_another_tense_is_not_made_up():
    assert captions.grounded("Bro stole it", "they keep stealing it") and captions.grounded("Bro cheated", "are you cheating")
    assert not captions.grounded("Bro stole it", "they keep buying it")


def test_claude_gets_the_stills(fake):  # noqa: F811
    r = _reply(["Kai saw the Grinch and lost it 😭"])
    fake.says({"type": "result", "is_error": False, "result": "", "structured_output": {**r, "on_screen": "The Grinch is at the door."}})
    cap = _hook("", Seen("not needed"), claude_key=claudeplan.PLAN)
    assert cap["model"] == "claude" and "Grinch" in cap["main"] and cap["seen"] == "The Grinch is at the door."
    call, = fake.calls()
    m = json.loads(call["prompt"])["message"]["content"]
    assert [b["type"] for b in m] == ["image", "image", "text"] and base64.b64decode(m[0]["source"]["data"]) == JPG
    assert call["args"][call["args"].index("--input-format") + 1] == "stream-json"


def test_claude_gets_words_when_the_stills_do_not_work(fake, monkeypatch):  # noqa: F811
    monkeypatch.setitem(claudeplan._blind, "until", 0.0)
    r = _reply(["Kai saw the Grinch and lost it 😭"])
    real, n = claudeplan._run, []

    def run(args, prompt, timeout):
        n.append(args)
        if "--input-format" in args:
            return json.dumps({"type": "result", "is_error": True, "result": "Could not process image"}), ""
        return json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": {**r, "on_screen": "made up"}}), ""
    monkeypatch.setattr(claudeplan, "_run", run)
    cap = _hook("", Seen("The Grinch is at the door."), claude_key=claudeplan.PLAN)
    assert cap["model"] == "claude" and cap["seen"] == "The Grinch is at the door." and len(n) == 2 and claudeplan.usable()
    _hook("", Seen("The Grinch is at the door."), claude_key=claudeplan.PLAN)
    assert len(n) == 3                                          # doesn't try the stills again straight away


def test_stills_of_a_real_clip(client):
    import db
    uid, cid = _setup(client)
    look = seeing.clip(db.get_clip(cid))
    assert len(look.jpgs()) == seeing.SHOTS and look.jpgs()[0][:2] == b"\xff\xd8"
    assert seeing.clip({**db.get_clip(cid), "file": "gone.mp4", "project_id": 0}).jpgs() == []
