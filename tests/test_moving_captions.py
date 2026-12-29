"""Animated captions (captionfx.py), exact word times (wordtimes.py) and setting them up (captionkit.py)."""
import json
from pathlib import Path

import captionfx
import captionkit
import censor
import engine
import wordtimes


def W(text, t=0.0, d=0.25, gap=0.0):
    out = []
    for w in text.split():
        out.append({"w": w, "s": round(t, 3), "e": round(t + d, 3)})
        t += d + gap
    return out


def lines(words, style="punch", length=30.0, **k):
    return captionfx.plan(words, 0.0, length, style, engine.CAPTION_STYLES[style], **k)


def said(ls):
    return [" ".join(w["t"] for w in ln["words"]) for ln in ls]


def test_lines_break_like_a_person_would():
    assert said(lines(W("oh my god. what are you doing, bro?"))) == ["OH MY GOD", "WHAT ARE YOU", "DOING", "BRO?"]
    assert said(lines(W("he was cooked"))) == ["HE WAS COOKED"]          # doesn't end on "was"
    a, b = W("wait"), W("what", t=2.0)
    assert said(lines(a + b)) == ["WAIT", "WHAT"]                        # a pause


def test_full_stops_go_but_questions_and_shouting_stay():
    assert said(lines(W("chat. 25,000 no! why? wait..."), "clean")) == ["chat", "25,000 no!", "why?", "wait..."]


def test_a_word_shows_when_it_is_said_and_lines_do_not_blink():
    ls = lines(W("that guy", t=1.0) + W("so clean", t=1.7))
    assert [w["s"] for w in ls[0]["words"]] == [0.97, 1.22]
    assert ls[0]["e"] == ls[1]["s"]                                      # straight on to the next line
    ls = lines(W("that guy", t=1.0) + W("so clean", t=9.0))
    assert ls[0]["e"] < 2.0                                              # nobody talks: nothing on screen


def test_highlights_speakers_and_tags():
    ws = W("what is that")
    ws[2]["em"] = True
    w = [x for ln in lines(ws) for x in ln["words"]][-1]
    assert w["color"] == "#FFE100" and w["size"] > 1 and w["tilt"]
    two = [{**x, "sp": 0} for x in W("yes")] + [{**x, "sp": 1} for x in W("no", t=0.3)]
    ls = lines(two)
    assert len(ls) == 2 and ls[0]["words"][0]["color"] == "#FFFFFF" and ls[1]["words"][0]["color"] == "#7AD2FF"
    ws = W("ok [laughs] [music]")
    assert said(lines(ws, tags=True)) == ["OK", "*LAUGHS*"] and said(lines(ws)) == ["OK"]


def test_still_pictures_are_drawn_once():
    ls = lines(W("what", d=2.0))
    times, use = captionfx.moments(ls, 5.0)
    assert len(use) == 150 and len(times) < 20
    assert use[-1] is None and use[40] == use[30] == len(times) - 1


def test_every_style_has_a_moving_look():
    assert set(captionfx.LOOKS) == set(engine.CAPTION_STYLES)
    for k, sty in engine.CAPTION_STYLES.items():
        assert captionfx.look(k, sty, 100)["size"] > 0


def test_the_built_page_is_there():
    d = Path(captionfx.HERE) / "captionfx"
    assert {"index.html", "bundle.js", "bundle.js.map"} <= {f.name for f in (d / "dist").iterdir()}
    assert len(list((d / "dist").glob("*.ttf"))) == 2
    want = json.loads((d / "package.json").read_text())["dependencies"]
    lock = json.loads((d / "package-lock.json").read_text())["packages"]
    assert all(lock[f"node_modules/{k}"]["version"] == v for k, v in want.items())


def test_found_times_replace_rough_ones_only_when_they_can_be_right():
    ws = W("one two three four", t=1.0)
    segs = wordtimes.pieces(ws, 10.0)
    assert len(segs) == 1 and segs[0][2] == [0, 1, 2, 3]
    out, n = wordtimes.merge(ws, segs, [[[1.1, 1.3, 0.9], [9.0, 9.2, 0.9], None, [1.95, 2.2, 0.01]]])
    assert n == 1 and (out[0]["s"], out[0]["s0"]) == (1.1, 1.0)
    assert [w["s"] for w in out[1:]] == [w["s"] for w in ws[1:]]         # too far away, not found, too unsure
    assert all(a["e"] <= b["s"] and a["s"] < b["s"] for a, b in zip(out, out[1:]))


