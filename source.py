"""Where footage comes from, and how to fetch only the part that is needed.

A Source wraps one recording (a platform link, a direct stream address, or a local file) and can hand back:
  * a small audio-only copy of any time range           (Stage 1 scan and Stage 2 listening)
  * a few frames spread over a range                    (Stage 1 sparse look, HLS only)
  * a video segment for any time range                  (Stage 2 visual check at low quality, final clips at full quality)

without downloading the whole recording. It tries, in order, what the source really supports:
  1. hls_segments   read the HLS playlist once, download only the segments that overlap the range (exact byte counting)
  2. ffmpeg_range   let ffmpeg seek inside the remote file with HTTP range requests
  3. ytdlp_section  yt-dlp's own section downloader
  4. (the caller's) full download, which stays available as a configurable fallback

What it never does: touch DRM / encrypted streams, sign in for you, or guess. If a recording can only be reached
through its web page (no playable media address), that is reported as such and nothing is "analysed".
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import engine

METHOD_LABEL = {
    "hls_segments": "Remote analysis · HLS segments (only the pieces that are needed are downloaded)",
    "ffmpeg_range": "Remote analysis · HTTP range requests (ffmpeg reads just the part it needs)",
    "byte_index": "Remote analysis · byte ranges from the file's own index (only the part that is needed)",
    "ytdlp_section": "Remote analysis · section download (yt-dlp fetches only that time range)",
    "local": "Local file (nothing to download)",
    "full": "Full download (fallback)",
}


class SourceError(RuntimeError):
    """The recording can't be used this way. kind: drm | login | unavailable | live | geo | unsupported | network."""

    def __init__(self, msg, kind="unsupported", advice=""):
        super().__init__(msg)
        self.kind = kind
        self.advice = advice


class Expired(Exception):
    """The address stopped working (signed links expire); resolve the page again."""


class Meter:
    """Counts what was really retrieved, by purpose. exact=False means an estimate (ffmpeg gives no byte count)."""

    def __init__(self):
        self.d = {}
        self.lock = threading.Lock()

    def add(self, kind, nbytes, exact=True, requests=1):
        with self.lock:
            e = self.d.setdefault(kind, {"bytes": 0, "requests": 0, "exact": True})
            e["bytes"] += int(nbytes)
            e["requests"] += requests
            e["exact"] = e["exact"] and exact

    def snapshot(self):
        with self.lock:
            return {k: dict(v) for k, v in self.d.items()}

    def total(self):
        with self.lock:
            return sum(v["bytes"] for v in self.d.values())


# ---------------------------------------------------------------- HLS playlists

class HlsIndex:
    def __init__(self, url, segs, init, enc, vod, headers):
        self.url, self.segs, self.init, self.enc, self.vod, self.headers = url, segs, init, enc, vod, headers
        self.total = segs[-1]["t1"] if segs else 0.0

    def window(self, t0, t1):
        return [s for s in self.segs if s["t1"] > t0 and s["t0"] < t1]


def parse_media_playlist(text, base):
    """-> (segments, init, encryption, vod). Encryption: None | 'aes128' | 'drm' (anything else counts as DRM)."""
    segs, t, init, enc, vod, dur, rng = [], 0.0, None, None, False, None, None
    last_end = {}
    pending_br = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            dur = float(line[8:].split(",")[0])
        elif line.startswith("#EXT-X-ENDLIST"):
            vod = True
        elif line.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', line)
            br = re.search(r'BYTERANGE="(\d+)@?(\d+)?"', line)
            if m:
                init = {"u": urljoin(base, m[1]), "br": (int(br[1]), int(br[2] or 0)) if br else None}
        elif line.startswith("#EXT-X-KEY:"):
            meth = re.search(r"METHOD=([A-Z0-9\-]+)", line)
            fmt = re.search(r'KEYFORMAT="([^"]+)"', line)
            meth = meth[1] if meth else "NONE"
            if meth == "NONE":
                enc = None if enc != "drm" else enc
            elif meth == "AES-128" and (not fmt or fmt[1] == "identity"):
                enc = enc or "aes128"
            else:
                enc = "drm"          # SAMPLE-AES, Widevine, FairPlay, PlayReady …: a licence-protected stream
        elif line.startswith("#EXT-X-BYTERANGE:"):
            a = line.split(":", 1)[1].split("@")
            pending_br = (int(a[0]), int(a[1]) if len(a) > 1 else None)
        elif not line.startswith("#"):
            if dur is None:
                continue
            u = urljoin(base, line)
            br = None
            if pending_br:
                off = pending_br[1] if pending_br[1] is not None else last_end.get(u, 0)
                br = (pending_br[0], off)
                last_end[u] = off + pending_br[0]
                pending_br = None
            segs.append({"u": u, "d": dur, "t0": t, "t1": t + dur, "br": br})
            t += dur
            dur = None
    return segs, init, enc, vod


def parse_master(text, base):
    """-> (variants, audio_groups). variants: [{url, bandwidth, height, codecs, audio_group}]"""
    variants, groups = [], {}
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in line:
            g = re.search(r'GROUP-ID="([^"]+)"', line)
            u = re.search(r'URI="([^"]+)"', line)
            if g and u:
                groups.setdefault(g[1], urljoin(base, u[1]))
        elif line.startswith("#EXT-X-STREAM-INF:"):
            nxt = next((l for l in lines[i + 1:] if not l.startswith("#")), None)
            if not nxt:
                continue
            bw = re.search(r"(?<!AVERAGE-)BANDWIDTH=(\d+)", line)
            res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
            cod = re.search(r'CODECS="([^"]+)"', line)
            aud = re.search(r'AUDIO="([^"]+)"', line)
            name = re.search(r'VIDEO="([^"]+)"', line)
            variants.append({"url": urljoin(base, nxt), "bandwidth": int(bw[1]) if bw else 0,
                             "height": int(res[2]) if res else None, "codecs": cod[1] if cod else "",
                             "audio_group": aud[1] if aud else None, "name": name[1] if name else ""})
    return variants, groups


# ---------------------------------------------------------------- the Source

def _headers_for(fmt, info):
    h = dict(info.get("http_headers") or {})
    h.update(fmt.get("http_headers") or {})
    return h


def _norm_format(f, info):
    proto = (f.get("protocol") or "").lower()
    if proto.startswith("m3u8"):
        p = "hls"
    elif proto in ("https", "http"):
        p = "http"
    else:
        p = "dash"
    vc, ac = f.get("vcodec"), f.get("acodec")
    return {"id": str(f.get("format_id")), "url": f.get("url"), "protocol": p,
            "height": f.get("height"), "tbr": f.get("tbr") or f.get("abr") or f.get("vbr") or 0,
            "video": vc not in (None, "none"),
            "audio": ac != "none" and (ac is not None or vc not in (None, "none")),
            "ext": f.get("ext"), "headers": _headers_for(f, info), "drm": bool(f.get("has_drm")),
            "filesize": f.get("filesize"), "dub": _is_dub(f), "lp": f.get("language_preference") or 0}


