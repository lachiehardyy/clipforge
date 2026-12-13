#!/usr/bin/env python3
"""Build a synthetic "livestream recording" for testing ClipForge's stream-first analysis without any platform.

It writes, into the folder you give it:
  hls/master.m3u8          a master playlist with 720p, 360p, 160p and an audio-only rendition (4 s segments, VOD)
  full.mp4                 the same recording as one progressive file (for HTTP range requests / the old full download)
  truth.json               what really happens in it and when (used by the tests; never read by the app)

The audio is real synthesized speech (espeak-ng): calm "stream housekeeping" talk all the way through, plus a handful of
loud, excited moments spread across the WHOLE recording (so a scan that only looked at the start would miss them).
A beep is played, and the picture flashes white, every 5 minutes, so tests can check that footage fetched from the
middle of the recording lines up with the time it was asked for.

Needs: ffmpeg, espeak-ng, numpy.   Usage: make_rig.py OUTDIR [--minutes 30] [--fps 15] [--seed 7]
"""
import argparse
import json
import random
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 32000

_OPEN = ["So", "Okay so", "Alright", "Right now", "Honestly", "By the way", "Quick thing,", "Real quick,"]
_ACT = ["we are going to check the", "I need to fix the", "let me look at the", "somebody asked about the", "I want to talk about the",
        "we should queue up the", "I keep forgetting about the", "chat wants an update on the", "I was reading about the", "we will come back to the"]
_THING = ["camera angle", "new update", "lobby settings", "subscriber goal", "overlay colours", "keyboard setup", "microphone level",
          "map rotation", "weekend schedule", "giveaway rules", "sponsor message", "controller bindings", "stream title", "food order",
          "headset", "patch notes", "ranked ladder", "discord server", "merch drop", "sound alerts", "lighting", "monitor settings"]
_TAIL = ["before we continue.", "in a minute.", "after this round.", "when I get a second.", "because it matters.", "for later.",
         "and then we move on.", "so remind me.", "if that is okay with everyone.", "like I said earlier."]


def calm_line(rnd):
    return f"{rnd.choice(_OPEN)} {rnd.choice(_ACT)} {rnd.choice(_THING)} {rnd.choice(_TAIL)}"

MOMENTS = [
    # (kind, lines)
    ("rage", ["No way. No way. Bro what the hell.", "He just lost ninety thousand dollars. I am screaming.",
              "That is crazy, bro that is actually crazy!"]),
    ("funny", ["Wait wait wait, what did you just say?", "Bro you cannot be serious right now.",
               "Ha ha ha ha, I am dying, that is so funny, I am crying."]),
    ("clutch", ["Oh my god, oh my god, no no no no!", "He is behind me, bro he is right behind me, run!",
                "Let's go! Let's go! Did you see that? That was insane!"]),
    ("drama", ["Chat are you kidding me, he is lying right now.", "You are lying bro, stop lying to my face.",
               "I swear to god this is the worst thing that ever happened, I am done."]),
    ("jump", ["What was that?! Bro did you hear that?!", "Oh no way, no way, I am so scared, get out of there!",
              "Bro I almost died, my heart is going crazy, that was wild."]),
    ("win", ["Yes! Yes! We won! Bro we actually won a million dollars!", "I cannot believe it, that is insane, that is actually insane.",
             "Let's go chat, let's go, I love you guys so much!"]),
]


def tts(text, loud, tmp, idx):
    out = tmp / f"u{idx}.wav"
    args = ["espeak-ng", "-v", "en-us", "-s", "205" if loud else "160", "-p", "78" if loud else "45",
            "-a", "200" if loud else "70", "-w", str(out), text]
    subprocess.run(args, check=True, capture_output=True)
    with wave.open(str(out), "rb") as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        rate = w.getframerate()
    n = int(len(raw) * SR / rate)
    x = np.interp(np.linspace(0, len(raw) - 1, n), np.arange(len(raw)), raw)
    return x.astype(np.float32)