def test_words_stay_in_order_whatever_is_found():
    ws = W("a b c d e f", d=0.1)
    found = [[0.5, 0.55, 1], None, [0.1, 0.12, 1], None, [0.05, 0.3, 1], [0.05, 0.06, 1]]
    out, _ = wordtimes.merge(ws, [(0, 2, list(range(6)))], [found])
    assert all(a["s"] < b["s"] and a["e"] <= b["s"] and a["e"] > a["s"] for a, b in zip(out, out[1:]))


def test_pieces_split_at_pauses_and_do_not_overlap_words():
    ws = W("hello there") + W("next one", t=3.0)
    segs = wordtimes.pieces(ws, 60.0)
    assert [s[2] for s in segs] == [[0, 1], [2, 3]] and segs[0][1] <= 3.05 and segs[1][0] >= 0.45


def test_a_slur_is_muted_at_both_times():
    w = {"w": "retard", "s": 5.0, "e": 5.4, "s0": 4.6, "e0": 4.9}
    (a, b), = censor.mute([w])
    assert a <= 4.5 and b >= 5.5


def test_trouble_never_costs_a_clip(monkeypatch, tmp_path):
    ws = W("hello there")
    monkeypatch.setattr(captionkit, "ready", lambda k: True)
    monkeypatch.setattr(engine, "extract_audio", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no sound")))
    assert wordtimes.refine("x.mp4", ws) == ws
    monkeypatch.setattr(captionkit, "node", lambda: Path("/nowhere/node"))
    monkeypatch.setattr(captionkit, "home", lambda k: tmp_path)
    assert engine._moving_captions(ws, 0.0, 2.0, tmp_path / "fx", "punch", None, None, None) is None


def test_off_and_not_set_up(client, monkeypatch, tmp_path):
    monkeypatch.setattr(captionkit, "home", lambda k: tmp_path / k)
    assert not captionkit.ready("motion")
    (tmp_path / "motion").mkdir()
    (tmp_path / "motion" / "ready").write_text(captionkit.VERSION["motion"])
    monkeypatch.setattr(captionkit, "wanted", lambda k: True)
    assert captionkit.ready("motion")
    monkeypatch.setattr(captionkit, "wanted", lambda k: False)
    assert not captionkit.ready("motion")
    assert client.get("/api/edit-styles").json()["captions"]["motion"]["ready"] is True


def test_drawn_captions_are_laid_over_the_clip(monkeypatch, tmp_path):
    """The whole export with drawn captions, with the drawing itself replaced by plain red pictures."""
    from PIL import Image
    src, out = tmp_path / "s.mp4", tmp_path / "o.mp4"
    engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=640x360:d=4:r=30", "-f", "lavfi",
                "-i", "sine=d=4", "-c:v", "libx264", "-c:a", "aac", str(src)])

    def draw(props, dest, **_):
        pics = []
        for i in range(len(props["times"])):
            pics.append(Path(dest) / f"element-{i:03d}.png")
            Image.new("RGBA", (props["width"], props["height"]), (255, 0, 0, 255)).save(pics[-1])
        return pics
    monkeypatch.setattr(captionkit, "ready", lambda k: k == "motion")
    monkeypatch.setattr(captionfx, "draw", draw)
    rep = {}
    engine.render_clip(src, 0.5, 3.0, W("hello there", t=1.2), out, "blur", True, cap_style="punch", report=rep,
                       cards=[{"text": "Hook", "start": 0.0, "end": 1.0}])
    assert rep["captions"]["frames"] > 80

    def middle(at):
        f = tmp_path / "f.png"
        engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-ss", str(at), "-i", str(out), "-frames:v", "1", str(f)])
        r, _g, b = Image.open(f).convert("RGB").getpixel((540, int(1920 * 0.64)))
        return "red" if r > b else "blue"
    assert middle(0.3) == "blue" and middle(1.2) == "red" and middle(2.8) == "blue"