def _is_dub(f):
    """True for an audio track that isn't the original: YouTube's automatic AI dubs (e.g. Italian over a Mandarin and
    English stream) and other dubbed or described tracks. yt-dlp marks the original with language_preference 10."""
    note = " ".join(str(f.get(k) or "") for k in ("format_note", "format")).lower()
    url = str(f.get("url") or "").lower()
    if "dubbed" in note or "descri" in note or "acont%3ddubbed" in url or "acont=dubbed" in url:
        return True
    lp = f.get("language_preference")
    return "maybe" if isinstance(lp, (int, float)) and lp < 0 and "original" not in note else False


def choose_formats(fmts, max_height=1080):
    """Pick the cheapest rendition that carries audio (for listening), a small picture (for looking), and the best
    picture up to max_height (for the final clips)."""
    fmts = [f for f in fmts if f.get("url") and not f.get("drm") and f["protocol"] in ("hls", "http")]
    if not fmts:
        return {}
    # never listen to (or post) a dubbed track. "maybe": a track yt-dlp ranks below the original/default one, which
    # only counts as a dub when the video does have an original or default track.
    marked = any(f["audio"] and f.get("dub") is False and f.get("lp", 0) >= 5 for f in fmts) or \
        any(f["audio"] and f.get("dub") is True for f in fmts)
    if marked:
        clean = [f for f in fmts if not (f["audio"] and f.get("dub"))]
        if any(f["audio"] for f in clean):
            fmts = clean
    with_audio = [f for f in fmts if f["audio"]]
    audio = min(with_audio, key=lambda f: (f["video"], f["tbr"] or 1e9, f.get("height") or 0), default=None)
    vids = [f for f in fmts if f["video"]]
    preview = None
    if vids:
        small = [f for f in vids if (f.get("height") or 0) >= 200]
        preview = min(small or vids, key=lambda f: ((f.get("height") or 9999), f["tbr"] or 1e9))
    thumb = min(vids, key=lambda f: ((f.get("height") or 9999), f["tbr"] or 1e9), default=None)
    final = None
    if vids:
        ok = [f for f in vids if (f.get("height") or 0) <= max_height] or vids
        final = max(ok, key=lambda f: ((f.get("height") or 0), f["tbr"] or 0, f["audio"]))
    final_audio = None
    if final and not final["audio"]:
        aud = [f for f in fmts if f["audio"] and not f["video"]]
        final_audio = max(aud, key=lambda f: f["tbr"] or 0, default=None)
    return {"audio": audio, "thumb": thumb, "preview": preview, "final": final, "final_audio": final_audio}


def classify_error(msg):
    m = str(msg).lower()
    if "drm" in m:
        return SourceError("This recording is protected by DRM, so ClipForge will not touch it.", "drm",
                           "DRM-protected video can't be analysed or clipped. Use footage you have the files for and upload it.")
    if any(k in m for k in ("sign in", "log in", "login", "subscriber", "members-only", "members only", "age-restricted",
                            "confirm you", "private", "403")):
        return SourceError("This recording needs a sign-in (private, subscriber-only, age-restricted, or a bot check), "
                           "which ClipForge can't do on its own.", "login",
                           "Download it yourself from your account and upload the file to ClipForge.")
    if "geo" in m or "not available in your country" in m:
        return SourceError("This recording is region-locked.", "geo", "Upload the file instead.")
    if any(k in m for k in ("503", "502", "504", "429", "service unavailable", "too many requests", "temporarily", "busy",
                            "bad gateway", "gateway timeout")):
        return SourceError("The site is busy or temporarily refusing requests: " + str(msg)[:140], "network",
                           "Try again in a few minutes (what was already read is kept).")
    if any(k in m for k in ("unavailable", "removed", "not found", "404", "no longer", "does not exist")):
        return SourceError("The recording isn't available any more (removed, expired, or not published yet).",
                           "unavailable", "Twitch keeps past broadcasts for a limited time; check the link and try again.")
    if any(k in m for k in ("timed out", "connection", "proxy", "resolve", "unreachable", "reset")):
        return SourceError("Couldn't reach the site: " + str(msg)[:160], "network",
                           "Check your internet connection and try again.")
    return SourceError(str(msg)[:240], "unsupported")


def _key_for(url, info=None):
    if info and info.get("extractor_key") and info.get("id") and info["extractor_key"].lower() != "generic":
        return f"{info['extractor_key'].lower()}:{info['id']}"
    p = urlparse(url)
    return "url:" + hashlib.sha1((p.netloc + p.path).encode()).hexdigest()[:16]


