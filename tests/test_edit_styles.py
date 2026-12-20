"""Editing styles (streamer / podcast / IRL), highlighted words, speaker colours, zooms, sound effects, the quality
standard, post titles and learning from results."""
import json
import shutil
import subprocess

import pytest

import db
import editstyle
import engine
from helpers import clip, me, project


def _w(text, t0=0.0, step=0.4):
    out, t = [], t0
    for x in text.split():
        out.append({"w": x, "s": round(t, 2), "e": round(t + step * 0.85, 2)})
        t += step
    return out


# ---------------------------------------------------------------- which style

@pytest.mark.parametrize("creator,title,profile,niche,want", [
    ("Kai Cenat Live", "KAI X SPEED STREAM", None, None, "streamer"),
    ("lacy - All Videos sorted by Date", "ranked grind", "viral", None, "streamer"),
    ("PowerfulJRE", "Joe Rogan Experience #2598 - Dave Smith", None, None, "podcast"),
    ("BadFriends", "Bad Friends Ep 210", None, None, "podcast"),
    ("Some Vlogger", "IRL in Tokyo at night", None, None, "irl"),
    ("", "cooking with grandma", "podcast", None, "podcast"),
    ("", "random upload", None, None, "other"),
    ("TJR", "Trading live", None, "trading", "streamer"),
])
def test_category(creator, title, profile, niche, want):
    assert editstyle.category(profile, creator, title, niche) == want


def test_recipes_fit_the_brief():
    s, p, i = editstyle.recipe("streamer"), editstyle.recipe("podcast"), editstyle.recipe("irl")
    assert s["caption"] == "punch" and s["sfx_max"] > 0 and s["zoom"] == "punch"
    assert p["caption"] == "clean" and p["sfx_max"] == 0 and p["zoom"] == "push" and p["zoom_z"] < s["zoom_z"]
    assert 0 < i["sfx_max"] < s["sfx_max"] and i["zoom_max"] < s["zoom_max"]
    assert editstyle.recipe("podcast", {"sfx_max": 2, "nonsense": 1})["sfx_max"] == 2


# ---------------------------------------------------------------- highlighted words

def test_emphasis_picks_payoff_names_money_and_stays_sparse():
    words = _w("so Kai walked in and the guard said you owe me $500 right now and he just left the building forever")
    pay = words[10]["s"]          # "$500"
    em = editstyle.emphasis(words, payoff_t=pay, names=["Kai"])
    picked = {words[i]["w"] for i in em}
    assert "Kai" in picked and "$500" in picked
    assert len(em) <= max(1, int(len(words) * 0.18))
    assert not any(i + 1 in em for i in em)          # never two in a row


def test_tags():
    assert editstyle.tag_for("[laughs]") == "*LAUGHS*"
    assert editstyle.tag_for("(Laughter)") == "*LAUGHS*"
    assert editstyle.tag_for("[screaming]") == "*SCREAMING*"
    assert editstyle.tag_for("[music]") is None and editstyle.tag_for("hello") is None


# ---------------------------------------------------------------- zooms and sound effects

def test_plan_zooms_on_payoff_and_reactions_with_spacing():
    words = _w("we went in there " * 6 + "NO! no way bro " + "and then " * 8)
    r = editstyle.recipe("streamer")
    fx = editstyle.plan(r, words, 0.0, words[-1]["e"], payoff_t=10.0)
    assert fx["zooms"] and fx["zooms"][0]["a"] >= 1.0
    whys = [z["why"] for z in fx["zooms"]]
    assert "payoff" in whys
    starts = sorted(z["a"] for z in fx["zooms"])
    assert all(b - a >= 3.5 for a, b in zip(starts, starts[1:]))
    assert len(fx["zooms"]) <= r["zoom_max"] and len(fx["sfx"]) <= r["sfx_max"]
    assert any(s["name"] == "boom" for s in fx["sfx"])          # the payoff gets the impact
    pod = editstyle.plan(editstyle.recipe("podcast"), words, 0.0, words[-1]["e"], payoff_t=10.0)
    assert pod["sfx"] == [] and all(z["kind"] == "push" for z in pod["zooms"])


def test_plan_uses_jump_cut_times():
    words = _w("one two three four five six seven eight nine ten " * 3)
    fx = editstyle.plan(editstyle.recipe("streamer"), words, 0.0, 12.0, payoff_t=8.0,
                        remap=lambda t: engine.remap_time(t, [(0.0, 4.0), (6.0, 12.0)]))
    pay = next(z for z in fx["zooms"] if z["why"] == "payoff")
    assert abs(pay["a"] - (4.0 + 2.0 - 0.05)) < 0.01


