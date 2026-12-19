"""The loudness step turns the whole clip up or down by one fixed amount; only the loudest instants are limited.
(19 Dec: the old two-pass loudnorm switched to moving volume on stream audio that peaks near 0 dB.)"""
import subprocess

import numpy as np
import pytest

import engine


def _stream_like(path):
    # quiet talk-like noise with a short, very loud burst every 6 s (peaks near full scale, like stream audio)
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "anoisesrc=d=24:c=pink:a=0.01:r=48000",
                    "-f", "lavfi", "-i", "sine=f=440:d=24:r=48000",
                    "-f", "lavfi", "-i", "color=c=gray:s=320x180:d=24:r=30",
                    "-filter_complex", "[1:a]volume='if(lt(mod(t,6),0.15),7.9,0)':eval=frame[b];"
                    "[0:a][b]amix=inputs=2:normalize=0,aformat=channel_layouts=stereo[a]",
                    "-map", "2:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)],
                   check=True)


def _pcm(path, af):
    out = subprocess.run([engine.ffmpeg(), "-loglevel", "error", "-ss", "2", "-t", "20", "-i", str(path), "-af", af,
                          "-ac", "1", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32)


def _quiet_level(x):
    """Per second: the level of the talk under the bursts (30th percentile of 50 ms blocks), in dB."""
    secs = []
    for i in range(len(x) // 48000):
        blocks = x[i * 48000:(i + 1) * 48000].reshape(-1, 2400)
        secs.append(20 * np.log10(np.percentile(np.sqrt((blocks ** 2).mean(1)), 30) + 1e-12))
    return np.array(secs)


@pytest.mark.skipif(not engine.has_filter("alimiter"), reason="this ffmpeg has no alimiter")
def test_one_fixed_gain_and_no_peaks_over_the_limit(tmp_path):
    src = tmp_path / "src.mp4"
    _stream_like(src)
    plan = engine.loudness_plan(src, 2, 20)
    assert plan and plan.startswith("volume=") and "loudnorm" not in plan
    before = _pcm(src, "aresample=48000")
    after = _pcm(src, "aresample=async=1:first_pts=0," + engine.sound_tail(plan, 20))
    gain = _quiet_level(after) - _quiet_level(before)
    assert gain.max() - gain.min() < 1.0          # steady: no swelling, dipping or loud-start-then-drop
    assert 20 * np.log10(np.abs(after).max()) < -1.0


def test_jump_cut_measures_only_the_kept_pieces(tmp_path):
    src = tmp_path / "src.mp4"
    _stream_like(src)
    # keep only pieces without the loud bursts (bursts at 0, 6, 12, 18 s): the clip is quiet, so it gets a big boost
    pieces = [(2.0, 5.5), (7.0, 11.5), (13.0, 17.5)]
    whole = engine.loudness_plan(src, 2, 20)
    kept = engine.loudness_plan(src, 2, 20, pieces=pieces)
    g = lambda p: float(p.split("volume=")[1].split("dB")[0])
    assert g(kept) > g(whole) + 3
    _, graph = engine.jumpcut_graph(pieces, 2.0, 30, True, kept)
    assert "volume=" in graph and "loudnorm" not in graph