class Source:
    def __init__(self, info):
        self.info = info
        self.meter = Meter()
        self._idx = {}
        self._lock = threading.RLock()
        import requests
        self.http = requests.Session()
        self.http.headers["User-Agent"] = "Mozilla/5.0 (ClipForge)"
        self.pool = ThreadPoolExecutor(4)
        self._acache = None            # audio pieces already fetched (see _cached_piece)
        self._acache_bytes = 0

    # ---- construction ----
    @classmethod
    def from_json(cls, d):
        d = dict(d)
        meter = d.pop("meter", None)
        s = cls(d)
        if meter:
            s.meter.d.update(meter)
        return s

    def to_json(self):
        d = dict(self.info)
        d["meter"] = self.meter.snapshot()
        return d

    @property
    def key(self):
        return self.info["key"]

    @property
    def duration(self):
        return float(self.info.get("duration") or 0)

    def fmt(self, which):
        return (self.info.get("fmts") or {}).get(which)

    def refresh(self):
        """Signed links expire: look the page up again and keep going."""
        if self.info.get("kind") != "page":
            return
        fresh = resolve(self.info["url"], self.info.get("max_height", 1080))
        with self._lock:
            self.info["fmts"] = fresh.info["fmts"]
            self.info["resolved_at"] = time.time()
            self._idx.clear()

    # ---- planning ----
    def methods_for(self, which):
        f = self.fmt(which)
        if self.info.get("kind") == "local":
            return ["local"]
        if not f:
            return []
        out = []
        if f["protocol"] == "hls":
            try:
                ix = self.index(which)
                if ix.enc is None and not any(s["br"] for s in ix.segs):
                    out.append("hls_segments")
            except SourceError:
                raise
            except Exception:
                pass
        if which == "audio" and f["protocol"] == "http" and (f.get("ext") or "") in ("webm", "m4a", "mp4", "weba"):
            out.append("byte_index")       # checked when first used: needs a file index and real range support
        if f["protocol"] == "hls" or (f["protocol"] == "http" and self.range_ok(which)):
            out.append("ffmpeg_range")
        if self.info.get("kind") == "page":
            # YouTube slows ffmpeg's single long range request to a crawl (a 20 s audio read once took 2 minutes), so
            # yt-dlp goes before it there. byte_index (plain chunked range requests) stays first: a 10-minute section
            # took yt-dlp 5 minutes on a real replay.
            if f["protocol"] == "http" and self.info.get("platform") == "youtube" and "ffmpeg_range" in out:
                out.insert(out.index("ffmpeg_range"), "ytdlp_section")
            else:
                out.append("ytdlp_section")
        return out

    def range_ok(self, which):
        """Does this file really support partial retrieval? Asked of the server (a 206 answer with Content-Range), never assumed."""
        f = self.fmt(which)
        key = "range_ok:" + (f["url"] if f else "")
        if key in self.info:
            return self.info[key]
        try:
            r = self.http.get(f["url"], headers={**(f.get("headers") or {}), "Range": "bytes=0-0"}, stream=True, timeout=(10, 20))
            good = r.status_code == 206 and "content-range" in {k.lower() for k in r.headers}
            r.close()
        except Exception:
            return False            # couldn't ask: don't claim it, and don't remember the failure
        self.info[key] = good
        return good

    def best_method(self, which):
        m = self.methods_for(which)
        return m[0] if m else None

    def index(self, which):
        with self._lock:
            ix = self._idx.get(which)
            if ix:
                return ix
        f = self.fmt(which)
        if not f or f["protocol"] != "hls":
            raise SourceError("Not an HLS rendition.", "unsupported")
        text = self._get_text(f["url"], f["headers"])
        if "#EXT-X-STREAM-INF" in text:       # a master playlist: take its first (or only) variant
            variants, _ = parse_master(text, f["url"])
            if not variants:
                raise SourceError("The playlist has no streams.", "unsupported")
            text = self._get_text(variants[0]["url"], f["headers"])
            base = variants[0]["url"]
        else:
            base = f["url"]
        segs, init, enc, vod = parse_media_playlist(text, base)
        if enc == "drm":
            raise SourceError("This stream is encrypted with DRM, so ClipForge will not touch it.", "drm",
                              "DRM-protected video can't be analysed or clipped.")
        if not segs:
            raise SourceError("The playlist has no video pieces yet.", "unavailable")
        ix = HlsIndex(f["url"], segs, init, enc, vod, f["headers"])
        with self._lock:
            self._idx[which] = ix
        return ix

    # ---- low-level HTTP ----
    def _get_text(self, url, headers, tries=4):
        return self._get(url, headers, "playlists", tries=tries).decode("utf-8", "replace")

    def _get(self, url, headers, kind, tries=4, byterange=None):
        last = None
        for i in range(tries):
            try:
                h = dict(headers or {})
                if byterange:
                    h["Range"] = f"bytes={byterange[1]}-{byterange[1] + byterange[0] - 1}"
                r = self.http.get(url, headers=h, timeout=(10, 40))
                if r.status_code in (401, 403, 404, 410):
                    raise Expired(f"HTTP {r.status_code}")
                if r.status_code >= 400:
                    raise IOError(f"HTTP {r.status_code}")
                self.meter.add(kind, len(r.content))
                return r.content
            except Expired:
                raise
            except Exception as e:
                last = e
                time.sleep(min(0.4 * 2 ** i, 4))
        raise IOError(f"download failed after {tries} tries: {last}")

    def _with_refresh(self, fn):
        """Run fn; if the address expired, look the page up again once and retry."""
        try:
            return fn()
        except Expired:
            if self.info.get("kind") != "page":
                raise SourceError("The stream address stopped working.", "network")
            self.refresh()
            return fn()

    RANGE_CHUNK = 8 * 1024 * 1024

    def _range(self, f, a, b, kind):
        """Bytes [a, b) of a single-file rendition by one Range request. A server that answers with the whole file (200)
        is refused rather than downloaded. -> (bytes, total size or None)"""
        h = {**(f.get("headers") or {}), "Range": f"bytes={a}-{b - 1}"}
        last = None
        for i in range(4):
            try:
                with self.http.get(f["url"], headers=h, stream=True, timeout=(10, 40)) as r:
                    if r.status_code in (401, 403, 404, 410):
                        raise Expired(f"HTTP {r.status_code}")
                    if r.status_code == 416:
                        return b"", None
                    if r.status_code != 206:
                        raise SourceError(f"The server answered a part request with HTTP {r.status_code}.", "unsupported")
                    data = r.content
                cr = r.headers.get("Content-Range", "")
                total = int(cr.rsplit("/", 1)[1]) if "/" in cr and cr.rsplit("/", 1)[1].isdigit() else None
                self.meter.add(kind, len(data))
                return data, total
            except (Expired, SourceError):
                raise
            except Exception as e:
                last = e
                time.sleep(min(0.4 * 2 ** i, 4))
        raise IOError(f"download failed after 4 tries: {last}")

    def _index_piece(self, which, t0, t1, path, kind, cancel=None):
        """Write the file's header plus the bytes covering [t0, t1] (by byte_index) to `path`. -> the piece's start time.
        Read it through a pipe: its internal offsets refer to the original file."""
        ix = self._media_index(which)
        st, a, b = ix.span(t0, t1)
        f = self.fmt(which)
        with open(path, "wb") as fh:
            fh.write(ix.init)
            pos, end = a, (b or ix.size)
            while pos < end:
                if cancel and cancel():
                    raise engine.Cancelled()
                data, _ = self._range(f, pos, min(pos + self.RANGE_CHUNK, end), kind)
                if not data:
                    break
                fh.write(data)
                pos += len(data)
        return st

    def _audio_track(self, which, t0, t1, work, kind, cancel):
        """The separate audio of a video-only rendition for [t0, t1], as a local file. -> (path, its start time)"""
        f = self.fmt(which)
        work = Path(work)
        work.mkdir(parents=True, exist_ok=True)
        if f["protocol"] == "hls":
            return self._hls_local(which, t0, t1, work, kind, cancel)[:2]
        if (f.get("ext") or "") in ("webm", "m4a", "mp4", "weba"):
            try:
                piece, out = work / "piece", work / "a.mka"
                st = self._index_piece(which, t0, t1, piece, kind, cancel)
                with open(piece, "rb") as fin:
                    engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", "pipe:0", "-ss", f"{max(0.0, t0 - st):.3f}",
                                "-t", f"{t1 - t0:.3f}", "-vn", "-c:a", "copy", str(out)], cancel=cancel, stdin=fin)
                return out, max(t0, st)
            except engine.Cancelled:
                raise
            except Exception:
                pass
        cut, c0 = self._remote_cut([f], t0, t1, work / "a.mkv", audio_only=True, cancel=cancel)
        return cut, c0

    def _media_index(self, which):
        """The file's own time -> byte map (WebM Cues / MP4 sidx), read once from the head (and, for WebM with the index
        at the end, the index element itself)."""
        import mediaindex
        f = self.fmt(which)
        key = "mindex:" + which
        with self._lock:
            ix = self._idx.get(key)
        if ix:
            return ix
        size = [f.get("filesize")]

        def read(a, b):
            data, total = self._range(f, a, b, "index")
            size[0] = size[0] or total
            return data
        head = read(0, mediaindex.HEAD)
        first = [True]

        def read2(a, b):
            if first[0] and a == 0 and b <= len(head):
                return head[:b]
            first[0] = False
            if b <= len(head):
                return head[a:b]
            return read(a, b)
        ix = mediaindex.parse(read2, size[0])
        if ix is None:
            raise SourceError("This file has no index ClipForge can use to read part of it.", "unsupported")
        if not ix.size:
            ix.size = size[0]
        with self._lock:
            self._idx[key] = ix
        return ix

    AUDIO_CACHE_MAX = 400 * 1024 * 1024

    def _cached_piece(self, s, ix, kind):
        """An audio piece, fetched at most once per run. Stage 1 listens to every piece and Stage 2 then listens again to the
        shortlisted stretches; on a real Twitch run that doubled the audio fetched (16 MB twice). Pieces are kept in a
        temporary folder (at most AUDIO_CACHE_MAX) that is removed when this Source is dropped or ClipForge exits."""
        import weakref
        with self._lock:
            if self._acache is None:
                self._acache = Path(tempfile.mkdtemp(prefix="cf_audio_"))
                weakref.finalize(self, shutil.rmtree, str(self._acache), True)
        name = hashlib.sha1(f"{s['u']}|{s.get('br')}".encode()).hexdigest()[:20]
        p = self._acache / name
        if p.exists():
            return p.read_bytes()
        data = self._get(s["u"], ix.headers, kind, byterange=s["br"])
        with self._lock:
            keep = self._acache_bytes + len(data) <= self.AUDIO_CACHE_MAX
            if keep:
                self._acache_bytes += len(data)
        if keep:
            tmp = p.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(p)
        return data

    # ---- HLS segment retrieval ----
    def _hls_local(self, which, t0, t1, work, kind, cancel=None):
        """Download only the segments that overlap [t0, t1] into `work`; write a local playlist. -> (playlist, first_t0, last_t1)"""
        ix = self.index(which)
        segs = ix.window(t0, t1)
        if not segs:
            raise SourceError(f"No video pieces cover {t0:.0f}–{t1:.0f}s (recording is {ix.total:.0f}s).", "unsupported")
        work = Path(work)
        work.mkdir(parents=True, exist_ok=True)
        lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{int(max(s['d'] for s in segs)) + 1}",
                 "#EXT-X-MEDIA-SEQUENCE:0"]
        if ix.init:
            name = "init.bin"
            (work / name).write_bytes(self._get(ix.init["u"], ix.headers, kind, byterange=ix.init["br"]))
            lines.append(f'#EXT-X-MAP:URI="{name}"')

        def grab(item):
            i, s = item
            if cancel and cancel():
                raise engine.Cancelled()
            ext = os.path.splitext(urlparse(s["u"]).path)[1] or ".ts"
            p = work / f"s{i:05d}{ext}"
            p.write_bytes(self._cached_piece(s, ix, kind) if which == "audio" else
                          self._get(s["u"], ix.headers, kind, byterange=s["br"]))
            return p.name

        names = list(self.pool.map(grab, list(enumerate(segs))))
        for s, nme in zip(segs, names):
            lines += [f"#EXTINF:{s['d']:.5f},", nme]
        lines.append("#EXT-X-ENDLIST")
        pl = work / "local.m3u8"
        pl.write_text("\n".join(lines) + "\n")
        return pl, segs[0]["t0"], segs[-1]["t1"]

    # ---- the three things callers ask for ----
    def audio_wav(self, t0, t1, wav, kind="audio", cancel=None):
        """16 kHz mono wav of [t0, t1] (the file starts exactly at t0). -> {"method", "bytes", "start"}"""
        t0, t1 = max(0.0, t0), min(t1, self.duration or t1)
        err = None
        for m in self._order("audio"):
            try:
                return self._with_refresh(lambda m=m: self._audio_via(m, t0, t1, Path(wav), kind, cancel))
            except engine.Cancelled:
                raise
            except SourceError as e:
                if e.kind in ("drm", "login"):
                    raise
                err = e
            except Exception as e:
                err = e
            self._demote("audio", m)
        raise SourceError(f"Couldn't read the audio of this recording ({err}).", getattr(err, "kind", "network"),
                          getattr(err, "advice", "") or "Try again, or use the full-download fallback in Settings.")

    def _audio_via(self, m, t0, t1, wav, kind, cancel):
        if m == "local":
            engine.extract_audio(self.info["path"], wav, t0, t1, cancel=cancel)
            return {"method": m, "bytes": 0, "start": t0}
        if m == "hls_segments":
            with tempfile.TemporaryDirectory() as td:
                pl, s0, _ = self._hls_local("audio", t0, t1, td, kind, cancel)
                cmd = [engine.ffmpeg(), "-y", "-loglevel", "error", "-allowed_extensions", "ALL", "-i", str(pl),
                       "-ss", f"{t0 - s0:.3f}", "-t", f"{t1 - t0:.3f}", "-vn", "-ac", "1", "-ar", "16000",
                       "-c:a", "pcm_s16le", "-f", "wav", str(wav)]
                engine.run(cmd, cancel=cancel)
            return {"method": m, "bytes": 0, "start": t0}
        if m == "ffmpeg_range":
            f = self.fmt("audio")
            with tempfile.TemporaryDirectory() as td:
                cut, c0 = self._remote_cut([f], t0, t1, Path(td) / "a.mkv", audio_only=True, cancel=cancel)
                skip = max(0.0, t0 - c0)
                engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", str(cut), "-ss", f"{skip:.3f}", "-t",
                            f"{t1 - t0:.3f}", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(wav)],
                           cancel=cancel)
            self.meter.add(kind, int((f.get("tbr") or 128) * 1000 / 8 * (t1 - t0 + 4)), exact=False)
            return {"method": m, "bytes": 0, "start": max(t0, c0)}
        if m == "byte_index":
            with tempfile.TemporaryDirectory() as td:
                piece = Path(td) / "piece"
                st = self._index_piece("audio", t0, t1, piece, kind, cancel)
                # fed through a pipe so ffmpeg reads the piece front to back and never follows the original file's offsets
                with open(piece, "rb") as fin:
                    engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", "pipe:0", "-ss", f"{max(0.0, t0 - st):.3f}",
                                "-t", f"{t1 - t0:.3f}", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav",
                                str(wav)], cancel=cancel, stdin=fin)
            return {"method": m, "bytes": 0, "start": max(t0, st)}
        if m == "ytdlp_section":
            with tempfile.TemporaryDirectory() as td:
                got = self._ytdlp_section(t0, t1, td, "worstaudio[acodec!=none]/bestaudio/worst", kind)
                engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", str(got), "-vn", "-ac", "1", "-ar", "16000",
                            "-c:a", "pcm_s16le", "-f", "wav", str(wav)], cancel=cancel)
            # yt-dlp cuts on a keyframe, so the start can be a little early: measure it
            return {"method": m, "bytes": 0, "start": t0, "approx": True}
        raise SourceError(f"Unknown method {m}")

    def frames(self, times, size=(64, 36), cancel=None, kind="frames"):
        """One small gray picture per requested time (HLS preview rendition; one segment each). -> list (None = unavailable)"""
        import numpy as np
        f = self.fmt("thumb")
        if f and f["protocol"] == "http" and self.info.get("kind") != "local" and self.range_ok("thumb"):
            return self._frames_http(f, times, size, cancel, kind)
        if not f or f["protocol"] != "hls" or "hls_segments" not in self.methods_for("thumb"):
            return [None] * len(times)
        ix = self.index("thumb")
        out = [None] * len(times)
        need = {}
        for k, t in enumerate(times):
            ws = ix.window(t, t + 0.01)
            if ws:
                need.setdefault(ws[0]["t0"], (ws[0], []))[1].append((k, t))

        def one(item):
            s, ks = item
            if cancel and cancel():
                raise engine.Cancelled()
            with tempfile.TemporaryDirectory() as td:
                ext = os.path.splitext(urlparse(s["u"]).path)[1] or ".ts"
                p = Path(td) / f"seg{ext}"
                p.write_bytes(self._get(s["u"], ix.headers, kind, byterange=s["br"]))
                src = p
                if ix.init:
                    (Path(td) / "init.bin").write_bytes(self._get(ix.init["u"], ix.headers, kind, byterange=ix.init["br"]))
                    pl = Path(td) / "l.m3u8"
                    pl.write_text(f'#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-TARGETDURATION:{int(s["d"]) + 1}\n'
                                  f'#EXT-X-MAP:URI="init.bin"\n#EXTINF:{s["d"]:.3f},\n{p.name}\n#EXT-X-ENDLIST\n')
                    src = pl
                res = []
                for k, t in ks:
                    # -ss AFTER -i: decode from the segment's keyframe and discard up to t. Input-side seeking inside a lone
                    # TS segment is unreliable (grey frames / nothing), and a 160p segment is trivial to decode.
                    r = subprocess.run([engine.ffmpeg(), "-loglevel", "error", *(["-allowed_extensions", "ALL"] if src.suffix == ".m3u8" else []),
                                        "-i", str(src), "-ss", f"{max(0.0, t - s['t0']):.2f}", "-frames:v", "1", "-vf",
                                        f"scale={size[0]}:{size[1]},format=gray", "-f", "rawvideo", "-"],
                                       capture_output=True)
                    if len(r.stdout) == size[0] * size[1]:
                        res.append((k, np.frombuffer(r.stdout, dtype=np.uint8).copy()))
                return res

        for res in self.pool.map(lambda it: self._with_refresh(lambda: one(it)), list(need.values())):
            for k, arr in res:
                out[k] = arr
        return out

    def _frames_http(self, f, times, size, cancel, kind):
        """Frames from a small single-file rendition (YouTube's 144p) by seeking with range requests: ffmpeg reads the
        index, then only the bytes around each requested time. Gives up quietly (None) if the server is slow."""
        import numpy as np
        out = [None] * len(times)
        fails = [0]

        def one(k):
            if cancel and cancel():
                raise engine.Cancelled()
            if fails[0] >= 3:            # the server isn't cooperating: don't spend the scan on pictures
                return k, None
            try:
                r = subprocess.run([engine.ffmpeg(), "-loglevel", "error", *self._hdr_args(f), "-ss", f"{max(0.0, times[k]):.2f}",
                                    "-i", f["url"], "-frames:v", "1", "-vf", f"scale={size[0]}:{size[1]},format=gray",
                                    "-f", "rawvideo", "-"], capture_output=True, timeout=25)
            except (OSError, subprocess.SubprocessError):
                r = None
            if r is None or len(r.stdout) != size[0] * size[1]:
                fails[0] += 1
                return k, None
            # one keyframe interval of a ~100 kbps rendition, plus the index read: an estimate, not a count
            self.meter.add(kind, int(max(f.get("tbr") or 100, 50) * 1000 / 8 * 5), exact=False)
            return k, np.frombuffer(r.stdout, dtype=np.uint8).copy()

        for k, arr in self.pool.map(one, range(len(times))):
            out[k] = arr
        return out

    def video_segment(self, t0, t1, out, quality="final", cancel=None, kind=None):
        """Footage for [t0, t1] as an mp4 at `out`. quality: final (best allowed picture, original audio) | preview (small).
        -> {"path","start","end","method","exact"}: the file's time 0 is `start` seconds into the recording."""
        which = "final" if quality == "final" else "preview"
        kind = kind or which
        t0, t1 = max(0.0, t0), min(t1, self.duration or t1)
        err = None
        for m in self._order(which):
            try:
                return self._with_refresh(lambda m=m: self._video_via(m, which, t0, t1, Path(out), kind, cancel))
            except engine.Cancelled:
                raise
            except SourceError as e:
                if e.kind in ("drm", "login"):
                    raise
                err = e
            except Exception as e:
                err = e
            self._demote(which, m)
        raise SourceError(f"Couldn't retrieve that part of the recording ({err}).", getattr(err, "kind", "network"),
                          "Try again, or turn on the full-download fallback in Settings.")

    def _hls_in(self, f):
        return ["-allowed_extensions", "ALL"] if (f or {}).get("protocol") == "hls" else []

    def _hdr_args(self, f):
        h = (f or {}).get("headers") or {}
        h = {k: v for k, v in h.items() if k.lower() not in ("accept-encoding",)}
        if not h:
            return []
        return ["-headers", "".join(f"{k}: {v}\r\n" for k, v in h.items())]

    def _video_via(self, m, which, t0, t1, out, kind, cancel):
        if m == "local":
            return self._local_segment(t0, t1, out, cancel)
        if m == "hls_segments":
            with tempfile.TemporaryDirectory() as td:
                pl, s0, s1 = self._hls_local(which, t0, t1, td, kind, cancel)
                aud = None
                f = self.fmt(which)
                if which == "final" and not f["audio"] and self.fmt("final_audio"):
                    # the picture comes in pieces; its sound may be another playlist or one plain file (YouTube)
                    aud = self._audio_track("final_audio", s0, s1, Path(td) / "a", kind, cancel)
                cmd = [engine.ffmpeg(), "-y", "-loglevel", "error", "-allowed_extensions", "ALL", "-i", str(pl)]
                if aud:
                    hls_in = ["-allowed_extensions", "ALL"] if str(aud[0]).endswith(".m3u8") else []
                    # line the sound up with the picture: skip its extra start, or delay it if it starts late
                    sync = ["-ss", f"{s0 - aud[1]:.3f}"] if s0 >= aud[1] else ["-itsoffset", f"{aud[1] - s0:.3f}"]
                    cmd += [*sync, *hls_in, "-i", str(aud[0])]
                    cmd += ["-map", "0:v:0", "-map", "1:a:0"]
                cmd += ["-c", "copy", "-movflags", "+faststart", str(out)]
                engine.run(cmd, cancel=cancel)
            return {"path": str(out), "start": s0, "end": s1, "method": m, "exact": True}
        if m == "ffmpeg_range":
            return self._ffmpeg_remote_segment(which, t0, t1, out, kind, cancel)
        if m == "ytdlp_section":
            with tempfile.TemporaryDirectory() as td:
                mh = self.info.get("max_height", 1080)
                sel = f"bv*[height<={mh}]+ba/b[height<={mh}]/b" if which == "final" else "worst[height>=200]/worst"
                got = self._ytdlp_section(t0, t1, td, sel, kind)
                engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", str(got), "-c", "copy",
                            "-movflags", "+faststart", str(out)], cancel=cancel)
            # keyframe-aligned cut: starts a little before t0 (footage.py measures the exact shift from the audio)
            return {"path": str(out), "start": t0, "end": t1, "method": m, "exact": False}
        raise SourceError(f"Unknown method {m}")

    def _local_segment(self, t0, t1, out, cancel):
        engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-ss", f"{t0:.3f}", "-i", self.info["path"], "-t",
                    f"{t1 - t0:.3f}", "-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(out)],
                   cancel=cancel)
        return {"path": str(out), "start": t0, "end": t1, "method": "local", "exact": False}

    def _src_start(self, f):
        """The recording's own first timestamp (HLS/MPEG-TS starts at e.g. 1.4 s rather than 0)."""
        key = "start:" + f["url"]
        if key in self._idx:              # asked once per address: each ask opens the stream again
            return self._idx[key]
        cmd = [engine.ffmpeg(), "-hide_banner", *self._hdr_args(f), *self._hls_in(f), "-i", f["url"]]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise IOError("the stream took more than a minute to say where it starts")
        m = re.search(r"start:\s*(-?[\d.]+)", r.stderr)
        v = float(m[1]) if m else 0.0
        with self._lock:
            self._idx[key] = v
        return v

    def _first_pts(self, path, stream="v:0"):
        """Timestamp (seconds) of the first packet of `stream` in a stream-copied cut. Uses ffmpeg alone: the ffmpeg bundled
        with ClipForge (imageio-ffmpeg) comes without ffprobe, so ffprobe can't be relied on."""
        try:
            r = subprocess.run([engine.ffmpeg(), "-hide_banner", "-loglevel", "error", "-copyts", "-i", str(path),
                                "-map", f"0:{stream}", "-c", "copy", "-frames:" + stream[0], "1", "-f", "framecrc", "-"],
                               capture_output=True, text=True, timeout=60)
            tb = re.search(r"^#tb \d+:\s*(\d+)/(\d+)", r.stdout, re.M)
            pkt = re.search(r"^\d+,\s*-?\d+,\s*(-?\d+),", r.stdout, re.M)
            if tb and pkt:
                return int(pkt[1]) * int(tb[1]) / int(tb[2])
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            m = re.search(r"start:\s*(-?[\d.]+)", subprocess.run([engine.ffmpeg(), "-hide_banner", "-i", str(path)],
                                                                   capture_output=True, text=True, timeout=60).stderr)
            return float(m[1]) if m else 0.0
        except (OSError, subprocess.SubprocessError):
            return 0.0

    def _remote_cut(self, fmts, t0, t1, out, audio_only=False, cancel=None):
        """Stream-copy [t0, t1] straight from the remote file/playlist into `out`, keeping the source's own timestamps, and
        report where in the recording the cut really starts (it begins on a keyframe, a little before t0).
        -> (path, content_start_seconds)"""
        f = fmts[0]
        cmd = [engine.ffmpeg(), "-y", "-loglevel", "error", "-copyts"]
        base = self._src_start(f)
        for k, fm in enumerate(fmts):
            cmd += [*self._hdr_args(fm), *self._hls_in(fm), "-ss", f"{t0:.3f}", "-i", fm["url"]]
        cmd += ["-to", f"{base + t1:.3f}"]
        if audio_only:
            cmd += ["-map", "0:a:0", "-vn", "-c", "copy"]
        else:
            cmd += ["-map", "0:v:0"] + (["-map", "1:a:0"] if len(fmts) > 1 else ["-map", "0:a:0?"]) + ["-c", "copy"]
        cmd += [str(out)]
        # ffmpeg reading a remote file can crawl (YouTube once took 27 minutes for 20 s, then gave up): cap it, so the
        # caller moves on to the next way of reading
        limit = 60 + 2 * max(0.0, t1 - t0)
        deadline, timed = time.time() + limit, []

        def stop():
            if cancel and cancel():
                return True
            if time.time() > deadline:
                timed.append(1)
                return True
            return False
        try:
            engine.run(cmd, cancel=stop)
        except engine.Cancelled:
            if timed:
                raise IOError(f"reading that part took more than {limit:.0f} s, so it was abandoned")
            raise
        first = self._first_pts(out, "a:0" if audio_only else "v:0")
        return out, first - base

    def _ffmpeg_remote_segment(self, which, t0, t1, out, kind, cancel):
        f = self.fmt(which)
        fm = [f]
        if which == "final" and not f["audio"] and self.fmt("final_audio"):
            fm.append(self.fmt("final_audio"))
        with tempfile.TemporaryDirectory() as td:
            cut, c0 = self._remote_cut(fm, t0, t1, Path(td) / "cut.mkv", cancel=cancel)
            engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-i", str(cut), "-c", "copy", "-avoid_negative_ts",
                        "make_zero", "-movflags", "+faststart", str(out)], cancel=cancel)
        w, h, d = engine.probe(out)
        self.meter.add(kind, int((f.get("tbr") or 1000) * 1000 / 8 * d), exact=False)
        return {"path": str(out), "start": max(0.0, c0), "end": max(0.0, c0) + d, "method": "ffmpeg_range", "exact": True}

    def _ytdlp_section(self, t0, t1, td, fmt_sel, kind):
        import yt_dlp
        from yt_dlp.utils import download_range_func
        engine.ensure_ffmpeg_on_path()
        opts = engine._ydl_base({"format": fmt_sel, "outtmpl": str(Path(td) / "sec.%(ext)s"),
                                 "download_ranges": download_range_func(None, [(t0, t1)]),
                                 "force_keyframes_at_cuts": False, "merge_output_format": "mkv"})
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(self.info["url"], download=True)
        files = [p for p in Path(td).glob("sec.*") if p.suffix not in (".part", ".ytdl")]
        if not files:
            raise IOError("yt-dlp produced no file")
        got = max(files, key=lambda p: p.stat().st_size)
        self.meter.add(kind, got.stat().st_size, exact=False)
        return got

    # ---- method bookkeeping ----
    def _order(self, which):
        with self._lock:
            order = (self.info.setdefault("order", {})).get(which)
            if not order:
                order = self.methods_for(which)
                self.info["order"][which] = order
        if not order:
            raise SourceError("This recording has no playable address that ClipForge can read part by part.", "unsupported",
                              "Only the web page was found. Upload the video file, or use full download if it is allowed.")
        return list(order)

    def _demote(self, which, m):
        with self._lock:
            o = self.info.get("order", {}).get(which) or []
            if m in o and len(o) > 1:
                o.remove(m)
                self.info.setdefault("failed", {}).setdefault(which, []).append(m)

    def describe(self):
        meths = {}
        for w in ("audio", "preview", "final"):
            try:
                meths[w] = (self.info.get("order", {}).get(w) or self.methods_for(w))[:1]
            except Exception:
                meths[w] = []
        return meths