def words_with_times(text, start, dur):
    """Spread the words of an utterance over its audio, in proportion to their length."""
    ws = text.split()
    if not ws:
        return []
    total = sum(len(w) + 1 for w in ws)
    t, out = start, []
    for w in ws:
        d = dur * (len(w) + 1) / total
        out.append({"w": w, "s": round(t, 2), "e": round(t + d * 0.92, 2)})
        t += d
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--audio-only-test", action="store_true", help="skip the video encode (fast, for unit tests)")
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    dur = int(a.minutes * 60)
    tmp = Path(tempfile.mkdtemp(prefix="rig_"))
    mix = np.zeros(dur * SR + SR * 20, dtype=np.float32)
    rng = np.random.default_rng(a.seed)
    mix += (rng.standard_normal(len(mix)).astype(np.float32) * 0.004)          # room noise

    truth = {"duration": dur, "words": [], "moments": [], "beeps": [], "calm": []}
    idx = 0

    def place(x, at):
        i = int(at * SR)
        mix[i:i + len(x)] += x[:len(mix) - i]

    # moments spread across the whole recording (first one is not near the start)
    n_m = len(MOMENTS)
    slots = [dur * (k + 0.5) / n_m for k in range(n_m)]
    moment_at = [max(120, min(dur - 120, s + rnd.uniform(-dur * 0.03, dur * 0.03))) for s in slots]
    moment_at = [round(t) for t in moment_at]
    busy = []
    for (kind, lines), t0 in zip(MOMENTS, moment_at):
        t = float(t0)
        # a calm lead-in line so the moment has a setup
        lead_txt = calm_line(rnd)
        lead = tts(lead_txt, False, tmp, idx); idx += 1
        lead_at = t - len(lead) / SR - 1.2
        place(lead, lead_at)
        truth["words"] += words_with_times(lead_txt, lead_at, len(lead) / SR)
        for ln in lines:
            x = tts(ln, True, tmp, idx); idx += 1
            x = np.clip(x * 1.3, -0.98, 0.98)
            d = len(x) / SR
            place(x, t)
            truth["words"] += words_with_times(ln, t, d)
            t += d + rnd.uniform(0.3, 0.7)
        truth["moments"].append({"kind": kind, "start": float(t0), "end": round(t, 2),
                                 "lead_in": round(float(t0) - len(lead) / SR - 1.2, 2)})
        busy.append((t0 - 30, t + 10))
        # make some of the moments end in a burst of laughing-like noise
    # calm talk everywhere else
    t = 20.0
    while t < dur - 30:
        if any(a0 <= t <= b0 for a0, b0 in busy):
            t = max(b1 for a1, b1 in busy if a1 <= t <= b1) + 1
            continue
        txt = calm_line(rnd)
        x = tts(txt, False, tmp, idx); idx += 1
        d = len(x) / SR
        place(x, t)
        truth["words"] += words_with_times(txt, t, d)
        truth["calm"].append(round(t, 1))
        t += d + rnd.uniform(6, 22)
    # sync beeps + flashes every 5 minutes
    beep_len = 0.3
    for bt in range(300, dur - 5, 300):
        tt = np.arange(int(beep_len * SR)) / SR
        place((0.5 * np.sin(2 * np.pi * 1000 * tt)).astype(np.float32), float(bt))
        truth["beeps"].append(bt)
    mix = mix[:dur * SR]
    mix = np.clip(mix, -0.99, 0.99)
    wav = out / "audio_master.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())
    truth["words"].sort(key=lambda w: w["s"])
    truth["words"] = [w for w in truth["words"] if w["w"]]
    (out / "truth.json").write_text(json.dumps(truth))
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"audio done: {dur}s, {len(truth['moments'])} moments at {moment_at}")
    if a.audio_only_test:
        return

    # picture: a test pattern with a running timecode; red tint during each moment; white flash at each beep
    enables = "+".join(f"between(t,{m['start']},{m['end']})" for m in truth["moments"])
    flashes = "+".join(f"between(t,{b},{b + 0.3})" for b in truth["beeps"]) or "0"
    base = (f"testsrc2=size=1280x720:rate={a.fps}:duration={dur},format=yuv420p,"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=red@0.35:t=fill:enable='{enables}',"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=white@1:t=fill:enable='{flashes}'")
    hls = out / "hls"
    if hls.exists():
        shutil.rmtree(hls)
    for n in ("720p", "360p", "160p", "audio_only"):
        (hls / n).mkdir(parents=True)
    fc = (f"[0:v]split=3[a][b][c];[a]scale=1280:720[v0];[b]scale=640:360[v1];[c]scale=284:160[v2];"
          f"[1:a]asplit=4[a0][a1][a2][a3]")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", base, "-i", str(wav), "-filter_complex", fc,
           "-map", "[v0]", "-map", "[a0]", "-map", "[v1]", "-map", "[a1]", "-map", "[v2]", "-map", "[a2]", "-map", "[a3]",
           "-c:v", "libx264", "-preset", "ultrafast", "-g", str(a.fps * 2), "-keyint_min", str(a.fps * 2), "-sc_threshold", "0",
           "-b:v:0", "2500k", "-b:v:1", "800k", "-b:v:2", "250k", "-c:a", "aac", "-b:a:0", "128k", "-b:a:1", "96k",
           "-b:a:2", "64k", "-b:a:3", "64k", "-f", "hls", "-hls_time", "4", "-hls_playlist_type", "vod",
           "-hls_segment_filename", str(hls / "%v" / "seg_%05d.ts"), "-master_pl_name", "master.m3u8",
           "-var_stream_map", "v:0,a:0,name:720p v:1,a:1,name:360p v:2,a:2,name:160p a:3,name:audio_only",
           str(hls / "%v" / "index.m3u8")]
    print("encoding the picture (a few minutes)…", flush=True)
    subprocess.run(cmd, check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(hls / "720p" / "index.m3u8"), "-c", "copy",
                    "-movflags", "+faststart", str(out / "full.mp4")], check=True)
    wav.unlink()
    print("rig ready:", out)


if __name__ == "__main__":
    sys.exit(main())
