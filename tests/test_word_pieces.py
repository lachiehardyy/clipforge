"""Whisper's word pieces are joined back into whole words, so hooks and captions never read "W he re 's t he b ri de ?"."""
import engine


def _words(pieces):
    return [w for w, _, _ in engine.join_pieces(pieces)]


def test_token_pieces_of_english_in_a_chinese_stream_become_whole_words():
    pieces = [("W", 0, .1), ("he", .1, .2), ("re", .2, .3), ("'s", .3, .4), (" t", .4, .5), ("he", .5, .6),
              (" b", .6, .7), ("ri", .7, .8), ("de", .8, .9), ("?", .9, 1.0), (" co", 1.0, 1.1), ("me", 1.1, 1.2),
              (" w", 1.2, 1.3), ("it", 1.3, 1.4), ("h", 1.4, 1.5)]
    got = engine.join_pieces(pieces)
    assert [w for w, _, _ in got] == ["Where's", "the", "bride?", "come", "with"]
    assert got[0][1:] == (0.0, 0.4) and got[2][1:] == (0.6, 1.0)       # a joined word spans all its pieces


def test_normal_words_are_left_alone():
    assert _words([(" Hello", 0, 1), (" world.", 1, 2), (" I'm", 2, 3), (" here", 3, 4)]) == ["Hello", "world.", "I'm", "here"]
    assert _words([("Hi", 0, 1), (" there", 1, 2)]) == ["Hi", "there"]


def test_chinese_and_japanese_characters_stay_separate():
    assert _words([("新", 0, 1), ("娘", 1, 2), ("在", 2, 3), (" OK", 3, 4), ("ね", 4, 5)]) == ["新", "娘", "在", "OK", "ね"]


def test_empty_pieces_are_dropped():
    assert _words([(" ", 0, 1), ("", 1, 2), (" yes", 2, 3)]) == ["yes"]


def test_broken_up_clips_are_spotted_and_normal_ones_are_not():
    import pipeline
    bad = "W he re 's t he b ri de ? co me w it h me".split()
    assert pipeline.looks_split(bad)
    assert pipeline.looks_split([{"w": w} for w in bad])
    ok = "so yeah we were just sitting there and then Kai bet me 500 dollars I couldn't do it".split()
    assert not pipeline.looks_split(ok)
    assert not pipeline.looks_split("oh my god no way bro is it ok if we go up".split())


def test_a_broken_queue_clip_is_transcribed_again_and_its_title_fixed(client, monkeypatch, tmp_path):
    import json
    import db
    import footage
    import pipeline
    from helpers import me
    pid = db.x("INSERT INTO projects(user_id, title, status, options, created) VALUES(?,'irl','done','{}',0)", (me(client),))
    d = pipeline.project_dir(pid)
    d.mkdir(parents=True, exist_ok=True)
    broken = "W he re 's t he b ri de ? co me w it h me".split()
    old = [{"w": "before", "s": 1.0, "e": 1.5}] + [{"w": w, "s": 20 + i * 0.1, "e": 20.05 + i * 0.1} for i, w in enumerate(broken)]
    (d / "transcript.json").write_text(json.dumps(old))
    cid = db.x("INSERT INTO clips(project_id, t0, t1, title, transcript, status, captions) VALUES(?,?,?,?,?,?,1)",
               (pid, 20.0, 22.0, " ".join(broken[:10]), " ".join(broken), "ready"))
    monkeypatch.setattr(footage, "ensure", lambda *a, **k: (tmp_path / "src.mp4", 0.0))
    monkeypatch.setattr(engine, "extract_audio", lambda *a, **k: None)
    seen = {}

    def fake_transcribe(wav, model=None, language=None, offset=0.0, **k):
        seen["offset"] = offset
        return [{"w": w, "s": offset + 3 + i * 0.3, "e": offset + 3.2 + i * 0.3}
                for i, w in enumerate("Where's the bride? Come with me.".split())], "zh"
    monkeypatch.setattr(engine, "transcribe", fake_transcribe)
    c = db.get_clip(cid)
    new = pipeline._retranscribe(c, old)
    assert seen["offset"] == 17.0
    assert [w["w"] for w in new] == ["before", "Where's", "the", "bride?", "Come", "with", "me."]
    assert json.loads((d / "transcript.json").read_text()) == new
    pipeline._store_unsplit_text(c, new)
    c = db.get_clip(cid)
    assert c["transcript"] == "Where's the bride? Come with me." and c["title"] == "Where's the bride?"


def test_speech_in_another_language_comes_back_as_english_words(monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "faster_whisper", types.ModuleType("faster_whisper"))
    monkeypatch.setattr(engine, "_mlx_ok", lambda: False)
    monkeypatch.setattr(engine, "default_model", lambda: ("small", "cpu"))
    monkeypatch.setattr(engine, "_load_model", lambda *a: object())
    monkeypatch.setattr(engine, "_wav_seconds", lambda w: 10.0)
    monkeypatch.setattr(engine, "_read_wav", lambda w, a, b: [0.0] * 16000 * 10)
    calls = []

    def chunk(model, audio, lang, on_frac, task="transcribe"):
        calls.append((lang, task))
        if task == "translate":
            return [("Where's", 0.0, 0.5), ("the", 0.5, 0.7), ("bride?", 0.7, 1.2)], "zh"
        return [("新", 0.0, 0.3), ("娘", 0.3, 0.6)], "zh"
    monkeypatch.setattr(engine, "_transcribe_chunk", chunk)
    words, lang = engine.transcribe("x.wav", english=True)
    assert lang == "zh" and [w["w"] for w in words] == ["Where's", "the", "bride?"]
    assert calls == [(None, "transcribe"), ("zh", "translate")]
    calls.clear()
    words, _ = engine.transcribe("x.wav", english=False)
    assert [w["w"] for w in words] == ["新", "娘"] and calls == [(None, "transcribe")]
    assert engine.wants_english({}) and not engine.wants_english({"english_words": "0"})