# ---------------------------------------------------------------- resolving a link

DIRECT = (".m3u8", ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".ts")


def _refuse_drm(src):
    """Read the playlists of the renditions we'd use. A licence-protected stream is refused here, before anything is fetched."""
    seen = set()
    for which in ("audio", "preview", "final"):
        f = src.fmt(which)
        if f and f["protocol"] == "hls" and f["url"] not in seen:
            seen.add(f["url"])
            try:
                src.index(which)
            except SourceError as e:
                if e.kind == "drm":
                    raise
            except Exception:
                pass


def resolve(url, max_height=1080):
    """Turn a link (platform page, direct playlist/file, or local path) into a Source."""
    if os.path.exists(url):
        i = engine.probe_info(url)
        return Source({"kind": "local", "path": os.path.abspath(url), "url": url, "key": "file:" + hashlib.sha1(url.encode()).hexdigest()[:16],
                       "platform": "file", "duration": i["dur"], "title": Path(url).name, "is_live": False,
                       "fmts": {}, "resolved_at": time.time(), "max_height": max_height})
    path = urlparse(url).path.lower()
    if path.endswith(DIRECT):
        return _resolve_direct(url, max_height)
    return _resolve_page(url, max_height)


def _resolve_direct(url, max_height):
    import requests
    info = {"kind": "direct", "url": url, "key": _key_for(url), "platform": "direct", "title": Path(urlparse(url).path).name,
            "is_live": False, "resolved_at": time.time(), "max_height": max_height}
    fmts = []
    if urlparse(url).path.lower().endswith(".m3u8"):
        r, last = None, None
        for i in range(4):
            try:
                r = requests.get(url, timeout=(10, 30))
                if r.status_code in (401, 403, 404, 410):
                    raise classify_error(f"HTTP {r.status_code}")
                r.raise_for_status()
                break
            except SourceError:
                raise
            except Exception as e:
                last, r = e, None
                time.sleep(min(0.4 * 2 ** i, 3))
        if r is None:
            raise classify_error(last)
        text = r.text
        if "#EXT-X-STREAM-INF" in text:
            variants, groups = parse_master(text, url)
            for v in variants:
                has_video = bool(v["height"]) or "avc" in v["codecs"].lower() or "hvc" in v["codecs"].lower() or "hev" in v["codecs"].lower()
                fmts.append({"id": v["url"].rsplit("/", 2)[-2] if "/" in v["url"] else "v", "url": v["url"], "protocol": "hls",
                             "height": v["height"], "tbr": v["bandwidth"] / 1000, "video": has_video, "audio": True,
                             "ext": "ts", "headers": {}, "drm": False})
        else:
            segs, init, enc, vod = parse_media_playlist(text, url)
            if enc == "drm":
                raise SourceError("This stream is encrypted with DRM, so ClipForge will not touch it.", "drm")
            fmts.append({"id": "media", "url": url, "protocol": "hls", "height": None, "tbr": 0, "video": True, "audio": True,
                         "ext": "ts", "headers": {}, "drm": False})
            info["duration"] = segs[-1]["t1"] if segs else 0
            info["is_live"] = not vod
    else:
        i = engine.probe_info(url)
        info["duration"] = i["dur"]
        fmts.append({"id": "file", "url": url, "protocol": "http", "height": i["h"], "tbr": 0, "video": True, "audio": True,
                     "ext": "mp4", "headers": {}, "drm": False})
    info["fmts"] = choose_formats(fmts, max_height)
    if not info["fmts"]:
        raise SourceError("No playable stream was found at that address.", "unsupported")
    if not info.get("duration"):
        try:
            tmp = Source(info)
            info["duration"] = tmp.index("audio" if info["fmts"].get("audio") else "final").total
        except Exception:
            pass
    if info.get("is_live"):
        raise SourceError("This is a live stream that hasn't ended. Wait for the replay.", "live")
    src = Source(info)
    _refuse_drm(src)
    return src


