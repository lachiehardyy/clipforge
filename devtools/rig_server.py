#!/usr/bin/env python3
"""A small web server that behaves like a video platform's CDN, for testing: it serves a folder over HTTP with
Range support, counts every byte it sends, and can throttle the speed so timings mean something.

  GET /__stats   -> {"bytes": total, "requests": n, "by_kind": {...}}
  GET /__reset   -> zero the counters
Use as a module (start(folder, port, mbps)) or run it: rig_server.py FOLDER [--port 8899] [--mbps 100]
"""
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

STATS = {"bytes": 0, "requests": 0, "by_kind": {}, "log": []}
_lock = threading.Lock()
BUCKET = {"t": 0.0}
CONFIG = {"root": None, "bytes_per_s": 100e6 / 8, "fail_next": 0, "no_range": False, "fail_every": 0, "_n": 0, "latency": 0.0, "token": None}


def kind_of(path):
    if path.endswith(".m3u8"):
        return "playlist"
    if "/audio_only/" in path:
        return "hls_audio_only"
    for r in ("160p", "360p", "720p"):
        if f"/{r}/" in path:
            return "hls_" + r
    if path.endswith(".mp4"):
        return "mp4_range" if False else "mp4"
    return "other"


class Quiet(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self._serve(head=True)

    def do_GET(self):
        self._serve()

    def _serve(self, head=False):
        u = urlparse(self.path)
        p = unquote(u.path)
        if p == "/__stats":
            body = json.dumps({k: v for k, v in STATS.items() if k != "log"}).encode()
            return self._send(200, body, "application/json")
        if p == "/__reset":
            with _lock:
                STATS.update(bytes=0, requests=0, by_kind={}, log=[])
            return self._send(200, b"ok", "text/plain")
        if CONFIG["fail_every"] and not p.startswith("/__"):
            CONFIG["_n"] += 1
            if CONFIG["_n"] % CONFIG["fail_every"] == 0:
                return self._send(503, b"busy", "text/plain")
        if CONFIG["fail_next"] > 0 and not p.startswith("/__"):
            CONFIG["fail_next"] -= 1
            return self._send(503, b"busy", "text/plain")
        if CONFIG["token"] and "token=" + CONFIG["token"] not in (u.query or ""):
            return self._send(403, b"expired", "text/plain")
        f = (CONFIG["root"] / p.lstrip("/")).resolve()
        if CONFIG["root"].resolve() not in f.parents or not f.is_file():
            return self._send(404, b"nope", "text/plain")
        size = f.stat().st_size
        rng = None if CONFIG["no_range"] else self.headers.get("Range")
        start, end, code = 0, size - 1, 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m[1] == "":
                    start = max(0, size - int(m[2]))
                else:
                    start = int(m[1])
                    if m[2]:
                        end = min(int(m[2]), size - 1)
                code = 206
        if start >= size:
            return self._send(416, b"", "text/plain")
        length = end - start + 1
        ctype = "video/mp2t" if p.endswith(".ts") else "application/vnd.apple.mpegurl" if p.endswith(".m3u8") else "video/mp4"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if not CONFIG["no_range"]:
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head:
            return
        k = kind_of(p)
        with _lock:
            STATS["requests"] += 1
            STATS["by_kind"].setdefault(k, {"bytes": 0, "requests": 0})["requests"] += 1
            STATS["log"].append((round(time.time(), 2), p, start, end))
        sent = 0
        with open(f, "rb") as fh:
            fh.seek(start)
            t0 = time.time()
            while sent < length:
                chunk = fh.read(min(65536, length - sent))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                sent += len(chunk)
                with _lock:
                    STATS["bytes"] += len(chunk)
                    STATS["by_kind"][k]["bytes"] += len(chunk)
                bps = CONFIG["bytes_per_s"]
                if bps:                         # one shared link: all connections together get `bps`
                    with _lock:
                        now = time.time()
                        BUCKET["t"] = max(BUCKET["t"], now) + len(chunk) / bps
                        wait = BUCKET["t"] - now
                    if wait > 0.05:
                        time.sleep(wait - 0.05)

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start(folder, port=0, mbps=100.0):
    CONFIG["root"] = Path(folder)
    CONFIG["bytes_per_s"] = mbps * 1e6 / 8 if mbps else 0
    srv = Quiet(("127.0.0.1", port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--mbps", type=float, default=100.0)
    a = ap.parse_args()
    srv, port = start(a.folder, a.port, a.mbps)
    print(f"serving {a.folder} on http://127.0.0.1:{port} at {a.mbps} Mbit/s")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        sys.exit(0)
