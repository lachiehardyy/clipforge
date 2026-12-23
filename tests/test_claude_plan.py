"""Claude writes hooks through your own Claude plan (Claude Code on this Mac), with no API key: limits, sign-in, fallback.
Uses a stand-in `claude` command, so nothing is sent anywhere."""
import json
import os
import stat
import sys
import time

import captions
import claudeplan
import localai
import pytest

T = ("Yo why you looking at me like that. Bro you smell like outside. I been outside all day bro, I just came from the "
     "gym. Nah chat he really smell like outside. That's crazy bro I'm going home. Sit down sit down I'm playing.")
KAI = {"name": "Kai Cenat", "handle": "kaicenat"}
TITLE = "SPEED PULLED UP TO THE STREAM 😭 ft IShowSpeed"

FAKE = """#!%s
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
if sys.argv[1:3] == ["auth", "status"]:
    print(open(here + "/auth.json").read()); sys.exit()
prompt = sys.stdin.read()
with open(here + "/calls.jsonl", "a") as f:
    f.write(json.dumps({"args": sys.argv[1:], "prompt": prompt, "cwd": os.listdir("."),
                        "env": [k for k in os.environ if k.upper().startswith(("ANTHROPIC", "CLAUDE"))]}) + "\\n")
if os.path.exists(here + "/slow"):
    time.sleep(30)
print("not json")
print(open(here + "/reply.jsonl").read())
"""


def _reply(texts):
    return {"what_happens": "Kai roasted Speed.", "options": [{"text": t, "kind": "funny"} for t in texts],
            "top3": [1, 2, 3], "best": 1, "niche": "irl"}


GOOD = _reply(["No way Kai said that to Speed 😭", "Speed almost left over this 😭", "Kai violated Speed 💀"])


class Fake:
    def __init__(self, d):
        self.d = d
        self.auth(loggedIn=True, authMethod="claude.ai", loginExpiresAt="2027-01-20T00:00:00.000Z")
        self.says({"type": "result", "is_error": False, "result": "", "structured_output": GOOD})

    def auth(self, **a):
        (self.d / "auth.json").write_text(json.dumps(a))
        claudeplan._signed.update(at=0.0, ok=False, expires=None)

    def says(self, *lines):
        (self.d / "reply.jsonl").write_text("\n".join(json.dumps(x) for x in lines))

    def calls(self):
        f = self.d / "calls.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE % sys.executable)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(claudeplan, "command", lambda: str(exe))
    monkeypatch.setattr(localai, "DATA", tmp_path / "data")
    monkeypatch.setattr(claudeplan, "_job", {"state": "", "message": "", "url": ""})
    monkeypatch.setattr(claudeplan, "FULL_BY", 1e-9)      # the whole share at any time of day, unless a test is about that
    monkeypatch.setattr(localai, "ask", lambda *a, **k: _reply(["Speed was NOT ready for this 💀"]))
    return Fake(tmp_path)


def _write():
    return captions.generate(T, "", "h", "writer", creator=KAI, source_title=TITLE, claude_key=claudeplan.PLAN)