RESOLVE_LIMIT = 150    # seconds; a normal look-up takes 5-15 s


def _extract_page(url, limit=RESOLVE_LIMIT):
    """yt-dlp's look-up of a page, time-limited: a stuck look-up becomes a "network" error so the job retries it."""
    try:
        return engine.extract_limited(url, engine._ydl_base({"skip_download": True}), limit)
    except TimeoutError:
        raise SourceError(f"The site took more than {limit // 60} minutes to answer, so ClipForge stopped waiting.", "network",
                          "Try again in a minute. If it keeps happening, the site may be blocking or rate-limiting.")
    except engine.Cancelled:
        raise
    except Exception as e:
        raise classify_error(engine._clean(e))


def _resolve_page(url, max_height):
    d = _extract_page(url)
    if d.get("_type") == "playlist" and d.get("entries"):
        d = next((e for e in d["entries"] if e), d)
    if d.get("is_live") or d.get("live_status") in ("is_live", "is_upcoming"):
        raise SourceError("This stream is still live (or hasn't started). Wait for the replay to be published.", "live",
                          "ClipForge analyses finished recordings.")
    fmts = [_norm_format(f, d) for f in (d.get("formats") or []) if f.get("url")]
    if not fmts and d.get("url"):
        fmts = [_norm_format({"url": d["url"], "protocol": d.get("protocol") or "https", "vcodec": "x", "acodec": "x",
                              "height": d.get("height")}, d)]
    if fmts and all(f["drm"] for f in fmts):
        raise SourceError("This recording is protected by DRM, so ClipForge will not touch it.", "drm")
    chosen = choose_formats(fmts, max_height)
    if not chosen or not chosen.get("audio"):
        raise SourceError("The site gave a web page but no stream address ClipForge can read part by part.", "unsupported",
                          "Upload the video file instead, or turn on the full-download fallback if you're allowed to download it.")
    info = {"kind": "page", "url": url, "key": _key_for(url, d), "platform": (d.get("extractor_key") or "").lower() or "web",
            "ext_id": d.get("id"), "title": d.get("title"), "duration": d.get("duration"), "is_live": False,
            "fmts": chosen, "resolved_at": time.time(), "max_height": max_height,
            "captions": _caption_urls(d), "chapters": _chapters(d), "uploader": d.get("uploader") or d.get("channel"), "released": released_at(d)}
    src = Source(info)
    _refuse_drm(src)
    return src