def test_zoom_filter_text():
    f = editstyle.zoom_filter([{"a": 1.0, "b": 2.5, "z": 1.18, "kind": "punch"}], 1080, 1920)
    assert "eval=frame" in f and "crop=1080:1920" in f and "clip((t-1.000)/0.12,0,1)" in f
    assert editstyle.zoom_filter([], 1080, 1920) is None


# ---------------------------------------------------------------- captions

def test_punch_captions_highlight_and_colour_speakers(tmp_path):
    words = _w("bro you really thought that was gonna work I mean it worked last time")
    for i, w in enumerate(words):
        w["sp"] = 0 if i < 7 else 1
    words[3]["em"] = True
    words.insert(5, {"w": "[laughs]", "s": 2.0, "e": 2.3})
    p = tmp_path / "s.ass"
    engine.build_ass(words, 0.0, 1080, 1920, p, style="punch", tags=True)
    txt = p.read_text()
    assert "Style: Default,Anton," in txt                     # the shipped condensed font
    assert "&H00E1FF&" in txt                                 # a highlighted word in yellow
    assert engine.SPEAKER_COLOURS[1] in txt                   # the second speaker in light blue
    assert "*LAUGHS*" in txt
    dialogues = [l for l in txt.splitlines() if l.startswith("Dialogue: 0")]
    assert all(len(l.split(",,", 1)[1].replace("\\N", " ").split("{")[0].split()) <= 3 for l in dialogues[:3])
    p2 = tmp_path / "plain.ass"
    engine.build_ass(words, 0.0, 1080, 1920, p2, style="bold")
    assert "*LAUGHS*" not in p2.read_text() and "[laughs]" not in p2.read_text()


def test_fonts_ship():
    for f in engine.FONT_FILES.values():
        assert (engine.FONTS_DIR / f).exists()
    assert engine.caption_font("punch") == "Anton" and engine.caption_font("bold") == "Arial"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_render_with_editing_style(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=14",
                    "-f", "lavfi", "-i", "sine=f=220:d=14", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(src)], check=True)
    words = _w("this is a test of the editing style and NO! it works " * 2, t0=1.0, step=0.5)
    rep = {}
    out = tmp_path / "out.mp4"
    engine.render_clip(src, 1.0, 12.0, words, out, "blur", True, cap_style="punch", report=rep,
                       edit={"recipe": editstyle.recipe("streamer"), "payoff_t": 8.0, "peak_t": 8.0, "names": []})
    assert engine.probe(out)[:2] == (1080, 1920)
    assert rep["edit"]["category"] == "streamer" and rep["edit"]["zooms"] >= 1 and rep["edit"]["sfx"]


# ---------------------------------------------------------------- sound effects

def test_sfx_files(tmp_path):
    import wave
    import sfx
    for n in sfx.NAMES:
        p = sfx.write(n, tmp_path / f"{n}.wav")
        with wave.open(str(p)) as w:
            assert w.getframerate() == 48000 and 0.3 < w.getnframes() / 48000 < 1.2
    g, lab = sfx.mix_graph("aout", [{"t": 1.0, "name": "boom", "vol": 0.3}], 3)
    assert "[3:a]" in g and "adelay=1000|1000" in g and "normalize=0" in g and lab == "amixed"


# ---------------------------------------------------------------- the quality standard

def test_loud_only_is_not_a_moment():
    import judge
    loud = "bro bro what the fuck bro no way bro yo yo yo what bro nah nah bro what the fuck yo " * 2
    assert judge.substance(loud)[0]
    story = ("So one day my landlord texts me asking for rent, and I told him the check was in the mail. Turns out "
             "he was standing right outside my door the whole time watching me lie. No way bro.")
    assert not judge.substance(story)[0]
    c = {"start": 0.0, "end": 25.0, "text": loud, "subs": {"hook": 70, "flow": 60, "value": 60, "trend": 60},
         "peak_t": 15.0}
    j = judge.evaluate(c)
    assert j["quality"]["checks"][0]["ok"] is False
    assert any("nothing much happens" in w for w in j["weaknesses"])
    assert j["recommendation"] != "publish"


