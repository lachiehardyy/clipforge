"""Media engine: ffmpeg lookup, download, transcription, and clip rendering."""
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

import censor
import editstyle

import framing

os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")

_ffmpeg = None
_models = {}
_pipes = {}
_state = {"batched_ok": True}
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


class Cancelled(BaseException):
    """The person pressed Cancel. A BaseException on purpose: the 'except Exception' fallbacks must not swallow it."""


def run(cmd, cancel=None, **kw):
    if cancel is None:
        r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    else:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
        while True:
            try:
                out, err = p.communicate(timeout=0.4)
                break
            except subprocess.TimeoutExpired:
                if cancel():
                    p.kill()
                    p.communicate()
                    raise Cancelled()
        r = subprocess.CompletedProcess(cmd, p.returncode, out, err)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + (r.stderr or "")[-400:])
    return r


def probe_info(path):
    """Return {"w","h","dur","fps"} as the picture is *displayed* (phone videos with a rotation flag are swapped)."""
    err = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    d = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0.0
    v = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", err)
    if not v:
        raise RuntimeError("That file doesn't look like a video.")
    w, h = int(v[1]), int(v[2])
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?) degrees", err)
    if rot and round(abs(float(rot[1]))) % 180 == 90:
        w, h = h, w
    f = re.search(r"(\d+(?:\.\d+)?) fps", err)
    return {"w": w, "h": h, "dur": dur, "fps": float(f[1]) if f else 30.0, "audio": bool(re.search(r"Stream #.*Audio:", err))}


def probe(path):
    """Return (width, height, duration_seconds)."""
    i = probe_info(path)
    return i["w"], i["h"], i["dur"]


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


def ensure_ffmpeg_on_path():
    """yt-dlp's partial-download check only looks on the PATH, and the ffmpeg bundled with ClipForge has an odd file name.
    Put a plain `ffmpeg` (a link to whichever one we use) on the PATH so partial downloads work on a Mac with no ffmpeg installed."""
    if shutil.which("ffmpeg"):
        return
    import tempfile
    d = Path(tempfile.gettempdir()) / f"clipforge-tools-{os.getuid() if hasattr(os, 'getuid') else 0}"
    d.mkdir(exist_ok=True)
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    link = d / name
    if not link.exists():
        try:
            link.symlink_to(ffmpeg())
        except Exception:
            shutil.copy2(ffmpeg(), link)
    os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def _ydl_base(extra=None):
    return {
        "noplaylist": True, "quiet": True, "no_warnings": True, "no_color": True, "noprogress": True,
        "ffmpeg_location": ffmpeg(),
        # keep going through flaky connections: retry a lot, fetch in small chunks, time out stuck sockets
        "retries": 20, "fragment_retries": 20, "extractor_retries": 5, "file_access_retries": 5,
        "socket_timeout": 30, "http_chunk_size": 10 * 1024 * 1024, "concurrent_fragment_downloads": 4,
        # YouTube now needs a JavaScript runtime to unlock formats; deno is installed alongside ClipForge
        "js_runtimes": {"deno": {}, "node": {}},
        **(extra or {}),
    }


def extract_limited(url, opts, limit=150):
    """yt-dlp extract_info(download=False) with an overall time limit. A single stalled request inside yt-dlp once held a
    real YouTube look-up for 21 minutes, so a stuck look-up is abandoned (its thread is left to finish on its own) and
    TimeoutError is raised instead."""
    import threading
    import yt_dlp
    box = {}

    def go():
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                box["d"] = ydl.extract_info(url, download=False)
        except BaseException as ex:      # noqa: BLE001  (re-raised in the caller's thread)
            box["e"] = ex
    t = threading.Thread(target=go, daemon=True, name="ytdlp-lookup")
    t.start()
    t.join(limit)
    if t.is_alive():
        raise TimeoutError(f"the site took more than {limit} s to answer")
    if "e" in box:
        raise box["e"]
    return box.get("d")


def probe_url(url):
    """Quick look at a link (a few seconds): title, length, and whether a small audio-only stream exists.
    Returns None if it can't be read; the caller then falls back to the plain download path."""
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL(_ydl_base({"skip_download": True})) as ydl:
            info = ydl.extract_info(url, download=False)
        fmts = info.get("formats") or []
        audio_only = any((f.get("vcodec") in (None, "none")) and f.get("acodec") not in (None, "none") for f in fmts)
        from source import released_at
        return {"title": info.get("title"), "duration": info.get("duration"), "audio_only": audio_only,
                "is_live": bool(info.get("is_live")), "released": released_at(info),
                "uploader": info.get("uploader") or info.get("channel")}
    except Exception:
        return None


def download_audio(url, dest_dir, progress):
    """Grab only a small audio stream (about 20 MB an hour) so transcription can start while the video downloads."""
    import yt_dlp
    dest_dir = Path(dest_dir)

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress(d.get("downloaded_bytes", 0) / total, "Getting the audio…")

    opts = _ydl_base({"format": "worstaudio[acodec!=none]/bestaudio/best", "outtmpl": str(dest_dir / "audio_src.%(ext)s"),
                      "progress_hooks": [hook]})
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    files = [f for f in dest_dir.glob("audio_src.*") if f.suffix not in (".part", ".ytdl", ".json")]
    if not files:
        raise RuntimeError("The audio download finished but no file was found.")
    return files[0]


def download(url, dest_dir, progress):
    """Download the video with yt-dlp. progress(fraction, message). Returns (path, info)."""
    import yt_dlp
    dest_dir = Path(dest_dir)

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress(d.get("downloaded_bytes", 0) / total, f"Downloading… {int(100 * d.get('downloaded_bytes', 0) / total)}%")
        elif d.get("status") == "finished":
            progress(1.0, "Processing download…")

    base = _ydl_base({"merge_output_format": "mp4", "outtmpl": str(dest_dir / "source.%(ext)s"),
                      "progress_hooks": [hook]})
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

CHUNK_S = 20 * 60      # transcribe in 20-minute pieces: bounded memory, steady progress
OVERLAP_S = 3.0        # each piece reads a little past its edges so no word is cut in half
BATCH = 8


def cpu_threads():
    """Use every fast core. (The speech engine defaults to only 4, which wastes most of a modern Mac.) On battery, half
    of them, so the Mac stays cool and the battery lasts."""
    try:
        import storage
        if storage.settings().get("gentle_mode") != "0" and storage.on_battery():
            return max(2, _cpu_threads() // 2)
        if storage.small_mac():
            return max(2, _cpu_threads() - 1)       # one fast core always free for you and the apps you're using
    except Exception:
        pass
    return _cpu_threads()


def _cpu_threads():
    n = os.cpu_count() or 4
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True, timeout=3).stdout.strip()
            if out.isdigit() and int(out) >= 2:
                return int(out)
        except Exception:
            pass
    return max(2, n)


def default_model():
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "medium", "cuda"
    except Exception:
        pass
    return "base", "cpu"


