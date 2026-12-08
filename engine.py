"""Media engine: ffmpeg lookup, download, transcription, and clip rendering."""
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

_ffmpeg = None
_models = {}
_warned = {"cascade": False}


# ---------------------------------------------------------------- ffmpeg

def ffmpeg():
    """System ffmpeg if present, otherwise the copy bundled with the imageio-ffmpeg package."""
    global _ffmpeg
    if _ffmpeg:
        return _ffmpeg
    p = shutil.which("ffmpeg")
    if not p:
        try:
            import imageio_ffmpeg
            p = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            p = None
    if not p:
        raise RuntimeError("ffmpeg was not found. Run start.bat / start.command again to install it.")
    _ffmpeg = p
    return p


def has_filter(name):
    out = subprocess.run([ffmpeg(), "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return re.search(rf"^\s*\S+\s+{name}\s", out, re.M) is not None


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + (r.stderr or "")[-400:])
    return r


def probe(path):
    """Return (width, height, duration_seconds)."""
    err = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0.0
    v = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", err)
    if not v:
        raise RuntimeError("That file doesn't look like a video.")
    return int(v[1]), int(v[2]), dur


# ---------------------------------------------------------------- download

def _clean(msg):
    """Strip terminal colour codes and prefixes from yt-dlp messages."""
    return re.sub(r"\x1b\[[0-9;]*m", "", str(msg)).replace("ERROR: ", "").strip()


def friendly_download_error(raw):
    r = raw.lower()
    detail = raw[:220]
    if any(k in r for k in ("broken pipe", "connection broken", "timed out", "connection reset", "incomplete read", "remote end closed")):
        return ("The connection to the video site kept dropping. Press Try again. If it keeps happening, "
                "check your internet or turn off any VPN, or download the video yourself and upload the file instead. "
                f"Details: {detail}")
    if "sign in" in r or "confirm you" in r or "bot" in r:
        return ("The site is asking for a sign-in or bot check, which ClipForge can't do. Try another video, "
                f"or download it yourself and upload the file instead. Details: {detail}")
    if "private" in r or "unavailable" in r or "not available" in r:
        return f"That video isn't available to download (private, removed or region-locked). Details: {detail}"
    return f"The download failed: {detail}"


def download(url, dest_dir, progress):
    """Download with yt-dlp. progress(fraction, message). Returns (path, info)."""
    import yt_dlp
    dest_dir = Path(dest_dir)

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress(d.get("downloaded_bytes", 0) / total, f"Downloading… {int(100 * d.get('downloaded_bytes', 0) / total)}%")
        elif d.get("status") == "finished":
            progress(1.0, "Processing download…")

    base = {
        "merge_output_format": "mp4", "outtmpl": str(dest_dir / "source.%(ext)s"),
        "noplaylist": True, "quiet": True, "no_warnings": True, "no_color": True, "noprogress": True,
        "progress_hooks": [hook], "ffmpeg_location": ffmpeg(),
        # keep going through flaky connections: retry a lot, fetch in small chunks, time out stuck sockets
        "retries": 20, "fragment_retries": 20, "extractor_retries": 5, "file_access_retries": 5,
        "socket_timeout": 30, "http_chunk_size": 10 * 1024 * 1024, "concurrent_fragment_downloads": 4,
        # YouTube now needs a JavaScript runtime to unlock formats; deno is installed alongside ClipForge
        "js_runtimes": {"deno": {}, "node": {}},
    }
    attempts = ["bv*[height<=1080]+ba/b[height<=1080]/b", "b[height<=720]/b"]
    info, last = None, ""
    for i, fmt in enumerate(attempts):
        try:
            if i:
                progress(0.0, "Download hiccup. Retrying with a simpler format…")
            with yt_dlp.YoutubeDL({**base, "format": fmt}) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except yt_dlp.utils.DownloadError as e:
            last = _clean(e)
    if info is None:
        raise RuntimeError(friendly_download_error(last))
    files = sorted(dest_dir.glob("source.*"), key=lambda p: (p.suffix != ".mp4", -p.stat().st_size))
    files = [f for f in files if f.suffix not in (".part", ".ytdl", ".json")]
    if not files:
        raise RuntimeError("The download finished but no video file was found.")
    return files[0], {"title": info.get("title"), "duration": info.get("duration")}


# ---------------------------------------------------------------- transcription

def default_model():
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "medium", "cuda"
    except Exception:
        pass
    return "base", "cpu"


def extract_audio(video, wav, start=0.0, end=None):
    cmd = [ffmpeg(), "-y", "-loglevel", "error"]
    if start:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-i", str(video)]
    if end:
        cmd += ["-t", f"{max(end - start, 1):.2f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", str(wav)]
    run(cmd)


def _load_wav(path):
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None):
    """Return (words, language). words = [{"w","s","e"}] with absolute (offset-adjusted) times."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise RuntimeError("faster-whisper isn't installed. Run start.bat / start.command again.")
    default, device = default_model()
    size = model_size or default
    if (size, device) not in _models:
        if progress:
            progress(0.0, f"Loading speech model ({size}) – the first run downloads it…")
        _models[(size, device)] = WhisperModel(size, device=device, compute_type="auto")
    model = _models[(size, device)]
    kw = dict(word_timestamps=True, vad_filter=True, language=language or None)
    try:
        segments, info = model.transcribe(str(wav), **kw)
    except TypeError as e:
        # a too-new audio library (PyAV) can break faster-whisper's own decoder; we already have a clean
        # 16 kHz mono wav, so read it ourselves and hand over the samples instead
        if "metadata_errors" not in str(e):
            raise
        segments, info = model.transcribe(_load_wav(wav), **kw)
    words = []
    for seg in segments:
        for w in seg.words or []:
            t = w.word.strip()
            if t:
                words.append({"w": t, "s": round(w.start + offset, 2), "e": round(w.end + offset, 2)})
        if progress and total:
            progress(min(seg.end / total, 1.0), f"Transcribing… {int(100 * min(seg.end / total, 1.0))}%")
    return words, info.language


# ---------------------------------------------------------------- rendering

def face_center_x(video, start, end):
    """Median x of the largest face across sampled frames; None if no face/detector."""
    try:
        import cv2
        path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(path)
        if cascade.empty():
            raise RuntimeError
    except Exception:
        if not _warned["cascade"]:
            print("[clipforge] Face detector unavailable; using a centered crop.")
            _warned["cascade"] = True
        return None
    cap = cv2.VideoCapture(str(video))
    xs = []
    for k in range(8):
        cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * (k + 0.5) / 8) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        scale = 640 / frame.shape[1] if frame.shape[1] > 640 else 1.0
        if scale != 1.0:
            frame = cv2.resize(frame, None, fx=scale, fy=scale)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, 1.1, 5, minSize=(max(frame.shape[1] // 20, 20),) * 2)
        if len(faces):
            x, _, fw, _ = max(faces, key=lambda f: f[2] * f[3])
            xs.append((x + fw / 2) / scale)
    cap.release()
    return statistics.median(xs) if xs else None


def _ass_time(t):
    t = max(t, 0.0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def build_ass(words, cut_start, W, H, path, font="Arial", per_chunk=3):
    vertical = H > W
    fs = int(W * 0.075) if vertical else int(H * 0.06)
    margin_v = int(H * 0.22) if vertical else int(H * 0.08)
    outline = max(3, fs // 14)
    out = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
        f"{outline},2,2,60,60,{margin_v},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= per_chunk or re.search(r"[.?!,;:]$", w["w"]):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    for ci, chunk in enumerate(chunks):
        next_start = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else None
        for i, w in enumerate(chunk):
            start = w["s"] - cut_start
            if i + 1 < len(chunk):
                end = chunk[i + 1]["s"] - cut_start
            else:
                end = w["e"] + 0.15
                if next_start is not None:
                    end = min(end, next_start)
                end -= cut_start
            if end <= start:
                end = start + 0.1
            parts = []
            for j, cw in enumerate(chunk):
                txt = re.sub(r"[{}\\]", "", cw["w"]).upper()
                parts.append("{\\c&H7B4FFF&}" + txt + "{\\c&HFFFFFF&}" if j == i else txt)
            out.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{' '.join(parts)}")
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


def render_clip(video, start, end, words, out_path, layout="crop", captions=True, font="Arial"):
    """Cut [start, end] from video into out_path. layout: crop | blur | original."""
    W, H, _ = probe(video)
    cut_start = max(0.0, start - 0.2)
    dur = (end + 0.35) - cut_start
    if layout == "original":
        OW, OH = W // 2 * 2, H // 2 * 2
        base = f"[0:v]scale={OW}:{OH},setsar=1[base]"
    else:
        OW, OH = 1080, 1920
        if layout == "blur":
            base = (f"[0:v]split[a][b];"
                    f"[a]scale={OW}:{OH}:force_original_aspect_ratio=increase,crop={OW}:{OH},boxblur=25:3[bg];"
                    f"[b]scale={OW}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[base]")
        else:
            cw = min(W, int(H * 9 / 16)) // 2 * 2
            cx = face_center_x(video, start, end)
            cx = W / 2 if cx is None else cx
            x = int(min(max(cx - cw / 2, 0), W - cw))
            base = f"[0:v]crop={cw}:{H}:{x}:0,scale={OW}:{OH},setsar=1[base]"

    use_caps = captions and words and has_filter("ass")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        if use_caps:
            build_ass(words, cut_start, OW, OH, td / "subs.ass", font)
            graph = base + ";[base]ass=subs.ass[v]"
        else:
            graph = base + ";[base]null[v]"
        cmd = [ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{cut_start:.2f}", "-i", str(Path(video).resolve()),
               "-t", f"{dur:.2f}", "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(Path(out_path).resolve())]
        run(cmd, cwd=td)
    return use_caps


def thumbnail(video, at, out_path, width=360):
    run([ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{max(at, 0):.2f}", "-i", str(video),
         "-frames:v", "1", "-vf", f"scale={width}:-2", str(out_path)])
