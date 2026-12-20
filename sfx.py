"""Subtle sound effects, made by ClipForge itself (no downloads, nothing anyone else owns).

  whoosh  a soft air sweep under a quick zoom
  boom    a low, short impact under the payoff

They are mixed quietly under the original sound (the voices always stay on top), and editstyle.plan() decides where,
at most a few per clip and only for creators whose style suits them (streamers, a little for IRL, never podcasts).
"""
import wave
from pathlib import Path

import numpy as np

SR = 48000
NAMES = ("whoosh", "boom")


def _whoosh(seed=3):
    n = int(0.55 * SR)
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n).astype(np.float32)
    t = np.arange(n) / SR
    # a low-pass whose cutoff sweeps up then down: the "air" moving past
    cut = 300 + 3200 * np.sin(np.pi * np.clip(t / 0.5, 0, 1)) ** 2
    alpha = 1 - np.exp(-2 * np.pi * cut / SR)
    y = np.zeros(n, dtype=np.float32)
    acc = 0.0
    for i in range(n):          # 26k samples: fast enough, and only done once per render
        acc += alpha[i] * (noise[i] - acc)
        y[i] = acc
    env = np.clip(t / 0.32, 0, 1) ** 2 * np.clip((0.55 - t) / 0.2, 0, 1)
    y = y * env
    return y / (np.abs(y).max() + 1e-9) * 0.9


def _boom():
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    f = 38 + 34 * np.exp(-t * 9)              # pitch drops from ~72 Hz to ~38 Hz
    phase = 2 * np.pi * np.cumsum(f) / SR
    body = np.sin(phase) * np.exp(-t * 4.2)
    rng = np.random.default_rng(5)
    click = rng.standard_normal(n) * np.exp(-t * 90) * 0.35
    k = 24
    click = np.convolve(click, np.ones(k) / k, mode="same")     # soften the attack
    y = body + click
    y *= np.clip(t / 0.004, 0, 1)
    return (y / (np.abs(y).max() + 1e-9) * 0.95).astype(np.float32)


_MAKERS = {"whoosh": _whoosh, "boom": _boom}


def write(name, path):
    """Write one effect as a 48 kHz mono WAV. -> the path."""
    y = _MAKERS[name]()
    pcm = (np.clip(y, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return Path(path)


def mix_graph(main, events, first_input):
    """ffmpeg graph text that lays `events` ({"t", "name", "vol"}, seconds in the finished clip) under the sound
    labelled `main`, the effects being inputs first_input, first_input+1, ... in the same order. -> (graph, out label)"""
    parts, labels = [], []
    for k, ev in enumerate(events):
        ms = max(0, int(round(float(ev["t"]) * 1000)))
        parts.append(f"[{first_input + k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms},"
                     f"volume={float(ev.get('vol', 0.2)):.3f}[fx{k}]")
        labels.append(f"[fx{k}]")
    n = len(events) + 1
    parts.append(f"[{main}]aformat=channel_layouts=stereo[fxm];[fxm]{''.join(labels)}amix=inputs={n}:duration=first:"
                 f"dropout_transition=0:normalize=0,alimiter=limit=0.95:level=false[amixed]")
    return ";".join(parts), "amixed"