def extract_audio(video, wav, start=0.0, end=None, cancel=None):
    cmd = [ffmpeg(), "-y", "-loglevel", "error"]
    if start:
        cmd += ["-ss", f"{start:.2f}"]
    cmd += ["-i", str(video)]
    if end:
        cmd += ["-t", f"{max(end - start, 1):.2f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(wav)]
    run(cmd, cancel=cancel)


def _read_wav(path, start_s, end_s):
    """Read [start_s, end_s) of a 16 kHz mono wav as float32 samples (we decode it ourselves, which also
    sidesteps any audio-library version problems)."""
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        w.setpos(min(int(start_s * rate), w.getnframes()))
        raw = w.readframes(int(max(end_s - start_s, 0) * rate))
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def audio_energy(wav, offset=0.0, step=0.5):
    """Loudness over time: one number (dB) per half second, read from the 16 kHz wav in small pieces so even an
    8 hour stream is cheap. Yelling, screaming and sudden loud laughs show up as spikes."""
    import wave
    import numpy as np
    out = []
    with wave.open(str(wav), "rb") as w:
        rate = w.getframerate()
        n = int(rate * step)
        block = n * 240                                   # 2 minutes at a time
        while True:
            raw = w.readframes(block)
            if not raw:
                break
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            m = len(x) // n
            if m == 0:
                break
            rms = np.sqrt((x[:m * n].reshape(m, n) ** 2).mean(axis=1) + 1e-10)
            out.extend(np.round(20 * np.log10(rms + 1e-6), 1).tolist())
    return {"t0": offset, "step": step, "db": out}


def _wav_seconds(path):
    import wave
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def _load_model(size, device, progress):
    key = (size, device)
    if key in _models:
        return _models[key]
    from faster_whisper import WhisperModel
    if progress:
        progress(0.0, f"Loading speech model ({size}). The first run downloads it…")
    extra = {"cpu_threads": cpu_threads()} if device == "cpu" else {}
    try:
        m = WhisperModel(size, device=device, compute_type="float16" if device == "cuda" else "int8", **extra)
    except ValueError:  # this machine can't do that precision
        m = WhisperModel(size, device=device, compute_type="auto", **extra)
    _models[key] = m
    return m


# Scripts written without spaces between words. Whisper hands these back one piece at a time, and that is right for them.
_NOSPACE_RE = re.compile(r"[\u0E00-\u0EFF\u1000-\u109F\u1780-\u17FF\u3040-\u30FF\u3100-\u312F\u3400-\u4DBF"
                         r"\u4E00-\u9FFF\uF900-\uFAFF\uFF66-\uFF9F]")


def join_pieces(pieces):
    """Whisper's words as written, (text, start, end) with their leading space kept, made into whole words.
    For some languages (Chinese, Japanese, Thai...) Whisper gives one piece per token instead of one per word, and when
    such a stream has English in it the pieces are bits of words: "W", "he", "re", "'s". A piece with no space in
    front of it belongs to the word before it, unless either side is in a script that has no spaces at all."""
    out = []
    for raw, s, e in pieces:
        raw = str(raw or "")
        t = raw.strip()
        if not t:
            continue
        if out and raw[:1] not in (" ", "\t", "\n") and not _NOSPACE_RE.search(t[0]) \
                and not _NOSPACE_RE.search(out[-1][0][-1]):
            out[-1] = (out[-1][0] + t, out[-1][1], float(e))
        else:
            out.append((t, float(s), float(e)))
    return out


def _collect(segments, length_s, on_frac):
    out = []
    for seg in segments:          # pieces only join up inside one segment
        out += join_pieces([(w.word, w.start, w.end) for w in seg.words or []])
        on_frac(min(seg.end / max(length_s, 1.0), 1.0))
    return out


def _transcribe_chunk(model, audio, language, on_frac, task="transcribe", hints=""):
    """Fast path first (batched, greedy decoding); on any problem, redo this piece the plain way."""
    length_s = len(audio) / 16000.0
    kw = dict(word_timestamps=True, language=language, beam_size=1, condition_on_previous_text=False, temperature=0.0,
              task=task)
    if hints:
        kw["hotwords"] = hints
    if _state["batched_ok"]:
        try:
            from faster_whisper import BatchedInferencePipeline
            pipe = _pipes.get(id(model))
            if pipe is None:
                pipe = _pipes[id(model)] = BatchedInferencePipeline(model=model)
            segments, info = pipe.transcribe(audio, batch_size=BATCH, **kw)
            return _collect(segments, length_s, on_frac), info.language
        except Exception as e:
            print(f"[clipforge] Fast transcription unavailable ({type(e).__name__}: {e}); using the standard method.")
            _state["batched_ok"] = False
    segments, info = model.transcribe(audio, vad_filter=True, **kw)
    return _collect(segments, length_s, on_frac), info.language


MLX_REPOS = {"tiny": "mlx-community/whisper-tiny-mlx", "base": "mlx-community/whisper-base-mlx",
             "small": "mlx-community/whisper-small-mlx", "medium": "mlx-community/whisper-medium-mlx",
             "large-v3": "mlx-community/whisper-large-v3-mlx", "large-v3-turbo": "mlx-community/whisper-large-v3-turbo"}


def speech_model(size):
    """The speech model actually used. On a Mac with under 16 GB of memory, large-v3 runs as large-v3-turbo: almost the
    same accuracy, about half the memory and several times faster. (Full large-v3 on such a Mac fills the memory and
    makes the whole computer slow and unresponsive while it works.)"""
    if size == "large-v3":
        try:
            import storage
            if storage.ram_gb() < 16:
                return "large-v3-turbo"
        except Exception:
            pass
    return size


def _mlx_ok():
    import platform as _pf
    if _pf.system() != "Darwin" or _pf.machine() != "arm64":
        return False
    try:
        import mlx_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _transcribe_mlx(wav, model_size, language, offset, progress, english=False, hints=""):
    """Apple Silicon GPU transcription with MLX Whisper (only when the mlx-whisper package is installed)."""
    import mlx_whisper
    if progress:
        progress(0.05, "Transcribing on the Apple chip (MLX)…")
    repo = MLX_REPOS.get(model_size or "small", MLX_REPOS["small"])
    r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=repo, word_timestamps=True, language=language or None,
                               initial_prompt=hints or None)
    if english and (r.get("language") or language or "en") != "en":      # not English: the words in English instead
        if progress:
            progress(0.5, "Translating the speech into English…")
        r = {**mlx_whisper.transcribe(str(wav), path_or_hf_repo=repo, word_timestamps=True, task="translate",
                                      language=r.get("language") or language), "language": r.get("language") or language}
    words = []
    for seg in r.get("segments") or []:
        for t, s, e in join_pieces([(w.get("word", ""), w["start"], w["end"]) for w in seg.get("words") or []]):
            words.append({"w": t, "s": round(s + offset, 2), "e": round(e + offset, 2)})
    if progress:
        progress(1.0, "Transcribing… 100%")
    return words, r.get("language") or language


def wants_english(st):
    """Settings: speech in other languages is turned into English words (on unless switched off)."""
    return str((st or {}).get("english_words", "1")) != "0"


def transcribe(wav, model_size=None, language=None, offset=0.0, total=0.0, progress=None, english=False, hints=""):
    """Return (words, language). words = [{"w","s","e"}] with absolute (offset-adjusted) times; language is the one
    spoken. english=True: speech in another language comes back translated into English words (Whisper's translate
    task), so hooks, captions and burned-in words are English. Uses MLX Whisper on Apple Silicon when it is installed
    (falls back to faster-whisper if it fails). hints: names and words to expect ("Lacy, Clix, knight, bishop")."""
    model_size = speech_model(model_size)
    if _mlx_ok():
        try:
            return _transcribe_mlx(wav, model_size, language, offset, progress, english, hints)
        except Exception:
            import traceback
            traceback.print_exc()
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        raise RuntimeError("faster-whisper isn't installed. Run start.bat / start.command again.")
    default, device = default_model()
    model = _load_model(model_size or default, device, progress)
    length = _wav_seconds(wav)
    starts = [float(s) for s in range(0, max(int(length), 1), CHUNK_S)]
    words, lang = [], language or None
    task = "translate" if english and lang and lang != "en" else "transcribe"
    for k, cs in enumerate(starts):
        ce = min(cs + CHUNK_S, length)
        last = k == len(starts) - 1
        a0, a1 = max(0.0, cs - (OVERLAP_S if k else 0.0)), (length if last else min(length, ce + OVERLAP_S))
        audio = _read_wav(wav, a0, a1)
        if len(audio) < 1600:
            continue

        def on_frac(f, a0=a0, a1=a1):
            if progress:
                done = min((a0 + f * (a1 - a0)) / max(length, 1.0), 1.0)
                progress(done, f"Transcribing… {int(100 * done)}%")

        got, det = _transcribe_chunk(model, audio, lang, on_frac, task, hints)
        lang = lang or det           # detect the language once, then reuse it for the other pieces
        if english and task == "transcribe" and lang and lang != "en":
            task = "translate"       # not English: this piece again, and the rest, as English words
            got, _ = _transcribe_chunk(model, audio, lang, on_frac, task, hints)
        for t, s, e in got:
            abs_s = a0 + s
            if abs_s >= cs and (last or abs_s < ce):
                words.append({"w": t, "s": round(abs_s + offset, 2), "e": round(a0 + e + offset, 2)})
    return words, lang


# ---------------------------------------------------------------- rendering