def released_at(d):
    """When a video or stream went out (unix time) from yt-dlp's info, or None if the site doesn't say."""
    for k in ("release_timestamp", "timestamp"):
        if d.get(k):
            try:
                return float(d[k])
            except (TypeError, ValueError):
                pass
    for k in ("release_date", "upload_date"):
        v = str(d.get(k) or "")
        if re.fullmatch(r"\d{8}", v):
            from datetime import datetime, timezone
            return datetime.strptime(v, "%Y%m%d").replace(tzinfo=timezone.utc).timestamp()
    return None


def _chapters(d):
    """What is on when, in the site's words (Twitch lists the game or category). -> [{"s", "title"}]"""
    return [{"s": float(c.get("start_time") or 0), "title": str(c["title"])[:80]} for c in d.get("chapters") or []
            if c.get("title")][:80]


def _caption_urls(d):
    """Platform-provided captions (YouTube): used instead of listening, where they exist."""
    out = {}
    for src_key in ("subtitles", "automatic_captions"):
        for lang, items in (d.get(src_key) or {}).items():
            for it in items:
                if it.get("ext") == "json3" and it.get("url"):
                    out.setdefault(lang, {"url": it["url"], "auto": src_key == "automatic_captions"})
    return out


def captions_to_words(json3):
    """YouTube json3 captions -> [{"w","s","e"}] (word timing when given, otherwise spread over the line).
    A line's pieces are joined as written before it is split into words: for captions translated from Chinese (and
    some others) YouTube times every 1-3 letters separately ("W", "he", "re", "'s"), and only the spaces in the joined
    line say where the words are. A word starts at the time of the piece its first letter is in."""
    words = []
    for ev in json3.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        t0 = ev.get("tStartMs", 0) / 1000.0
        d = ev.get("dDurationMs", 0) / 1000.0
        line, at = "", []                 # the joined line, and the time of each of its characters
        for s in segs:
            u = (s.get("utf8") or "").replace("\n", " ")
            line += u
            at += [t0 + s.get("tOffsetMs", 0) / 1000.0] * len(u)
        toks = [(m.group(), at[m.start()]) for m in re.finditer(r"\S+", line)]
        for i, (w, ts) in enumerate(toks):
            nxt = toks[i + 1][1] if i + 1 < len(toks) else t0 + d
            words.append({"w": w, "s": round(ts, 2), "e": round(max(ts + 0.05, min(nxt, ts + 0.6)), 2)})
    words.sort(key=lambda x: x["s"])
    return words


