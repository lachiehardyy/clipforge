"""QC agent on real files made with ffmpeg: a good 9:16 clip passes, a wrong-size or black clip fails."""
import subprocess

import pytest

import engine
import qc


def _make(path, w=1080, h=1920, dur=4, black=False, silent=False):
    v = f"color=c=black:s={w}x{h}:d={dur}" if black else f"testsrc2=s={w}x{h}:d={dur}"
    a = f"anullsrc=r=44100:cl=stereo:d={dur}" if silent else f"sine=f=440:d={dur}"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", v, "-f", "lavfi", "-i", a,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
                   check=True)
    return path


@pytest.fixture(scope="module")
def tmp(tmp_path_factory):
    return tmp_path_factory.mktemp("qc")


def test_good_clip_passes(tmp):
    f = _make(tmp / "good.mp4")
    r = qc.check(f, {"t0": 10.0, "t1": 13.3, "captions": 1})
    assert r["ok"], r
    assert {c["key"] for c in r["checks"]} >= {"format", "codec", "audio", "duration", "black", "silent"}


def test_wrong_size_fails_and_is_fixable(tmp):
    f = _make(tmp / "wide.mp4", 1280, 720)
    r = qc.check(f, {"t0": 10.0, "t1": 13.3})
    assert not r["ok"] and r["fixable"]
    assert any(c["key"] == "format" and not c["ok"] for c in r["checks"])


def test_black_silent_clip_fails(tmp):
    f = _make(tmp / "black.mp4", black=True, silent=True)
    r = qc.check(f, {"t0": 0.0, "t1": 3.3})
    bad = {c["key"] for c in r["checks"] if not c["ok"]}
    assert "black" in bad and "silent" in bad
    assert not r["ok"] and not r["fixable"]


def test_cut_word_at_end_is_caught(tmp):
    f = _make(tmp / "w.mp4")
    words = [{"w": "hello", "s": 0.5, "e": 0.9}, {"w": "everybody", "s": 3.6, "e": 4.4}]
    r = qc.check(f, {"t0": 0.2, "t1": 3.3}, words)
    end = next(c for c in r["checks"] if c["key"] == "end")
    assert not end["ok"] and "everybody" in end["detail"]


def test_caption_styles_render_ass(tmp):
    for style in engine.CAPTION_STYLES:
        p = tmp / f"{style}.ass"
        engine.build_ass([{"w": "no", "s": 0, "e": 0.3}, {"w": "way!", "s": 0.3, "e": 0.7}], 0, 1080, 1920, p,
                         style=style, size_pct=120)
        txt = p.read_text()
        assert "Style: Default" in txt and "Dialogue: 0" in txt
    assert "NO" not in (tmp / "minimal.ass").read_text().split("[Events]")[1]
