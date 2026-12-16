"""The built-in AI is optional: with nothing downloaded everything falls back to the rules, and nothing crashes."""
import json
import sys
import textwrap

import pytest

import localai


def test_parse_json_tolerates_chatty_small_models():
    assert localai.parse_json('{"a": 1}') == {"a": 1}
    assert localai.parse_json('Sure! Here it is:\n```json\n{"hook": 80, "title": "He {really} did it"}\n```') == {"hook": 80, "title": "He {really} did it"}
    assert localai.parse_json('{"what": "a \\"quoted\\" } brace", "score": 7} trailing') == {"what": 'a "quoted" } brace', "score": 7}
    with pytest.raises(ValueError):
        localai.parse_json("no json here")


def test_nothing_installed_means_rules_only(monkeypatch):
    monkeypatch.setattr(localai, "ollama_available", lambda host=localai.OLLAMA: False)
    assert localai.pick({}, "text") == (None, None)
    assert localai.pick({"ollama_model": "llama3.2:3b"}, "text") == (None, None)
    assert localai.pick({}, "vision") == (None, None)
    import captions
    cap = captions.generate("he jumped off the roof and everyone screamed", "roof", None, None)
    assert cap["main"] and cap["tags"]


def test_ollama_is_the_fallback_and_builtin_wins(monkeypatch, tmp_path):
    monkeypatch.setattr(localai, "DATA", tmp_path)
    monkeypatch.setattr(localai, "ollama_available", lambda host=localai.OLLAMA: True)
    st = {"ollama_model": "llama3.2:3b", "vision_model": "moondream"}
    assert localai.pick(st, "text") == (localai.OLLAMA, "llama3.2:3b")
    assert localai.pick(st, "vision") == (localai.OLLAMA, "moondream")
    # pretend the built-in engine and text model are downloaded
    (tmp_path / "ai" / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "ai" / "venv" / "bin" / "python").write_text("")
    for m in ("engine", "text"):
        (tmp_path / "ai" / f"{m}.ok").write_text("x")
    assert localai.pick(st, "text") == (localai.BUILTIN, "text")
    assert localai.pick(st, "vision") == (localai.OLLAMA, "moondream")     # vision not downloaded yet
    assert localai.pick({**st, "builtin_ai": "off"}, "text") == (localai.OLLAMA, "llama3.2:3b")


def test_install_refused_with_plain_reason_off_apple_silicon(monkeypatch):
    monkeypatch.delenv("CLIPFORGE_LOCALAI_FORCE", raising=False)
    if localai.unsupported_reason() is None:
        pytest.skip("running on an Apple Silicon Mac")
    with pytest.raises(RuntimeError, match="Apple Silicon|macOS 14"):
        localai.start_install()


def test_worker_round_trip_and_bad_replies(monkeypatch, tmp_path):
    """The helper-process plumbing, with a stand-in worker instead of a real model."""
    fake = tmp_path / "fake_worker.py"
    fake.write_text(textwrap.dedent('''
        import json, sys
        print(json.dumps({"ready": True}), flush=True)
        for line in sys.stdin:
            r = json.loads(line)
            if r["prompt"].startswith("crash"):
                sys.exit(3)
            text = 'Here you go: {"score": 70, "what": "%d images"}' % len(r["images"]) if r["kind"] == "vision" else "ready"
            print(json.dumps({"text": text}), flush=True)
    '''))
    monkeypatch.setattr(localai, "DATA", tmp_path)
    (tmp_path / "ai").mkdir()
    w = localai._Worker()
    monkeypatch.setattr(localai, "_worker", w)
    monkeypatch.setattr(localai, "venv_python", lambda: sys.executable)
    monkeypatch.setattr(localai, "HERE", tmp_path)
    (tmp_path / "localai_worker.py").write_text(fake.read_text())
    assert localai.ask(localai.BUILTIN, "text", "say ready", json_reply=False) == "ready"
    assert localai.ask(localai.BUILTIN, "vision", "describe", images=[b"\xff\xd8jpeg", b"\xff\xd8jpeg"]) == {"score": 70, "what": "2 images"}
    with pytest.raises(RuntimeError):
        localai.ask(localai.BUILTIN, "text", "crash now", json_reply=False)
    assert localai.ask(localai.BUILTIN, "text", "again", json_reply=False) == "ready"      # restarted by itself
    w.stop()
    assert not w.alive()


def test_ai_status_reports_builtin(client):
    r = client.get("/api/ai/status").json()
    b = r["builtin"]
    assert set(b["models"]) == {"text", "vision", "writer"} and b["download_gb"] > 1
    assert b["models"]["text"]["ready"] is False and b["enabled"] is True
    t = client.post("/api/ai/test", json={"model": "builtin:text"}).json()
    assert t["ok"] is False and "Download" in t["error"]
    assert client.post("/api/ai/builtin/remove").json() == {"ok": True}
    json.dumps(r)


def test_writer_is_picked_by_memory_and_used_when_downloaded(monkeypatch, tmp_path):
    assert localai.writer_choice(8)["label"] == "Qwen3 4B"
    assert localai.writer_choice(16)["label"] == "Qwen3 8B"
    assert localai.writer_choice(24)["label"] == "Qwen3 14B"
    monkeypatch.setattr(localai, "DATA", tmp_path)
    monkeypatch.setattr(localai, "ollama_available", lambda host=localai.OLLAMA: False)
    (tmp_path / "ai" / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "ai" / "venv" / "bin" / "python").write_text("")
    for m in ("engine", "text"):
        (tmp_path / "ai" / f"{m}.ok").write_text("x")
    assert localai.pick({}, "writer") == (localai.BUILTIN, "text")          # writer not downloaded: small model
    (tmp_path / "ai" / "writer.ok").write_text("some/other-model")
    assert localai.pick({}, "writer") == (localai.BUILTIN, "text")          # a different Mac's choice doesn't count
    (tmp_path / "ai" / "writer.ok").write_text(localai.MODELS["writer"]["repo"])
    monkeypatch.setattr(localai, "_writer_slow_until", [0.0])
    assert localai.pick({}, "writer") == (localai.BUILTIN, "writer")
    localai.writer_was_slow()
    assert localai.pick({}, "writer") == (localai.BUILTIN, "text")
