#!/usr/bin/env python3
"""Checks the byte_index method (single-file audio read by byte ranges from the file's own index), the way YouTube's DASH
audio is read: WebM with the index after the media, WebM with it in front, and DASH M4A with a sidx box. The audio is the
rig's, so the beep must land at 1500 s. Usage: test_byteindex.py [RIGDIR]"""
import subprocess, sys, tempfile, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import engine, source, devtools.rig_server as rs  # noqa

RIG = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rig/r30")
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def beep_time(wav):
    x = engine._read_wav(wav, 0, engine._wav_seconds(wav))
    n = 800
    m = len(x) // n
    sp = np.abs(np.fft.rfft(x[:m * n].reshape(m, n) * np.hanning(n), axis=1))
    k = int(round(1000 / (16000 / n)))
    band = sp[:, k - 1:k + 2].sum(axis=1) / (sp.sum(axis=1) + 1e-6)
    hit = np.where((band > 0.5) & (sp[:, k - 1:k + 2].sum(axis=1) > 20))[0]
    return hit[0] * n / 16000 if len(hit) else None


d = RIG / "byteindex"
d.mkdir(exist_ok=True)
ff = engine.ffmpeg()
if not (d / "a.m4a").exists():
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(RIG / "full.mp4"), "-vn", "-c:a", "libopus", "-b:a", "48k", "-dash", "1",
                    "-cluster_time_limit", "5000", "-f", "webm", str(d / "end.webm")], check=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(d / "end.webm"), "-c", "copy", "-cues_to_front", "1", "-dash", "1",
                    "-f", "webm", str(d / "front.webm")], check=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(RIG / "full.mp4"), "-vn", "-c:a", "aac", "-b:a", "64k", "-f", "mp4",
                    "-movflags", "+dash+global_sidx", "-frag_duration", "5000000", str(d / "a.m4a")], check=True)
srv, port = rs.start(RIG, 0, 0)
for name, ext in (("end.webm", "webm"), ("front.webm", "webm"), ("a.m4a", "m4a")):
    url = f"http://127.0.0.1:{port}/byteindex/{name}"
    f = {"id": "a", "url": url, "protocol": "http", "height": None, "tbr": 48, "video": False, "audio": True, "ext": ext,
         "headers": {}, "drm": False, "filesize": None}
    s = source.Source({"kind": "page", "url": url, "key": "t:" + name, "platform": "youtube", "duration": 1800,
                       "fmts": {"audio": f}, "max_height": 1080})
    check(f"{name}: byte_index is tried first", s.methods_for("audio")[:1] == ["byte_index"], s.methods_for("audio"))
    time.sleep(0.3)        # let the 1-byte range check from methods_for() finish before counting
    rs.STATS.update(bytes=0, requests=0, by_kind={}, log=[])
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"
        t = time.time()
        r = s.audio_wav(1490, 1520, wav, "x")
        bt = beep_time(wav)
        check(f"{name}: 30 s read by {r['method']}", r["method"] == "byte_index" and abs(engine._wav_seconds(wav) - 30) < 0.1,
              f"{engine._wav_seconds(wav):.2f}s in {time.time() - t:.2f}s")
        check(f"{name}: beep lands at 1500 s", bt is not None and abs(1490 + bt - 1500) < 0.2, f"beep at {1490 + (bt or 0):.2f}")
        size = (d / name).stat().st_size
        check(f"{name}: fetched a small part of the file", rs.STATS["bytes"] < size * 0.1,
              f"{rs.STATS['bytes'] / 1e3:.0f} KB of {size / 1e6:.1f} MB in {rs.STATS['requests']} requests")
        check(f"{name}: meter equals what the server sent", s.meter.total() == rs.STATS["bytes"], f"{s.meter.total()} vs {rs.STATS['bytes']}")

# YouTube-style footage: the picture as an HLS playlist without sound, the sound as one plain indexed file


def flash_time(mp4):
    r = subprocess.run([ff, "-loglevel", "error", "-i", str(mp4), "-vf", "scale=16:9,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    fr = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 144)
    info = engine.probe_info(mp4)
    hit = np.where(fr.mean(axis=1) > 235)[0]
    return hit[0] / (info.get("fps") or 15) if len(hit) else None


v = d / "v"
if not (v / "index.m3u8").exists():
    v.mkdir(exist_ok=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(RIG / "full.mp4"), "-an", "-c:v", "copy", "-f", "hls", "-hls_time", "4",
                    "-hls_playlist_type", "vod", "-hls_segment_filename", str(v / "seg_%05d.ts"), str(v / "index.m3u8")], check=True)
for name, ext in (("a.m4a", "m4a"), ("end.webm", "webm")):
    fin = {"id": "v", "url": f"http://127.0.0.1:{port}/byteindex/v/index.m3u8", "protocol": "hls", "height": 720, "tbr": 2500,
           "video": True, "audio": False, "ext": "mp4", "headers": {}, "drm": False}
    fa = {"id": "a", "url": f"http://127.0.0.1:{port}/byteindex/{name}", "protocol": "http", "height": None, "tbr": 64,
          "video": False, "audio": True, "ext": ext, "headers": {}, "drm": False}
    s = source.Source({"kind": "page", "url": "x", "key": "yt:" + name, "platform": "youtube", "duration": 1800,
                       "fmts": {"final": fin, "final_audio": fa, "audio": fa}, "max_height": 1080})
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.mp4"
        r = s.video_segment(1490, 1520, out)
        ft = flash_time(out)
        wav = Path(td) / "c.wav"
        engine.run([ff, "-y", "-loglevel", "error", "-i", str(out), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
        bt = beep_time(wav)
        check(f"footage with separate {ext} sound read by {r['method']}", r["method"] == "hls_segments", r["method"])
        check(f"footage with separate {ext} sound: picture lands at 1500 s", ft is not None and abs(r["start"] + ft - 1500) < 0.2,
              f"flash at {r['start'] + (ft or 0):.2f}")
        check(f"footage with separate {ext} sound: sound in sync with picture", ft is not None and bt is not None and abs(bt - ft) < 0.1,
              f"beep {bt}, flash {ft}")
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