# ---------------------------------------------------------------- "can this link be analysed remotely?" report

def selftest(url, max_height=1080, seconds=20, cancel=None):
    """Really try it: resolve, fetch a short stretch of audio from the middle by every method that applies, and decode a
    frame. Reports what worked, what it cost and what didn't, so nobody has to take a platform's behaviour on trust."""
    rep = {"url": url, "steps": [], "ok": False}
    t_all = time.time()

    def step(name, fn):
        t = time.time()
        try:
            r = fn()
            rep["steps"].append({"step": name, "ok": True, "seconds": round(time.time() - t, 2), **(r or {})})
            return r
        except engine.Cancelled:
            raise
        except Exception as e:
            rep["steps"].append({"step": name, "ok": False, "seconds": round(time.time() - t, 2), "error": str(e)[:300],
                                 "advice": getattr(e, "advice", "")})
            return None

    box = {}

    def do_resolve():
        box["src"] = resolve(url, max_height)
        s = box["src"]
        rep["platform"], rep["title"], rep["duration"] = s.info.get("platform"), s.info.get("title"), s.duration
        rep["formats"] = {k: ({"id": v["id"], "protocol": v["protocol"], "height": v.get("height"), "tbr": v.get("tbr")}
                              if v else None) for k, v in s.info["fmts"].items()}
        rep["methods"] = {w: s.methods_for(w) for w in ("audio", "thumb", "preview", "final")}
        return {"title": s.info.get("title"), "duration": s.duration}
    if not step("Find the video", do_resolve):
        rep["verdict"] = "Not analysable remotely: " + (rep["steps"][-1].get("error") or "")
        rep["advice"] = rep["steps"][-1].get("advice") or "Upload the file, or use the full-download fallback if you may download it."
        rep["seconds"] = round(time.time() - t_all, 1)
        return rep
    src = box["src"]
    mid = max(0.0, min(src.duration * 0.4, max(0.0, src.duration - seconds - 1))) if src.duration else 0.0
    import numpy as np
    for m in rep["methods"]["audio"]:
        def go(m=m):
            with tempfile.TemporaryDirectory() as td:
                wav = Path(td) / "a.wav"
                before = src.meter.total()
                src._audio_via(m, mid, mid + seconds, wav, "selftest", cancel)
                n = engine._wav_seconds(wav)
                x = engine._read_wav(wav, 0, n)
                rms = float(np.sqrt((x ** 2).mean())) if len(x) else 0.0
                if n < seconds * 0.8 or rms < 1e-4:
                    raise RuntimeError(f"got {n:.1f}s of audio, level {rms:.5f}: that is not usable audio")
                return {"audio_seconds": round(n, 1), "level": round(rms, 4), "bytes": src.meter.total() - before,
                        "method": m, "from": round(mid, 1)}
        step(f"Listen to {seconds}s from {mid / 60:.0f} min in ({m})", go)
    thumb_m = rep["methods"].get("thumb") or []
    tf = src.fmt("thumb") or {}
    if "hls_segments" in thumb_m or (tf.get("protocol") == "http" and "ffmpeg_range" in thumb_m):
        def look():
            fr = src.frames([mid + 2], cancel=cancel, kind="selftest")
            if fr[0] is None:
                raise RuntimeError("no picture could be decoded")
            return {"frame": "decoded", "method": "hls_segments" if "hls_segments" in thumb_m else "ffmpeg_range"}
        step("Look at a frame (preview rendition)", look)
    ok = [s for s in rep["steps"] if s["ok"] and s["step"].startswith("Listen")]
    rep["ok"] = bool(ok)
    rep["analysed_from"] = "audio" if ok else None
    if ok:
        rep["method"] = ok[0]["method"]
        rep["verdict"] = "Can be analysed remotely: " + METHOD_LABEL.get(ok[0]["method"], ok[0]["method"])
        if src.duration and (src.fmt("final") or {}).get("tbr"):
            rep["full_download_estimate_mb"] = round(src.duration * src.fmt("final")["tbr"] * 1000 / 8 / 1e6)
    else:
        rep["verdict"] = "Could not listen to this recording remotely."
        rep["advice"] = "Upload the file, or use the full-download fallback if you're allowed to download it."
    rep["seconds"] = round(time.time() - t_all, 1)
    return rep