def detect_faces(video, start, end, cancel=None):
    """Look at 8 frames spread over the clip. Returns the biggest face in each frame where one was found, as
    fractions of the picture: [(cx, cy, w, h), ...]. Empty if there is no face or no detector."""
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
        return []
    cap = cv2.VideoCapture(str(video))
    try:
        cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)   # phone videos: look at the picture the way it is displayed
    except Exception:
        pass
    found = []
    for k in range(8):
        if cancel and cancel():
            cap.release()
            raise Cancelled()
        cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * (k + 0.5) / 8) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        fw_full = frame.shape[1]
        scale = 800 / fw_full if fw_full > 800 else 1.0
        if scale != 1.0:
            frame = cv2.resize(frame, None, fx=scale, fy=scale)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        H, W = gray.shape
        faces = cascade.detectMultiScale(gray, 1.1, 6, minSize=(max(W // 40, 20),) * 2)
        if len(faces):
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            found.append(((x + fw / 2) / W, (y + fh / 2) / H, fw / W, fh / H))
    cap.release()
    return found


def face_center_x(video, start, end):
    """Where the speaker is, as a fraction (0..1) of the frame width; None if no face/detector."""
    f = detect_faces(video, start, end)
    return statistics.median(x[0] for x in f) if f else None


def scene_looks(video, start, end, cancel=None, n=10):
    """framing.look() on n frames spread over [start, end], each with its time "t" (seconds in the video)."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    try:
        cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
    except Exception:
        pass
    looks = []
    try:
        for k in range(n):
            if cancel and cancel():
                raise Cancelled()
            t = start + (end - start) * (k + 0.5) / n
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = cap.read()
            if not ok:
                continue
            look = framing.look(frame)
            look["t"] = t
            looks.append(look)
    finally:
        cap.release()
    return looks


def _out_track(fx, cut_start, pieces):
    """A follow-face crop with its times moved onto the finished clip's clock (after the start trim and any jump
    cuts). Points inside a removed pause are dropped."""
    if not isinstance(fx, dict):
        return fx
    pts = []
    for t, x in fx.get("track") or []:
        if pieces:
            acc = 0.0
            for a, b in pieces:
                if a <= t <= b:
                    pts.append((acc + t - a, x))
                    break
                acc += b - a
        else:
            pts.append((t - cut_start, x))
    return {"cx": fx.get("cx"), "track": pts}


def crop_x_expr(fx):
    """ffmpeg expression for the follow-face crop's centre (share of the width) over time t: glides from one face
    position to the next; small wobbles (under 3% of the width) are ignored so the picture doesn't twitch."""
    if fx is None:
        return "0.5"
    if not isinstance(fx, dict):
        return f"{min(max(float(fx), 0.0), 1.0):.4f}"
    pts = []
    for t, x in sorted(fx.get("track") or []):
        x = min(max(float(x), 0.0), 1.0)
        if pts and abs(x - pts[-1][1]) < 0.03:
            continue
        pts.append((max(0.0, float(t)), x))
    if len(pts) < 2:
        x = pts[0][1] if pts else fx.get("cx", 0.5)
        return f"{min(max(float(x if x is not None else 0.5), 0.0), 1.0):.4f}"
    expr = f"{pts[-1][1]:.4f}"
    for (t0, x0), (t1, x1) in reversed(list(zip(pts, pts[1:]))):
        span = max(t1 - t0, 0.05)
        expr = f"if(lt(t,{t1:.3f}),{x0:.4f}+({x1 - x0:.4f})*(t-{t0:.3f})/{span:.3f},{expr})"
    return f"if(lt(t,{pts[0][0]:.3f}),{pts[0][1]:.4f},{expr})"


def choose_layout(faces):
    """Auto mode. A big face filling the picture (podcast, talking head, phone video) -> follow the face.
    A small face (a facecam overlay on a game or chart) -> split screen with the content on top, the face below.
    No face (a screen recording, a game, a sports clip) -> the whole frame, blurred behind."""
    if len(faces) < 2:
        return "blur", None
    cx = statistics.median(f[0] for f in faces)
    cy = statistics.median(f[1] for f in faces)
    fw = statistics.median(f[2] for f in faces)
    fh = statistics.median(f[3] for f in faces)
    if fw >= 0.2:
        return "crop", cx
    if fw >= 0.035:
        return "split", (cx, cy, fw, fh)
    return "blur", None


def _ass_time(t):
    t = max(t, 0.0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


_EMOJI = re.compile("[\U00010000-\U0010ffff☀-➿⌀-⏿⬀-⯿️‍]")


def card_text(s):
    """Text for a burned-in card: no emoji (the caption font cannot draw them), no ASS control characters."""
    s = _EMOJI.sub("", str(s))
    s = re.sub(r"[{}\\]", "", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- on-screen text cards with emoji
# The caption font (through ffmpeg's subtitle renderer) can't draw colour emoji, so text cards are drawn as pictures
# with Pillow, which can: the words in a bold font, each emoji from the system's colour emoji font.

_TEXT_FONTS = ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
               "/System/Library/Fonts/Helvetica.ttc", "C:/Windows/Fonts/arialbd.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"]
# (path, the pixel size its colour bitmaps come in)
_EMOJI_FONTS = [("/System/Library/Fonts/Apple Color Emoji.ttc", 160), ("C:/Windows/Fonts/seguiemj.ttf", 109),
                ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109),
                ("/usr/share/fonts/noto/NotoColorEmoji.ttf", 109)]
_font_cache = {}


def _card_fonts(size):
    from PIL import ImageFont
    key = ("t", size)
    if key not in _font_cache:
        f = None
        for path in _TEXT_FONTS:
            if Path(path).exists():
                try:
                    f = ImageFont.truetype(path, size)
                    break
                except OSError:
                    continue
        _font_cache[key] = f
    if "e" not in _font_cache:
        e = None
        for path, strike in _EMOJI_FONTS:
            if Path(path).exists():
                try:
                    e = (ImageFont.truetype(path, strike), strike)
                    break
                except OSError:
                    continue
        _font_cache["e"] = e
    return _font_cache[key], _font_cache["e"]


_EMOJI_RUN = re.compile("((?:[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF]"
                        "[\U0001F3FB-\U0001F3FF\uFE0F\u20E3]*(?:\u200D[\U0001F000-\U0001FAFF\u2600-\u27BF]"
                        "[\U0001F3FB-\U0001F3FF\uFE0F]*)*)+)")


def card_png_text(s):
    """Text for a card picture: emoji kept, ASS braces and stray control characters removed."""
    s = re.sub(r"[{}\\]", "", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def card_png(text, path, width=1080):
    """Draw one on-screen card (white box, dark bold words, colour emoji) to a transparent PNG. Returns its size,
    or None when Pillow or a font isn't there (the caller then falls back to the plain text card)."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    fs = int(width * 0.064)
    font, emo = _card_fonts(fs)
    if font is None:
        return None
    text = card_png_text(text)
    if not emo:
        text = _EMOJI.sub("", text).strip()
    if not text:
        return None
    esz = int(fs * 1.12)
    emoji_cache = {}

    def emoji_img(run):
        if run not in emoji_cache:
            ef, strike = emo
            im = Image.new("RGBA", (strike * (len(run) + 1) + 20, int(strike * 1.4)), (0, 0, 0, 0))
            ImageDraw.Draw(im).text((10, int(strike * 0.1)), run, font=ef, embedded_color=True)
            bb = im.getbbox()
            if not bb:
                emoji_cache[run] = None
            else:
                im = im.crop(bb)
                emoji_cache[run] = im.resize((max(1, int(im.width * esz / im.height)), esz), Image.LANCZOS)
        return emoji_cache[run]

    def pieces(word):
        out = []
        for i, part in enumerate(_EMOJI_RUN.split(word)):
            if not part:
                continue
            if i % 2 and emo:
                im = emoji_img(part)
                if im is not None:
                    out.append(("e", im))
            elif not (i % 2):
                out.append(("t", part))
        return out

    def width_of(ps):
        return sum(int(font.getlength(v)) if k == "t" else v.width + 4 for k, v in ps)

    space = int(font.getlength(" "))
    maxw = width - 2 * int(width * 0.11)
    lines, cur, curw = [], [], 0
    words_in = []
    for word in text.split(" "):          # an emoji on its own stays on the line of the word before it
        if words_in and not _EMOJI_RUN.sub("", word).strip():
            words_in[-1] += "\u00a0" + word
        else:
            words_in.append(word)
    for word in words_in:
        ps = pieces(word)
        if not ps:
            continue
        w = width_of(ps)
        if cur and curw + space + w > maxw:
            lines.append((cur, curw))
            cur, curw = [], 0
        cur.append(ps)
        curw += (space if len(cur) > 1 else 0) + w
    if cur:
        lines.append((cur, curw))
    if not lines:
        return None
    asc, desc = font.getmetrics()
    lh = max(asc + desc, esz) + int(fs * 0.12)
    pad_x, pad_y = int(fs * 0.5), int(fs * 0.38)
    bw = max(w for _, w in lines) + 2 * pad_x
    bh = lh * len(lines) + 2 * pad_y
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=int(fs * 0.3), fill=(255, 255, 255, 255))
    for li, (words, lw) in enumerate(lines):
        x = (bw - lw) // 2
        top = pad_y + li * lh
        base = top + (lh - (asc + desc)) // 2
        for wi, ps in enumerate(words):
            if wi:
                x += space
            for k, v in ps:
                if k == "t":
                    d.text((x, base), v, font=font, fill=(17, 17, 17, 255))
                    x += int(font.getlength(v))
                else:
                    img.alpha_composite(v, (x + 2, top + (lh - v.height) // 2))
                    x += v.width + 4
    img.save(path)
    return img.size


# Caption looks. Colours are ASS &HBBGGRR. "hi" is the colour of the word being spoken (None = no karaoke highlight).
# font: a font file shipped in fonts/ (None = the font passed in, Arial). low: default height of the captions above the
# bottom, as a share of the frame. emph: the colour of highlighted words (the line that lands, names, money, shouted
# words) and how much bigger they are. "punch" is the streamer look of the best clipping channels: one or two big
# condensed words at a time, a little below the middle. "clean" is the calmer podcast look.
CAPTION_STYLES = {
    "bold":     {"scale": 1.00, "upper": True,  "hi": "&H7B4FFF&", "outline": 14, "shadow": 2, "chunk": 3, "pop": False},
    "gaming":   {"scale": 1.12, "upper": True,  "hi": "&H00E5FF&", "outline": 9,  "shadow": 3, "chunk": 2, "pop": False},
    "minimal":  {"scale": 0.78, "upper": False, "hi": None,        "outline": 22, "shadow": 1, "chunk": 5, "pop": False,
                 "emph": None},
    "emphasis": {"scale": 1.25, "upper": True,  "hi": "&H66FF33&", "outline": 10, "shadow": 2, "chunk": 1, "pop": True},
    "punch":    {"scale": 1.85, "upper": True,  "hi": None,        "outline": 9,  "shadow": 3, "chunk": 2, "pop": True,
                 "font": "Anton", "low": 0.33, "emph": ("&H00E1FF&", 112), "spacing": 1},
    "clean":    {"scale": 1.08, "upper": False, "hi": None,        "outline": 9,  "shadow": 2, "chunk": 3, "pop": False,
                 "font": "Poppins ExtraBold", "low": 0.25, "emph": ("&H00E1FF&", 100)},
}
EMPH_DEFAULT = ("&H00E1FF&", 100)        # yellow, same size
SPEAKER_COLOURS = ["&HFFFFFF&", "&HFFD27A&"]   # white for whoever talks first, light blue for the other person
FONTS_DIR = Path(__file__).resolve().parent / "fonts"
FONT_FILES = {"Anton": "Anton-Regular.ttf", "Poppins ExtraBold": "Poppins-ExtraBold.ttf"}


def caption_font(style, fallback="Arial"):
    """The font a caption style uses, if its file is shipped with ClipForge; else the fallback."""
    f = (CAPTION_STYLES.get(style) or {}).get("font")
    return f if f and (FONTS_DIR / FONT_FILES.get(f, "")).exists() else fallback


def caption_size(sty, W, H, size_pct=None):
    scale = sty["scale"] * (min(max(float(size_pct), 50), 160) / 100 if size_pct else 1.0)
    return int((W * 0.075 if H > W else H * 0.06) * scale)


def build_ass(words, cut_start, W, H, path, font="Arial", per_chunk=None, margin_v=None, cards=None, card_y=None,
              style="bold", size_pct=None, emph=None, speakers=None, tags=False):
    """Burned-in captions. style: one of CAPTION_STYLES. size_pct scales the font (100 = normal).
    emph: indexes of words to highlight. speakers: a speaker number per word (two colours), or None.
    tags: transcript annotations like "[laughs]" show as *LAUGHS* instead of being dropped."""
    import editstyle
    sty = CAPTION_STYLES.get(style) or CAPTION_STYLES["bold"]
    font = caption_font(style, font)
    per_chunk = per_chunk or sty["chunk"]
    vertical = H > W
    fs = caption_size(sty, W, H, size_pct)
    if margin_v is None:
        margin_v = int(H * sty.get("low", 0.22)) if vertical else int(H * 0.08)
    outline = max(2, fs // sty["outline"])
    cfs = int(W * 0.064)
    emph_col, emph_size = (sty["emph"] if "emph" in sty else EMPH_DEFAULT) or (None, 100)
    if emph is None:                       # marks carried on the words themselves (they survive jump cuts)
        emph = {k for k, w in enumerate(words) if w.get("em")}
    emph = set(emph or ()) if emph_col else set()
    if speakers is None and any("sp" in w for w in words):
        speakers = [int(w.get("sp") or 0) for w in words]
    if speakers is not None and len(speakers) != len(words):
        speakers = None
    out = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,{0 if sty.get('font') else -1},0,0,0,100,100,"
        f"{sty.get('spacing', 0)},0,1,{outline},{sty['shadow']},2,60,60,{margin_v},1",
        # a white label with dark text (BorderStyle 3 = opaque box; the box colour is the outline colour)
        f"Style: Card,Arial,{cfs},&H00111111,&H000000FF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,"
        f"{int(cfs * 0.42)},0,5,120,120,0,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cd in cards or []:
        txt = card_text(cd.get("text", ""))
        s0, s1 = float(cd.get("start", 0)), float(cd.get("end", 0))
        if txt and s1 > s0:
            y = int(card_y if card_y else H // 2)
            out.append(f"Dialogue: 1,{_ass_time(s0)},{_ass_time(s1)},Card,,0,0,0,,"
                       f"{{\\an5\\pos({W // 2},{y})\\fad({120 if s0 > 0 else 0},120)}}{txt}")
    # what each word shows as: annotations become tags (or are dropped), the rest as said
    items = []
    for k, w in enumerate(words):
        tag = editstyle.tag_for(w.get("w", ""))
        if tag is None and re.match(r"^\s*[\[(].*[\])]\s*$", str(w.get("w", ""))):
            continue                       # some other annotation ("[music]"): not a caption
        if tag is not None and not tags:
            continue
        items.append((k, w, tag))
    chunks, cur = [], []
    for k, w, tag in items:
        spk = speakers[k] if speakers else 0
        if cur and (tag or cur[-1][2] or (speakers and speakers[cur[-1][0]] != spk)):
            chunks.append(cur)             # a tag stands alone, and a new speaker starts a new line
            cur = []
        cur.append((k, w, tag))
        if len(cur) >= per_chunk or re.search(r"[.?!,;:]$", w["w"]) or tag:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    for ci, chunk in enumerate(chunks):
        next_start = chunks[ci + 1][0][1]["s"] if ci + 1 < len(chunks) else None
        for i, (k, w, tag) in enumerate(chunk):
            start = w["s"] - cut_start
            if i + 1 < len(chunk):
                end = chunk[i + 1][1]["s"] - cut_start
            else:
                end = w["e"] + 0.15
                if next_start is not None:
                    end = min(end, next_start)
                end -= cut_start
            if end <= start:
                end = start + 0.1
            parts = []
            for j, (kk, cw, ctag) in enumerate(chunk):
                base = SPEAKER_COLOURS[min(speakers[kk], 1)] if speakers else "&HFFFFFF&"
                if ctag:
                    parts.append("{\\c" + (emph_col or "&H00E1FF&") + "}" + ctag + "{\\c" + base + "}")
                    continue
                txt = re.sub(r"[{}\\]", "", cw["w"])
                txt = txt.upper() if sty["upper"] else txt
                if j == i and sty["hi"]:
                    col, size = sty["hi"], 100
                elif kk in emph:
                    col, size = emph_col, emph_size
                else:
                    col, size = (base if base != "&HFFFFFF&" else None), 100
                if col or size != 100:
                    on = ("\\c" + col if col else "") + (f"\\fscx{size}\\fscy{size}" if size != 100 else "")
                    off = ("\\c" + base if col else "") + ("\\fscx100\\fscy100" if size != 100 else "")
                    parts.append("{" + on + "}" + txt + "{" + off + "}")
                else:
                    parts.append(txt)
            pop = "{\\fscx85\\fscy85\\t(0,80,\\fscx100\\fscy100)}" if sty["pop"] and i == 0 else ""
            out.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{pop}{' '.join(parts)}")
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


def copy_fonts(dest):
    """Put the shipped caption fonts next to the subtitle file, so the subtitle renderer finds them (fontsdir=.)."""
    import shutil
    n = 0
    for f in FONT_FILES.values():
        src = FONTS_DIR / f
        if src.exists():
            try:
                shutil.copy(src, Path(dest) / f)
                n += 1
            except OSError:
                pass
    return n


OUT_W, OUT_H = 1080, 1920          # 9:16: what TikTok, Reels and YouTube Shorts want
_hw = {"args": None, "checked": False}


def _software_args():
    return ["-c:v", "libx264", "-preset", "superfast", "-crf", "23", "-pix_fmt", "yuv420p"]


def hardware_args():
    """Use the computer's video-encoding chip when it has one (Apple VideoToolbox / NVIDIA), else None.
    We test-encode a half second first, so a build or machine without it just uses the software encoder."""
    if _hw["checked"]:
        return _hw["args"]
    _hw["checked"] = True
    if os.environ.get("CLIPFORGE_SOFTWARE_ENCODE") == "1":
        return None
    try:
        names = subprocess.run([ffmpeg(), "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    except Exception:
        return None
    options = []
    if "h264_videotoolbox" in names:
        options.append(["-c:v", "h264_videotoolbox", "-b:v", "9M", "-profile:v", "high", "-pix_fmt", "yuv420p"])
    if "h264_nvenc" in names:
        options.append(["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p"])
    for args in options:
        try:
            run([ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=black:s={OUT_W}x{OUT_H}:d=0.5:r=30",
                 *args, "-f", "null", "-"])
            _hw["args"] = args
            print(f"[clipforge] Using hardware video encoding ({args[1]}).")
            return args
        except Exception:
            continue
    return None


SPLIT_TOP = 960       # half of 1920: the game, chart or screen
SPLIT_BOT = OUT_H - SPLIT_TOP   # the other half: the face camera
ASIDE = 0.1           # how far the game may move away from its middle to leave the face camera out
DUO_TOP = OUT_H // 2  # two people: one in each half


def _around_face(face, zoom, src_wh, out_wh):
    """A crop (x, y, w, h as fractions) shaped like out_wh with the face in it at about 1/zoom of the height."""
    sw, sh = src_wh
    ow, oh = out_wh
    cx, cy, fw, fh = face
    h = min(max(fh * zoom, 0.2), 1.0)
    w = h * sh * ow / oh / sw
    if w > 1.0:
        w, h = 1.0, sw * oh / ow / sh
    x = min(max(cx - w / 2, 0.0), 1.0 - w)
    y = min(max(cy + fh * 0.3 - h / 2, 0.0), 1.0 - h)
    return x, y, w, h


def _crop_frac(label_in, rect, ow, oh, label_out):
    x, y, w, h = rect
    return (f"{label_in}crop=w='trunc({w:.4f}*iw/2)*2':h='trunc({h:.4f}*ih/2)*2':x='{x:.4f}*iw':y='{y:.4f}*ih',"
            f"scale={ow}:{oh}:force_original_aspect_ratio=increase,crop={ow}:{oh}{label_out}")


def _face_half(face, box, src_wh, out_wh):
    """The part of the picture (x, y, w, h as fractions) for the face half of a split screen. The camera box found in the
    picture is often too big (its lower edge is hard to see over a game), and then a strip of the game showed next to
    the face. So the crop stays even around the face and close to it, and only as big as the box where there is one."""
    sw, sh = src_wh
    ow, oh = out_wh
    cx, cy, fw, fh = face
    x0, y0, x1, y1 = box or (0.0, 0.0, 1.0, 1.0)
    shape = sh * ow / oh / sw                                   # width for a height of 1, both as fractions
    w = min(x1 - x0, (y1 - y0) * shape, 2 * min(cx - x0, x1 - cx), 3.0 * fh * shape)
    if not box:
        w = min(w, max(fw * 3.4, 0.14))
    # never so close that the head is cut off, but never past the sides of a box that was found
    w = min(max(w, min(max(1.6 * fh * shape, 1.6 * fw), x1 - x0)), 1.0, shape)
    h = w / shape
    # inside the box where it fits there, and always inside the picture
    x = min(max(cx - w / 2, x0), max(x1 - w, x0))
    y = min(max(cy - h / 2, y0), max(y1 - h, y0))
    return min(max(x, 0.0), 1.0 - w), min(max(y, 0.0), 1.0 - h), w, h


def _split_content(cam, src_wh, face_half=None):
    """The part of the picture (x, y, w, h as fractions) shown above the face camera, zoomed in until it fills its half.
    It moves aside a little so the camera doesn't show a second time. A trading chart, desktop or chess board
    keeps more of its width (cam["keep"]: how much), with thin blurred bands."""
    sw, sh = src_wh
    w = min(1.0, sh * OUT_W / SPLIT_TOP / sw)
    w = max(w, cam.get("keep") or 0)
    x = (1 - w) / 2
    if face_half:
        fx, _, fw, _ = face_half
        aside = 0.07 if cam.get("keep") else ASIDE       # a board reaches closer to the edge than a game's action
        if fx + fw / 2 > 0.6:
            x = max(min(x, fx - w), x - aside, 0.0)
        elif fx + fw / 2 < 0.4:
            x = min(max(x, fx + fw), x + aside, 1 - w)
    return x, 0.0, w, 1.0


def vertical_graph(layout, fx, fps_cap, cam=None, src_wh=(1920, 1080), src="[0:v]", zoom=None):
    """The 9:16 picture, with the editing style's zooms (zoom: a filter chain for the whole picture, or ("bot", chain)
    for the face camera half of a split screen)."""
    g = _vertical_graph(layout, fx, fps_cap, cam, src_wh, src, zoom[1] if isinstance(zoom, tuple) else None)
    if zoom and isinstance(zoom, str) and g.endswith("[base]"):
        g = g[:-len("[base]")] + "," + zoom + ",setsar=1,setdar=9/16[base]"
    return g


def _vertical_graph(layout, fx, fps_cap, cam=None, src_wh=(1920, 1080), src="[0:v]", bot_zoom=None):
    """The 9:16 picture. Expressions use the frame's own size (iw/ih), so any resolution, shape or rotation works.
    layout: crop (follow the face) | blur (whole frame over a blurred copy) | split.
    split with cam {"kind": "cam", "face", "box"}: the content on top, the face camera box below (box None: a box is
    guessed around the face). split with cam {"kind": "duo", "a", "b"}: one person in each half.
    fx (crop): the face's centre as a share of the width, or {"cx", "track": [(t, cx)]} to follow it over time.
    src: the label of the picture to frame (the source video, or the jump-cut version of it)."""
    fps = "fps=30," if fps_cap else ""
    if layout == "split" and isinstance(cam, tuple):         # older callers: (cx, cy, fw, fh)
        cam = {"kind": "cam", "face": cam, "box": None}
    if layout == "split" and cam and cam.get("kind") == "duo":
        a = _around_face(cam["a"], 3.2, src_wh, (OUT_W, DUO_TOP))
        b = _around_face(cam["b"], 3.2, src_wh, (OUT_W, OUT_H - DUO_TOP))
        return (f"{src}{fps}split[da][db];"
                + _crop_frac("[da]", a, OUT_W, DUO_TOP, "[dtop]") + ";"
                + _crop_frac("[db]", b, OUT_W, OUT_H - DUO_TOP, "[dbot]") + ";"
                f"[dtop][dbot]vstack,setsar=1,setdar=9/16[base]")
    if layout == "split" and cam:
        face = cam["face"]
        rect = _face_half(face, cam.get("box"), src_wh, (OUT_W, SPLIT_BOT))
        kx, ky, kw, kh = _split_content(cam, src_wh, rect)
        return (f"{src}{fps}split[a][b];[b]split[b1][c];"
                f"[a]scale=216:192:force_original_aspect_ratio=increase,crop=216:192,boxblur=6:2,scale={OUT_W}:{SPLIT_TOP}:flags=bilinear[tbg];"
                f"[b1]crop=w='trunc({kw:.4f}*iw/2)*2':h='trunc({kh:.4f}*ih/2)*2':x='{kx:.4f}*iw':y='{ky:.4f}*ih',scale={OUT_W}:{SPLIT_TOP}:force_original_aspect_ratio=decrease:force_divisible_by=2[tfg];"
                f"[tbg][tfg]overlay=(W-w)/2:(H-h)/2[top];"
                + _crop_frac("[c]", rect, OUT_W, SPLIT_BOT, "[botz]" if bot_zoom else "[bot]") + ";"
                + (f"[botz]{bot_zoom}[bot];" if bot_zoom else "") +
                f"[top][bot]vstack,setsar=1,setdar=9/16[base]")
    if layout == "blur" or layout == "split":
        # whole frame fitted in the middle over a blurred copy of itself; the blur is done small, then enlarged (3x faster)
        return (f"{src}{fps}split[a][b];"
                f"[a]scale=216:384:force_original_aspect_ratio=increase,crop=216:384,boxblur=6:2,scale={OUT_W}:{OUT_H}:flags=bilinear[bg];"
                f"[b]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,setdar=9/16[base]")
    cx = crop_x_expr(fx)
    return (f"{src}{fps}crop=w='trunc(min(iw,ih*9/16)/2)*2':h='trunc(min(ih,iw*16/9)/2)*2':"
            f"x='max(0,min(iw-ow,({cx})*iw-ow/2))':y='(ih-oh)/2',"
            f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},setsar=1,setdar=9/16[base]")


# ---------------------------------------------------------------- dead air and jump cuts

# A pause longer than MIN_GAP with nobody talking and nothing loud happening is cut out, leaving PAD of quiet on each
# side so the cut lands between words instead of on them. "Loud" means within LOUD_DB of how loud the speaking is, so
# screams, laughs and big reactions with no words are kept, while silence and quiet background music are removed.
DEAD_AIR = {"min_gap": 0.5, "pad": 0.12, "tail": 0.3, "loud_db": 14.0, "floor_db": -50.0, "frame": 0.02, "min_saved": 0.3}


def loudness(video, start, dur, cancel=None, frame=DEAD_AIR["frame"]):
    """Loudness (dB) of the video's sound every 20 ms over [start, start + dur]. None if there is no sound."""
    import numpy as np
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"
        try:
            extract_audio(video, wav, start, start + dur, cancel)
        except RuntimeError:
            return None
        x = _read_wav(wav, 0.0, dur + 1.0)
    n = int(16000 * frame)
    m = len(x) // n
    if m < 10:
        return None
    rms = np.sqrt((x[:m * n].reshape(m, n) ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-6)


def dead_air_plan(db, words, t0, cfg=None, min_keep=0.0, protect=()):
    """Which parts of a clip to keep once the dead air is taken out.
    db: loudness per frame, starting at t0 (seconds in the source). words: [{"s","e"}] in source seconds.
    min_keep: the finished clip may not be shorter than this (the minimum clip length): when cutting every pause would
    go under it, the shortest pauses are left in until it is long enough.
    protect: [(a, b)] stretches (source seconds) that are never cut: the payoff, the beat before it and the reaction
    after it, where a pause is part of the joke.
    Returns [(a, b), ...] in source seconds, in order, or None when there is nothing worth cutting."""
    import numpy as np
    c = {**DEAD_AIR, **(cfg or {})}
    fr = c["frame"]
    n = len(db)
    if n < 10:
        return None
    db = np.asarray(db, dtype=np.float32)
    idx = lambda t: int(round((t - t0) / fr))       # noqa: E731
    talk = np.zeros(n, dtype=bool)
    for w in words or []:
        a, b = max(0, idx(w["s"])), min(n, idx(w["e"]) + 1)
        if b > a:
            talk[a:b] = True
    ref = db[talk] if talk.sum() >= 25 else db      # how loud the speaking is (or the whole clip, with no transcript)
    speech = float(np.percentile(ref, 90))
    busy = talk | (db > max(speech - c["loud_db"], c["floor_db"]))
    if not busy.any():
        return None
    pad = max(1, int(round(c["pad"] / fr)))
    # grow every busy stretch by PAD on both sides (a running max over a window)
    grown = busy.copy()
    for k in range(1, pad + 1):
        grown[k:] |= busy[:-k]
        grown[:-k] |= busy[k:]
    tail = int(round(c["tail"] / fr))
    last = int(np.nonzero(busy)[0][-1])
    grown[last:min(n, last + tail + 1)] = True        # let the last word ring out a little
    for a, b in protect or ():                       # the payoff and its timing stay exactly as they were
        a, b = max(0, idx(a)), min(n, idx(b) + 1)
        if b > a:
            grown[a:b] = True
    # quiet stretches long enough to be dead air
    min_run = max(1, int(round((c["min_gap"] - 2 * c["pad"]) / fr)))
    keep, gaps, cut, i = [], [], 0, 0
    while i < n:
        j = i
        while j < n and grown[j] == grown[i]:
            j += 1
        edge = i == 0 or j == n                     # quiet at the very start or end: no word on the other side
        if grown[i] or (j - i < min_run and not (edge and j - i >= pad)):
            keep.append([i, j])
        else:
            gaps.append([i, j])
            cut += j - i
        i = j
    if min_keep and (n - cut) * fr < min_keep:      # too short with every pause out: put the shortest ones back
        for g in sorted(gaps, key=lambda g: g[1] - g[0]):
            if (n - cut) * fr >= min_keep:
                break
            keep.append(g)
            cut -= g[1] - g[0]
        keep.sort()
    if cut * fr < c["min_saved"]:
        return None
    merged = []
    for a, b in keep:                               # neighbours that touch become one piece
        if merged and merged[-1][1] == a:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(round(t0 + a * fr, 3), round(t0 + b * fr, 3)) for a, b in merged]


def remap_time(t, pieces):
    """A time in the source -> the same moment in the jump-cut clip (seconds from its start).
    A time inside a removed pause moves to the next cut point."""
    out = 0.0
    for a, b in pieces:
        if t < a:
            return out
        if t <= b:
            return out + (t - a)
        out += b - a
    return out


def remap_words(words, pieces):
    out = []
    for w in words:
        s, e = remap_time(w["s"], pieces), remap_time(w["e"], pieces)
        if e > s:
            out.append({**w, "s": round(s, 3), "e": round(e, 3)})
    return out


LOUD = "I=-14:TP=-1.5:LRA=11"


def loudness_plan(video, cut_start, dur, cancel=None):
    """Measure the clip's sound first, so the loudness fix is one steady gain for the whole clip (two-pass loudnorm).
    One-pass loudnorm only knows the first few seconds when it starts, so the opening of a clip could dip, pump or
    jump in volume. -> the loudnorm filter text, or None (no loudnorm in this ffmpeg, or silence)."""
    if not has_filter("loudnorm"):
        return None
    cmd = [ffmpeg(), "-hide_banner", "-nostats", "-ss", f"{cut_start:.2f}", "-t", f"{dur:.2f}", "-i", str(video), "-vn",
           "-af", f"aresample=async=1:first_pts=0,loudnorm={LOUD}:print_format=json", "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        m = json.loads(r.stderr[r.stderr.rindex("{"):r.stderr.rindex("}") + 1])
        vals = {k: float(m[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except Exception:
        return f"loudnorm={LOUD}"            # couldn't measure: the old one-pass way
    if not all(math.isfinite(v) for v in vals.values()) or vals["input_i"] < -70:
        return None                          # silence: nothing to even out
    return (f"loudnorm={LOUD}:measured_I={vals['input_i']}:measured_TP={vals['input_tp']}:measured_LRA={vals['input_lra']}"
            f":measured_thresh={vals['input_thresh']}:offset={vals['target_offset']}:linear=true")


def sound_tail(ln_filter, length):
    """After the loudness fix: back to 48 kHz (loudnorm works at 192 kHz), and a 30 ms fade in and 60 ms fade out so
    the first and last sample never click or pop."""
    # asetpts: loudnorm after the jump-cut join hands out ~2.5 s of badly timed audio frames near the start (the
    # glitch heard on 18 Dec); numbering the samples afresh after it makes the timing continuous again
    parts = ([ln_filter] if ln_filter else []) + ["aresample=48000", "asetpts=N/SR/TB", "afade=t=in:d=0.03"]
    if length > 0.5:
        parts.append(f"afade=t=out:st={max(0.0, length - 0.06):.3f}:d=0.06")
    return ",".join(parts)


def jumpcut_graph(pieces, cut_start, fps, audio, loudnorm):
    """ffmpeg graph pieces that keep only `pieces` (source seconds) of the input, joined back to back.
    Picture -> [vin]; sound -> [aout] (with a 15 ms fade at every join so the cuts don't click)."""
    rel = [(max(0.0, a - cut_start), max(0.0, b - cut_start)) for a, b in pieces]
    k = len(rel)
    fr = [(int(round(a * fps)), int(round(b * fps))) for a, b in rel]    # pieces sit on the frame grid: count frames
    if k == 1:
        v = f"[0:v]fps={fps:g},trim=start_frame={fr[0][0]}:end_frame={fr[0][1]},setpts=PTS-STARTPTS[vin]"
    else:
        v = (f"[0:v]fps={fps:g},split={k}" + "".join(f"[s{i}]" for i in range(k)) + ";"
             + ";".join(f"[s{i}]trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS[p{i}]" for i, (a, b) in enumerate(fr))
             + ";" + "".join(f"[p{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0[vin]")
    if not audio:
        return v, None
    fade = 0.015
    # sound that starts a moment after the picture (common in stream recordings) is padded with silence, not pulled
    # forward, so it stays in step with the picture from the very first frame
    a_parts = [f"[0:a]aresample=async=1:first_pts=0,asplit={k}" + "".join(f"[r{i}]" for i in range(k))] if k > 1 else \
        ["[0:a]aresample=async=1:first_pts=0[r0]"]
    for i, (a, b) in enumerate(rel):
        src = f"[r{i}]"
        ln = b - a
        f = (f",afade=t=in:d={fade}:curve=tri,afade=t=out:st={max(0.0, ln - fade):.3f}:d={fade}:curve=tri"
             if ln > 4 * fade else "")
        a_parts.append(f"{src}atrim=start={a:.4f}:end={b:.4f},asetpts=PTS-STARTPTS{f}[q{i}]")
    # loudnorm: True (one-pass, old callers), a measured filter text from loudness_plan(), or None/False
    ln = f"loudnorm={LOUD}" if loudnorm is True else (loudnorm or None)
    tail = "," + sound_tail(ln, sum(b - a for a, b in rel))
    a_parts.append("".join(f"[q{i}]" for i in range(k)) + f"concat=n={k}:v=0:a=1{tail}[aout]")
    return v, ";".join(a_parts)


FIRST_CARD = 0.5      # seconds: a card that starts this early is on screen from the first frame
LAYOUTS = ("auto", "crop", "blur", "split")


def snap_pieces(pieces, cut_start, fps):
    """Move every cut onto a frame boundary so picture and sound stay in step however many cuts there are."""
    out = []
    for a, b in pieces:
        a = cut_start + round((a - cut_start) * fps) / fps
        b = cut_start + round((b - cut_start) * fps) / fps
        if b - a >= 1.5 / fps:
            out.append((round(a, 4), round(b, 4)))
    return out


def render_clip(video, start, end, words, out_path, layout="auto", captions=True, font="Arial", cancel=None, cards=None,
                watermark=None, cap_pct=None, cap_style="bold", cap_size=None, dead_air=False, report=None, min_len=0.0,
                hint=None, protect=None, edit=None):
    """See _render_clip. A render with an editing style that fails (an older ffmpeg without a filter it needs) is done
    again without the style, so a clip is never lost to a zoom or a sound effect."""
    mute = censor.mute(words)            # slurs are cut from the sound
    words, cards = censor.words(words), censor.cards(cards)          # curse words are starred out on the video
    kw = dict(layout=layout, captions=captions, font=font, cancel=cancel, cards=cards, watermark=watermark, cap_pct=cap_pct,
              cap_style=cap_style, cap_size=cap_size, dead_air=dead_air, report=report, min_len=min_len, hint=hint,
              protect=protect, mute=mute)
    if not edit:
        return _render_clip(video, start, end, words, out_path, **kw)
    try:
        return _render_clip(video, start, end, words, out_path, edit=edit, **kw)
    except Cancelled:
        raise
    except RuntimeError as e:
        print(f"[clipforge] Styled render failed ({str(e)[:200]}); rendering without zooms and sound effects.")
        if report is not None:
            report.pop("edit", None)
        return _render_clip(video, start, end, words, out_path, **kw)


def _edit_plan(edit, video, words, start, end, cut_start, dur, pieces, db, info, cancel=None):
    """The editing style turned into this clip's details: words marked to highlight ("em") and with who says them
    ("sp", only when two voices are clearly told apart), and where the zooms and sound effects go (seconds in the
    finished clip). -> (words, {"zooms", "sfx"})"""
    import speakers
    r = edit["recipe"]
    words = [dict(w) for w in words]
    pay = edit.get("payoff_t")
    for k in editstyle.emphasis(words, pay if pay is not None else edit.get("peak_t"), edit.get("names") or ()):
        words[k]["em"] = True
    if r.get("speakers") and info["audio"]:
        labs = speakers.label(video, cut_start, dur, words)
        if labs:
            for w, l in zip(words, labs):
                w["sp"] = l
    loud = None
    if int(r.get("zoom_max") or 0) > 0 and info["audio"]:
        if db is None:
            db = loudness(video, cut_start, dur, cancel)
        if db is not None:
            loud = (db, cut_start, DEAD_AIR["frame"])
    remap = (lambda t: remap_time(t, pieces)) if pieces else (lambda t: t - cut_start)
    fxp = editstyle.plan(r, words, start, end, pay, edit.get("peak_t"), loud, remap)
    return words, fxp


def _render_clip(video, start, end, words, out_path, layout="auto", captions=True, font="Arial", cancel=None, cards=None,
                watermark=None, cap_pct=None, cap_style="bold", cap_size=None, dead_air=False, report=None, min_len=0.0,
                hint=None, protect=None, edit=None, mute=None):
    """Cut [start, end] from video into out_path as a 1080x1920 (9:16) clip.
    layout: auto | crop (follow face) | blur (blur fill) | split (content on top, face camera below; or two people
    far apart, one in each half). Auto looks at the frames (framing.py); hint ("screen" / "camera") nudges it.
    watermark: {path,size,pos,opacity,start,duration} burned in last, so it can be changed later by re-rendering.
    cap_pct: caption height as a percent of the frame measured from the bottom (None = automatic).
    dead_air: take out pauses where nobody is talking (jump cuts), never taking the clip under min_len seconds, and never
    inside `protect` ([(a, b)] in the video's seconds: the payoff and the reaction) or the clip's last second.
    report, a dict, is filled with what was taken out:
    {"pieces", "cuts", "removed", "length"} (cuts = 0 when nothing was cut), and "edit": the zooms, sound effects,
    highlighted words and speakers the editing style put in.
    edit: the editing style (see editstyle.py): {"recipe", "payoff_t", "peak_t", "names"}, times in the video's seconds.
    None = captions, framing and sound only, as before. If the styled render fails, the clip is rendered plain.
    mute: [(a, b)] in the video's seconds where the sound is cut (censor.mute).
    Returns the layout actually used. The finished file is checked; anything not exactly 1080x1920 is rejected."""
    layout = layout if layout in LAYOUTS else "auto"
    if layout == "original":
        layout = "crop"
    info = probe_info(video)
    cut_start = max(0.0, start - 0.2)
    dur = (end + 0.5) - cut_start
    wide = info["w"] / max(info["h"], 1) > 9 / 16 + 0.02
    fx, cam, why = None, None, ""
    if layout == "auto" and not wide:
        layout = "crop"          # already tall: nothing to choose
    elif layout in ("auto", "crop", "split"):
        looks = scene_looks(video, start, end, cancel)
        choice, detail, why = framing.decide(looks, hint)
        if layout == "auto":
            layout = choice
            if choice == "crop":
                fx = detail
            elif choice == "split":
                cam = detail
        elif layout == "crop":
            if choice == "crop":
                fx = detail
            else:            # asked for follow face: follow whoever is biggest, or keep the middle
                track = framing._follow(looks)
                fx = {"cx": statistics.median(x for _, x in track), "track": track} if track else None
        else:                # asked for split screen
            if choice == "split":
                cam = detail
            else:
                spot = framing._steady_small_face(looks) or framing._steady_any_face(looks)
                cam = {"kind": "cam", "face": spot[0], "box": None, "keep": framing.keep_width(looks, hint)} if spot else None
        print(f"[clipforge] Framing: {layout} ({why or 'picked by hand'})")
    if layout == "split" and not cam:
        layout = "blur"
    pieces = None
    db = None
    if dead_air and info["audio"]:
        db = loudness(video, cut_start, dur, cancel)
        if db is not None:
            fps = min(info["fps"], 30.0) if info["fps"] >= 10 else 30.0
            keep = [(a, b) for a, b in (protect or ()) if b > a] + [(end - 1.0, end + 0.5)]
            pieces = dead_air_plan(db, words, cut_start, min_keep=min(float(min_len or 0), dur), protect=keep)
            pieces = snap_pieces(pieces, cut_start, fps) if pieces else None
    out_len = sum(b - a for a, b in pieces) if pieces else dur
    if report is not None:
        report.update(pieces=pieces or [], cuts=max(0, len(pieces) - 1) if pieces else 0,
                      removed=round(dur - out_len, 2), length=round(out_len, 2))
    fxp = {"zooms": [], "sfx": []}
    if edit and edit.get("recipe"):
        try:
            words, fxp = _edit_plan(edit, video, words, start, end, cut_start, dur, pieces, db, info, cancel)
        except Cancelled:
            raise
        except Exception as e:
            print(f"[clipforge] Editing style skipped: {e}")
            fxp = {"zooms": [], "sfx": []}
    if report is not None and edit:
        report["edit"] = {"category": (edit.get("recipe") or {}).get("category"), "zooms": len(fxp["zooms"]),
                          "sfx": [x["name"] for x in fxp["sfx"]], "emph": sum(1 for w in words if w.get("em")),
                          "speakers": 2 if any(w.get("sp") for w in words) else 1}
    zoom = editstyle.zoom_filter(fxp["zooms"], OUT_W, OUT_H) if fxp["zooms"] and layout in ("crop", "blur") else None
    if fxp["zooms"] and layout == "split" and (cam or {}).get("kind") != "duo":
        zoom = ("bot", editstyle.zoom_filter(fxp["zooms"], OUT_W, SPLIT_BOT, 0.45))    # the face camera half
    if pieces:
        vcut, acut = jumpcut_graph(pieces, cut_start, fps, True, loudness_plan(video, cut_start, dur, cancel))
        base = vcut + ";" + vertical_graph(layout, _out_track(fx, cut_start, pieces), False, cam, (info["w"], info["h"]),
                                           src="[vin]", zoom=zoom) + ";" + acut
        words, cap_start = remap_words(words, pieces), 0.0
    else:
        base = vertical_graph(layout, _out_track(fx, cut_start, None), info["fps"] > 31, cam, (info["w"], info["h"]),
                              zoom=zoom)
        cap_start = cut_start

    cards = [c for c in (cards or []) if card_png_text(c.get("text", ""))]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # cards are drawn as pictures so emoji show; any that can't be drawn fall back to the subtitle renderer
        card_pics, ass_cards = [], []
        for k, cd in enumerate(cards):
            s0, s1 = float(cd.get("start", 0)), float(cd.get("end", 0))
            if s1 <= s0:
                continue
            if s0 <= FIRST_CARD:        # the hook is there from the very first frame, which is also the clip's cover
                s0 = 0.0
                cd = {**cd, "start": 0.0}
            size = None
            try:
                size = card_png(cd.get("text", ""), td / f"card{k}.png", OUT_W)
            except Exception:
                size = None
            if size:
                card_pics.append((td / f"card{k}.png", s0, s1))
            elif card_text(cd.get("text", "")):
                ass_cards.append(cd)
        # with a face camera below, the captions sit on the line between the game and the face
        split_y = DUO_TOP if (cam or {}).get("kind") == "duo" else SPLIT_TOP
        mv = int((OUT_H - split_y) * 0.4) if layout == "split" else None
        if cap_pct is not None:
            mv = int(OUT_H * min(max(float(cap_pct), 5), 70) / 100)
        moving = None
        if captions and words:
            moving = _moving_captions(words, cap_start, out_len, td / "fx", cap_style, cap_size, mv, edit, cancel)
        if report is not None:
            report["captions"] = {k: moving[k] for k in ("drawn", "frames", "seconds")} if moving else None
        use_caps = bool(has_filter("ass") and ((captions and words and not moving) or ass_cards))
        if use_caps:
            build_ass(words if captions and not moving else [], cap_start, OUT_W, OUT_H, td / "subs.ass", font,
                      margin_v=mv, cards=ass_cards, card_y=split_y if layout == "split" else None,
                      style=cap_style or "bold", size_pct=cap_size,
                      tags=bool(((edit or {}).get("recipe") or {}).get("tags")))
            fontsdir = ":fontsdir=." if copy_fonts(td) else ""
            graph = base + f";[base]ass=subs.ass{fontsdir}[vc0]"
        else:
            graph = base + ";[base]null[vc0]"
        wm_in, fx_in = [], []
        if watermark and Path(watermark["path"]).exists():
            wm_in = ["-loop", "1", "-i", str(Path(watermark["path"]).resolve())]
        if moving:        # under the hook card, like the plain captions. Its input comes after all the others
            idx = 1 + (1 if wm_in else 0) + len(card_pics) + (len(fxp["sfx"]) if info["audio"] else 0)
            graph = graph[:-len("[vc0]")] + (f"[vcp];[{idx}:v]format=rgba[cap];[vcp][cap]overlay=x=0:y={moving['y']}"
                                             ":eof_action=pass:format=auto[vc0]")
            fx_in = ["-framerate", str(moving["fps"]), "-i", moving["pattern"]]
        card_in = []
        cy = (DUO_TOP if (cam or {}).get("kind") == "duo" else SPLIT_TOP) if layout == "split" else OUT_H // 2
        for k, (png, s0, s1) in enumerate(card_pics):
            idx = 1 + (1 if wm_in else 0) + k
            card_in += ["-loop", "1", "-t", f"{dur + 1:.2f}", "-i", str(png)]
            fo = max(s0, s1 - 0.12)
            fade_in = f"fade=t=in:st={s0:.2f}:d=0.12:alpha=1," if s0 > 0 else ""
            graph += (f";[{idx}:v]format=rgba,{fade_in}"
                      f"fade=t=out:st={fo:.2f}:d=0.12:alpha=1[cp{k}];"
                      f"[vc{k}][cp{k}]overlay=x=(W-w)/2:y={cy}-h/2:enable='between(t,{s0:.2f},{s1:.2f})'"
                      f":eof_action=pass:format=auto[vc{k + 1}]")
        graph += f";[vc{len(card_pics)}]null[v0]"
        if wm_in:
            graph += ";" + watermark_filter(watermark, out_len)
        else:
            graph += ";[v0]null[v]"
        if pieces:          # the sound went through the jump cuts (and loudness) inside the graph
            amap, af = ["-map", "[aout]"], []
        else:
            amap = ["-map", "0:a?"]
            af = []
            if info["audio"]:
                af = ["-af", "aresample=async=1:first_pts=0," + sound_tail(loudness_plan(video, cut_start, dur, cancel), dur)]
        sfx_in = []
        if fxp["sfx"] and info["audio"]:          # the editing style's sound effects, quietly under the voices
            import sfx as sfxmod
            for k, ev in enumerate(fxp["sfx"]):
                sfx_in += ["-i", str(sfxmod.write(ev["name"], td / f"sfx{k}.wav"))]
            if not pieces:
                graph += ";" + af[1].replace("aresample=async=1:first_pts=0,", "[0:a]aresample=async=1:first_pts=0,", 1) + "[aout]"
                af = []
            g2, lab = sfxmod.mix_graph("aout", fxp["sfx"], 1 + (1 if wm_in else 0) + len(card_pics))
            graph += ";" + g2
            amap = ["-map", f"[{lab}]"]
        quiet = censor.mute_filter(mute or [], cut_start)
        if quiet:                                 # straight after the sound is read, so before any cut moves it
            first = "aresample=async=1:first_pts=0"
            graph = graph.replace("[0:a]" + first, f"[0:a]{first},{quiet}")
            af = [x.replace(first, f"{first},{quiet}", 1) for x in af]
        encoders = [e for e in (hardware_args(), _software_args()) if e]
        for i, enc in enumerate(encoders):
            cmd = [ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{cut_start:.2f}", "-i", str(Path(video).resolve()), *wm_in, *card_in,
                   *sfx_in, *fx_in, "-t", f"{dur:.2f}", "-filter_complex", graph, "-map", "[v]", *amap, *enc, *af,
                   "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(Path(out_path).resolve())]
            try:
                run(cmd, cwd=td, cancel=cancel)
                break
            except RuntimeError:
                if i == len(encoders) - 1:
                    raise
                _hw["args"] = None          # the chip encoder let us down: stop using it, retry in software
    w, h, _ = probe(out_path)
    if (w, h) != (OUT_W, OUT_H):
        raise RuntimeError(f"The clip came out {w}x{h}, not {OUT_W}x{OUT_H} (9:16). It was not saved.")
    return layout


def _moving_captions(words, start, length, dest, style, size_pct, margin_v, edit, cancel=None):
    """The animated captions for a clip (captionfx.py), or None: then the plain ones are burned in."""
    try:
        import captionfx
        import captionkit
        if not captionkit.ready("motion"):
            return None
        sty = CAPTION_STYLES.get(style) or CAPTION_STYLES["bold"]
        fs = caption_size(sty, OUT_W, OUT_H, size_pct)
        mv = margin_v if margin_v is not None else int(OUT_H * sty.get("low", 0.22))
        got = captionfx.render(words, start, length, dest, style, OUT_W, OUT_H, mv, fs,
                               tags=bool(((edit or {}).get("recipe") or {}).get("tags")), cancel=cancel)
        if got:
            print(f"[clipforge] Animated captions: {got['drawn']} pictures for {got['frames']} frames in {got['seconds']} s")
        return got
    except Cancelled:
        raise
    except Exception as e:
        print(f"[clipforge] Animated captions skipped, plain ones used: {type(e).__name__}: {str(e)[:300]}")
        return None


def watermark_filter(wm, dur):
    """ffmpeg graph piece: scale the watermark, set its opacity, overlay it at a grid position for a time window."""
    mx, my_t, my_b = int(OUT_W * 0.04), int(OUT_H * 0.06), int(OUT_H * 0.10)
    col = {"l": f"{mx}", "c": "(W-w)/2", "r": f"W-w-{mx}"}[wm["pos"][1]]
    row = {"t": f"{my_t}", "m": "(H-h)/2", "b": f"H-h-{my_b}"}[wm["pos"][0]]
    s0 = float(wm.get("start") or 0)
    s1 = s0 + float(wm["duration"]) if wm.get("duration") else dur + 1
    return (f"[1:v]format=rgba,scale=w={max(16, int(OUT_W * float(wm['size'])) // 2 * 2)}:h=-2,"
            f"colorchannelmixer=aa={float(wm['opacity']):.2f}[wmk];"
            f"[v0][wmk]overlay=x={col}:y={row}:enable='between(t,{s0:.2f},{s1:.2f})':shortest=1:format=auto[v]")


def thumbnail(video, at, out_path, width=360):
    run([ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{max(at, 0):.2f}", "-i", str(video),
         "-frames:v", "1", "-vf", f"scale={width}:-2", str(out_path)])