def test_quality_passes_a_good_moment():
    import judge
    text = ("Wait, you really thought she would say yes? I asked her out in front of the whole class. "
            "She looked at me and said who are you. The whole room went silent and my teacher started laughing.")
    c = {"start": 0.0, "end": 24.0, "text": text, "words": _w(text), "subs": {"hook": 80, "flow": 75, "value": 80, "trend": 70},
         "peak_t": 16.0}
    q = judge.evaluate(c)["quality"]
    assert q["pass"] and q["of"] == 6


def test_autopost_skips_clips_that_miss_the_standard():
    import autopost
    c = {"transcript": "a b c", "judge": json.dumps({"quality": {"pass": False, "checks": [
        {"key": "payoff", "label": "Satisfying payoff", "ok": False, "detail": "x"}]}}), "t0": 0, "t1": 30}
    probs = autopost.rule_problems(c, {"title": "", "main": ""})
    assert any("quality standard" in p and "satisfying payoff" in p for p in probs)


def test_ai_answers_fold_into_value():
    import scoring
    assert scoring._apply_standard({"value": 90, "loud_only": True})["value"] <= 40
    assert scoring._apply_standard({"value": 80, "share": 20})["value"] < 80
    assert scoring._apply_standard({"value": 70, "payoff": False})["value"] == 62


# ---------------------------------------------------------------- post titles

def test_post_title_is_checked_like_a_hook():
    import captions
    text = "Kai told Speed he smells like outside and Speed said he is going home"
    names = "Kai Cenat Kai IShowSpeed Speed"
    assert captions.post_title("Kai Told Speed He Smells Like Outside 😭", text, names).startswith("Kai Told Speed")
    assert captions.post_title("Drake Roasted Kai For 10 Million Dollars 😭", text, names) == ""
    assert captions.post_title("I got roasted 😭", text, names) == ""
    out = captions.post_title("Speed almost went home over this", text, names)
    assert out.startswith("Speed Almost Went Home") and captions._EMOJI_ANY.search(out)


def test_editing_the_hook_by_hand_drops_the_ai_post_title():
    import captions
    old = {"title": "Kai Was Not Ready 😭", "main": "x", "post_title": "Kai Told Speed He Smells 😭"}
    assert captions.clean({"title": "Kai Was Not Ready 😭", "main": "x"}, old)["post_title"] == old["post_title"]
    assert "post_title" not in captions.clean({"title": "My own hook", "main": "x"}, old)


def test_publish_uses_post_title():
    import autopost
    c = {"cap": json.dumps({"title": "Hook 😭", "post_title": "Kai Told Speed He Smells 😭", "main": "m", "tags": []}),
         "title": "t"}
    assert autopost.body_for(c, {})["title"] == "Kai Told Speed He Smells 😭"


# ---------------------------------------------------------------- learning from results

def test_learns_to_drop_sound_effects_that_do_worse(client):
    import stylelearn
    uid = me(client)
    pid = project(uid)
    for k in range(10):
        a = clip(pid, decision="rejected" if k < 8 else "approved")
        db.update("clips", a, edit=json.dumps({"category": "streamer", "zooms": 1, "sfx": ["boom"]}), cap_style="punch")
        b = clip(pid, decision="approved" if k < 8 else "rejected")
        db.update("clips", b, edit=json.dumps({"category": "streamer", "zooms": 1, "sfx": []}), cap_style="punch")
    over, notes = stylelearn.learn(uid, "streamer")
    assert over.get("sfx_max", 99) <= 1 and notes
    assert stylelearn.learn(uid, "podcast") == ({}, [])
    r = client.get("/api/edit-styles").json()
    st = next(c for c in r["categories"] if c["category"] == "streamer")
    assert st["clips"] == 20 and st["learned"] and r["mode"] == "auto"


def test_edit_category_follows_settings(client):
    import pipeline
    uid = me(client)
    pid = project(uid)
    p = db.get_project(pid)
    db.set_setting(uid, "edit_style", "podcast")
    assert pipeline.edit_category(p, {}, None, "") == "podcast"
    db.set_setting(uid, "edit_style", "off")
    assert pipeline.edit_category(p, {}, None, "") is None
    cid = clip(pid)
    assert pipeline.edit_for(db.get_clip(cid), p) is None
    db.set_setting(uid, "edit_style", "")
    e = pipeline.edit_for(db.get_clip(cid), p)
    assert e and e["recipe"]["category"] in editstyle.CATEGORIES
