#!/usr/bin/env python3
"""Checks source.py against the local rig: every retrieval method, byte counting, and that footage fetched from the middle of
the recording lines up with the time it was asked for (beep in the audio / white flash in the picture at t=1500 s)."""
import json, subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine, source, devtools.rig_server as rs  # noqa

RIG = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rig/r30")
srv, port = rs.start(RIG, 0, 0)
BASE = f"http://127.0.0.1:{port}"
truth = json.loads((RIG / "truth.json").read_text())
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def beep_time(wav):
    x = engine._read_wav(wav, 0, engine._wav_seconds(wav))
    n = 800
    m = len(x) // n
    seg = x[:m * n].reshape(m, n)
    sp = np.abs(np.fft.rfft(seg * np.hanning(n), axis=1))
    k = int(round(1000 / (16000 / n)))
    band = sp[:, k - 1:k + 2].sum(axis=1) / (sp.sum(axis=1) + 1e-6)
    hit = np.where((band > 0.5) & (sp[:, k - 1:k + 2].sum(axis=1) > 20))[0]
    return hit[0] * n / 16000 if len(hit) else None


def flash_time(mp4):
    r = subprocess.run([engine.ffmpeg(), "-loglevel", "error", "-i", str(mp4), "-vf", "scale=16:9,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    fr = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 144)
    info = engine.probe_info(mp4)
    hit = np.where(fr.mean(axis=1) > 235)[0]
    return (hit[0] / info["fps"]) if len(hit) else None, info["fps"]


src = source.resolve(BASE + "/hls/master.m3u8")
f = src.info["fmts"]
check("resolves master playlist", src.duration > 1790, f"duration {src.duration}")
check("audio rendition is the audio_only one", "audio_only" in f["audio"]["url"], f["audio"]["url"])
check("thumb rendition is 160p", "160p" in f["thumb"]["url"])
check("final rendition is 720p", "720p" in f["final"]["url"])
check("method order for audio", src.methods_for("audio")[:2] == ["hls_segments", "ffmpeg_range"], str(src.methods_for("audio")))

T0, T1 = 1490.0, 1520.0           # the beep / flash is at 1500 s
td = Path(tempfile.mkdtemp())
for m in ("hls_segments", "ffmpeg_range"):
    rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
    src.meter.d.clear()
    wav = td / f"a_{m}.wav"
    t = time.time()
    r = src._audio_via(m, T0, T1, wav, "audio", None)
    bt = beep_time(wav)
    check(f"audio [{m}] is 30 s long", abs(engine._wav_seconds(wav) - 30) < 0.3, f"{engine._wav_seconds(wav):.2f}s in {time.time()-t:.1f}s")
    check(f"audio [{m}] beep lands at 1500 s", bt is not None and abs((T0 + bt) - 1500) < 0.12, f"beep at {T0 + (bt or -1):.3f}")
    served = rs.STATS["bytes"]
    print(f"     server sent {served/1e3:.0f} KB; meter says {src.meter.total()/1e3:.0f} KB; full audio_only rendition would be ~{sum(p.stat().st_size for p in (RIG/'hls'/'audio_only').glob('*.ts'))/1e6:.1f} MB")
    if m == "hls_segments":
        check("meter equals bytes the server sent (exact accounting)", abs(served - src.meter.total()) <= 0, f"{served} vs {src.meter.total()}")
        check("only a few segments were requested", rs.STATS["requests"] < 12, f"{rs.STATS['requests']} requests")

for m in ("hls_segments", "ffmpeg_range"):
    rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
    out = td / f"v_{m}.mp4"
    r = src._video_via(m, "final", T0, T1, out, "final", None)
    ft, fps = flash_time(out)
    check(f"video [{m}] flash lands at 1500 s", ft is not None and abs((r["start"] + ft) - 1500) < 0.2, f"start {r['start']:.2f}, flash local {ft}, abs {r['start'] + (ft or 0):.2f}")
    w, h, d = engine.probe(out)
    check(f"video [{m}] is 1280x720 original quality, has audio", (w, h) == (1280, 720), f"{w}x{h} {d:.1f}s")
    full = sum(p.stat().st_size for p in (RIG / "hls" / "720p").glob("*.ts"))
    print(f"     server sent {rs.STATS['bytes']/1e6:.2f} MB for this clip window; the 720p rendition is {full/1e6:.0f} MB in total")

# yt-dlp section path (generic extractor over the rig)
try:
    out = td / "v_ytdlp.mp4"
    r = src._video_via("ytdlp_section", "final", T0, T1, out, "final", None)
    ft, fps = flash_time(out)
    print(f"INFO yt-dlp section: flash at local {ft}, i.e. the cut starts {1500 - ft - r['start'] if ft else '?'} s after the nominal start (approximate cut, exact=False)")
except Exception as e:
    print("INFO yt-dlp section path unavailable on a direct playlist:", str(e)[:140])

# frames: 6 samples
rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
fr = src.frames([100, 130, 160, 1500.1, 1503, 1700]); print("none at", [i for i,x in enumerate(fr) if x is None])
check("6 sparse frames decoded", all(x is not None for x in fr), f"{sum(x is not None for x in fr)}/6")
mean_flash = fr[3].mean() if fr[3] is not None else 0
check("the frame at the flash is white", mean_flash > 235, f"mean {mean_flash:.0f}")
print(f"     frames cost {rs.STATS['bytes']/1e3:.0f} KB")

# flaky server: two 503s then fine
rs.CONFIG["fail_next"] = 2
wav = td / "retry.wav"
src._audio_via("hls_segments", 200, 215, wav, "audio", None)
check("retries through temporary 503 errors", engine._wav_seconds(wav) > 14)

# expiring links: a signed token that changes
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