def test_the_plan_writes_the_hook_without_any_key_or_tools(fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-would-be-billed")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    cap = _write()
    assert cap["model"] == "claude" and cap["main"].startswith("No way Kai")
    (c,) = fake.calls()
    assert c["env"] == [] and c["cwd"] == []            # no key leaks in, and it runs in an empty folder
    assert c["args"][c["args"].index("--tools") + 1] == "" and TITLE in c["prompt"]
    assert claudeplan.used_today() == 1 and claudeplan.status()["expires"].startswith("2027")


def test_an_answer_that_is_only_text_still_counts(fake):
    fake.says({"type": "result", "is_error": False, "result": "```json\n" + json.dumps(GOOD) + "\n```"})
    assert _write()["model"] == "claude"


@pytest.mark.parametrize("auth", [{"loggedIn": False, "authMethod": "none"}, {"loggedIn": True, "authMethod": "api_key"}])
def test_not_used_when_signed_out_or_signed_in_with_a_billed_key(fake, auth):
    fake.auth(**auth)
    assert _write()["model"] == "writer" and not fake.calls()


def test_stops_near_the_limit_and_on_paid_credits(fake):
    ok = {"type": "result", "is_error": False, "result": "", "structured_output": GOOD}
    reset = time.time() + 7200

    def limit(**i):
        claudeplan._save(until=0, error="")
        fake.says({"type": "rate_limit_event", "rate_limit_info": {"resetsAt": reset, **i}}, ok)
        assert _write()["model"] == "claude"            # the answer that came with the warning is still used
        return claudeplan.usable()
    assert limit(status="allowed", utilization=0.5)
    assert limit(status="allowed_warning", utilization=0.8)
    assert not limit(status="allowed_warning", utilization=0.93)
    assert abs(claudeplan.status()["until"] - reset) < 5
    assert not limit(status="allowed", isUsingOverage=True) and "paid" in claudeplan.status()["error"]
    n = len(fake.calls())
    assert _write()["model"] == "writer" and len(fake.calls()) == n


def test_limit_reached_keeps_the_long_pause(fake):
    reset = time.time() + 7200
    fake.says({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": reset}},
              {"type": "result", "is_error": True, "result": "You've hit your session limit"})
    assert _write()["model"] == "writer"
    assert abs(claudeplan.status()["until"] - reset) < 5 and "limit" in claudeplan.status()["error"]


def test_daily_share(fake):
    claudeplan._save(day=claudeplan._today(), n=claudeplan.DAILY_MAX)
    assert _write()["model"] == "writer" and not fake.calls()
    claudeplan._save(day="2020-01-01")
    assert _write()["model"] == "claude" and claudeplan.used_today() == 1


def test_signed_out_slow_and_broken_answers_fall_back(fake, monkeypatch):
    fake.says({"type": "result", "is_error": True, "api_error": "no_credential", "result": "Not logged in · Please run /login"})
    assert _write()["model"] == "writer" and "Sign in again" in claudeplan.status()["error"]
    claudeplan._save(until=0)
    fake.says({"type": "result", "is_error": False, "result": "sorry, no"})
    assert _write()["model"] == "writer" and not claudeplan.usable()
    claudeplan._save(until=0)
    (fake.d / "slow").touch()
    t = time.time()
    with pytest.raises(claudeplan.PlanError):
        claudeplan.ask("x", {}, timeout=1)
    assert time.time() - t < 10


def test_hooks_that_do_not_fit_one_clip_do_not_pause_claude(fake):
    fake.says({"type": "result", "is_error": False, "result": "", "structured_output": _reply(["Drake got arrested 💀"])})
    assert _write()["model"] == "writer" and claudeplan.usable()


def test_settings_page_routes(client, fake, monkeypatch):
    import db
    import pipeline
    assert client.get("/api/ai/status").json()["claude"]["plan"]["on"] is False
    monkeypatch.setattr(claudeplan, "_setup", lambda: claudeplan._job.update(state="done"))
    assert client.post("/api/ai/claude-plan/setup").status_code == 200
    p = client.get("/api/ai/status").json()["claude"]["plan"]
    assert p["on"] and p["signed_in"]
    uid = db.q("SELECT id FROM users ORDER BY id DESC LIMIT 1", one=True)["id"]
    assert pipeline.claude_key_for({"user_id": uid}) == claudeplan.PLAN and pipeline.claude_ready({"user_id": uid})
    claudeplan._save(until=time.time() + 600)
    assert not pipeline.claude_ready({"user_id": uid})
    client.put("/api/settings", json={"claude_plan": ""})
    assert pipeline.claude_key_for({"user_id": uid}) == ""


# ---------------------------------------------------------------- Claude as the judge

FINE = {"hook_matches_transcript": 92, "hook_matches_screen": 88, "caption_matches": 90, "engaging": 86, "misleading": False, "why": "fits"}
WRONG = {**FINE, "hook_matches_transcript": 5, "misleading": True, "why": "nobody was arrested"}


def _judges(fake, *hooks):
    fake.says({"type": "result", "is_error": False, "result": "", "structured_output": {"hooks": list(hooks)}})


@pytest.fixture()
def ready(client, fake, monkeypatch):
    """A finished clip, Claude switched on, and a built-in judge that turns every hook down."""
    import autopost
    import db
    from test_autopost import _setup
    uid, cid = _setup(client)
    client.put("/api/settings", json={"claude_plan": "on"})
    monkeypatch.setattr(localai, "pick", lambda st, kind="text": ("built-in", kind))
    local = []

    def ask(host, model, prompt, images=None, **k):
        if images:
            return {"what": "A streamer at a desk looks shocked at someone in a costume."}
        local.append(prompt)
        return dict(WRONG)
    monkeypatch.setattr(localai, "ask", ask)
    yield uid, cid, local, lambda: autopost.run_check(db.get_clip(cid))
    client.put("/api/settings", json={"claude_plan": ""})


def test_claude_checks_the_hook_in_one_request(fake, ready):
    import autopost
    uid, cid, local, check = ready
    _judges(fake, FINE, WRONG)
    k = check()
    assert k["ok"] and k["confidence"] == 86 and k["judge"] == "claude" and not local
    call, = fake.calls()
    assert autopost.DECOY in call["prompt"] and "looks shocked" in call["prompt"]
    _judges(fake, FINE, FINE)                      # it liked the made-up hook too: not trusted
    assert not check()["ok"]
    _judges(fake, WRONG, WRONG)
    assert not check()["ok"]


def test_the_built_in_ai_checks_when_claude_cannot(fake, ready):
    uid, cid, local, check = ready
    _judges(fake, FINE)                            # one answer for two hooks: not usable
    k = check()
    assert "judge" not in k and len(local) == 3 and not k["retry"]
    claudeplan._save(day=claudeplan._today(), n=claudeplan.DAILY_MAX - claudeplan.KEEP_FOR_HOOKS)
    n = len(fake.calls())
    assert "judge" not in check() and len(fake.calls()) == n and claudeplan.usable()      # the rest is for writing hooks
    claudeplan._save(n=0)
    fake.says({"type": "result", "is_error": True, "result": "overloaded"})
    assert "judge" not in check() and not claudeplan.usable()


def test_claude_picks_the_new_hook_in_one_request(fake, ready):
    import autopost
    import db
    import triage
    from test_autopost import CAP
    uid, cid, local, check = ready
    c = db.get_clip(cid)
    db.update("clips", cid, cards="[]", autocheck=json.dumps({"ok": False, "confidence": 5, "problems": ["the AI thinks the hook or caption could mislead viewers"],
              "scores": [WRONG], "screen": "A streamer at a desk", "for": autopost._cap_key(c), "v": autopost.CHECK_V}))
    hooks = ["Chat was scared of the friend 😭", "Chat was scared of a costume 😭"]
    _judges(fake, WRONG, FINE)
    assert triage.fix(db.get_clip(cid), db.get_settings(uid),
                      write=lambda c, note, ctx: {**CAP, "options": [{"text": h, "kind": "funny"} for h in hooks]})
    assert json.loads(db.get_clip(cid)["cap"])["main"] == hooks[1] and len(fake.calls()) == 1 and not local


def test_no_request_for_a_clip_that_gets_deleted_anyway(client, fake, ready, monkeypatch):
    import db
    import pipeline
    import triage
    uid, cid, local, check = ready
    client.put("/api/settings", json={"top_auto_score": "80"})
    st, pid = db.get_settings(uid), db.get_clip(cid)["project_id"]
    assert triage.goes_anyway(pid, 79, st, uid) and not triage.goes_anyway(pid, 80, st, uid)
    assert not triage.goes_anyway(pid, 40, {**st, "queue_auto": "0"}, uid)       # then you decide, so it gets the best hook
    import autopost
    monkeypatch.setattr(autopost, "_video", lambda c, cfg: c["project_id"] == pid)      # a one-video campaign: 65 is enough
    assert not triage.goes_anyway(pid, 70, st, uid) and triage.goes_anyway(pid, 64, st, uid)
    pipeline.clip_hook_and_caption(T, "", "h", "writer", ctx={"user_id": uid}, claude=False)
    assert not fake.calls()


def test_a_post_title_that_would_fail_the_check_is_left_out():
    text, names = "chat what is this sale nobody even looked at it", "Sydeon"
    assert captions.post_title("Sydeon found the sale nobody checked 😭", text, names) == "Sydeon Found The Sale Nobody Checked 😭"
    assert captions.post_title("streamer found the sale nobody checked 😭", text, names) == ""


def test_a_title_case_a_is_not_a_name():
    text = "You can tag team this to help Sydney out. I'm broke. Let's go and get an egg for Sydney."
    hook = "Sydney's money problems became a team mission 😭"
    assert captions._hook_problem(captions.untitle(captions._title_case(hook), hook, text), text) == ""
    assert captions.post_title("The plan to help broke Sydney took a turn 😂", text) == "The Plan To Help Broke Sydney Took A Turn 😂"
    assert "Drake" in captions.untitle("Sydney Became A Drake Fan 😭", hook, text)      # a made-up name is still caught


def test_the_share_is_spread_over_the_day(fake, monkeypatch):
    monkeypatch.setattr(claudeplan, "FULL_BY", 18)
    real = time.localtime
    at = lambda h: monkeypatch.setattr(claudeplan.time, "localtime", lambda *a: time.struct_time((2026, 12, 23, h, 0, 0, 2, 357, 0)) if not a else real(*a))
    at(0)
    assert claudeplan.share() == claudeplan.START
    monkeypatch.setattr(claudeplan, "_today", lambda: "2026-12-23")
    claudeplan._save(day="2026-12-23", n=claudeplan.START)
    assert not claudeplan.usable() and not claudeplan.test()[0] and _write()["model"] == "writer" and not fake.calls()
    assert not claudeplan.status()["error"]                     # only waiting for more, nothing is wrong
    at(9)
    assert claudeplan.share() == 70 and claudeplan.usable() and _write()["model"] == "claude"
    at(23)
    assert claudeplan.share() == claudeplan.DAILY_MAX


def test_slurs_never_go_out(client, fake, ready):
    import autopost
    import db
    import publishing
    uid, cid, local, check = ready
    for bad in ("This nigga did NOT just say that 😭", "He called him a FAGGOT 💀", "N*ggas were stunned 😭", "Bro is retarded 😭"):
        assert captions.slur(bad), bad
        assert captions._hook_problem(bad, bad + " and more") == "it had a slur in it" and captions.post_title(bad, bad) == ""
    for ok in ("Nigeria won it all 😭", "He was snacking on a spicy fig 😂", "The Maine coon took over 😂", "Chat said flag that 💀",
               "Kai lost his niece's bag 😭", "Speed is cooking 💀", "Nobody expected the dynamite 😳"):
        assert not captions.slur(ok), ok
    c = db.get_clip(cid)
    cap = {**json.loads(c["cap"]), "post_title": "This Nigga Thought Bro Was Getting Robbed 😭"}
    db.update("clips", cid, cap=json.dumps(cap))
    c = db.get_clip(cid)
    db.update("clips", cid, autocheck=json.dumps({"ok": True, "confidence": 95, "scores": [FINE], "problems": [], "for": autopost._cap_key(c),
                                                 "v": autopost.CHECK_V}))
    assert not autopost.passed(db.get_clip(cid), autopost.settings(uid))        # passed before slurs were looked for
    assert any("slur" in p for p in check()["problems"]) and not fake.calls()
    with pytest.raises(ValueError, match="slur"):
        publishing.start(uid, db.get_clip(cid), "youtube", autopost.body_for(db.get_clip(cid), autopost.settings(uid)), how="scheduled")
