"""Live chat activity while ClipForge watches a stream.

Chat is the best "something just happened" signal there is: when a streamer does something wild, chat floods with
messages, laughing emotes and "CLIP IT". ClipForge only counts messages (and how many of them are reactions); it never
writes in chat, never signs in, and keeps nothing after the session ends.

- Kick:   the public chat feed the Kick website itself reads (Pusher), chatroom found from the channel's public info.
- Twitch: the public chat server, read anonymously (the same way any chat viewer reads it, no account needed).
Both are best effort: if chat can't be reached, watching carries on with what is said and how loud it gets.
"""
import json
import re
import socket
import threading
import time
import traceback
from collections import deque

KICK_PUSHER = "wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679?protocol=7&client=js&version=8.4.0&flash=false"
KICK_MSG_EVENT = "App\\Events\\ChatMessageEvent"
# what viewers type when something is funny, shocking or clip-worthy (Kick emotes arrive as [emote:123:KEKW])
HYPE_RE = re.compile(r"(\bclip\s*(it|that|this)\b|\bclipped\b|kekw|\bomegalul|\blul\b|\blmf?ao+\b|\blo+l+\b|\bha(ha)+\b|"
                     r"pogg?(ers|u|champ)?\b|\bw+\b|\bl+\b|\bno\s?way\b|\bwtf\b|\bomg\b|\bbro+\b|\bholy\b|\bdamn\b|\binsane\b|"
                     r"💀|😂|🤣|😭|🔥|‼|\?\?\?|!!!)", re.I)


class ChatCounter:
    """Collects message times (wall clock) and how many were reactions. Thread-safe; keeps the last hour only."""

    KEEP = 3600

    def __init__(self, label):
        self.label = label
        self.msgs = deque()          # (wall_time, is_hype)
        self.lock = threading.Lock()
        self.state = "connecting"    # connecting | live | unavailable | stopped
        self.error = None
        self.stop_flag = threading.Event()
        self.total = 0
        self.since = time.time()     # chat is only compared with "the usual" once there is a usual to compare with

    def add(self, text, at=None):
        at = at or time.time()
        hype = bool(HYPE_RE.search(text or ""))
        with self.lock:
            self.msgs.append((at, hype))
            self.total += 1
            while self.msgs and self.msgs[0][0] < at - self.KEEP:
                self.msgs.popleft()

    def window(self, a, b):
        """-> (messages, reactions) with wall time in [a, b)."""
        with self.lock:
            got = [h for t, h in self.msgs if a <= t < b]
        return len(got), sum(got)

    def heat(self, a, b, base_span=300.0):
        """How busy chat was in [a, b) (wall clock) compared with the usual over the 5 minutes before.
        -> {"rate", "base", "ratio", "hype"} or None when there isn't enough chat to tell."""
        base_span = min(base_span, a - self.since)
        if base_span < 90:
            return None              # less than 90 s of chat seen so far: no baseline yet
        n, hype = self.window(a, b)
        bn, _ = self.window(a - base_span, a)
        dur = max(1.0, b - a)
        rate, base = n / dur, bn / base_span
        if self.state != "live" or (n < 4 and bn < 10):
            return None
        base = max(base, 0.05)
        return {"rate": round(rate, 2), "base": round(base, 2), "ratio": round(rate / base, 2),
                "hype": round(hype / n, 2) if n else 0.0, "n": n}

    def peak(self, a, b, step=2.0, span=10.0):
        """The busiest `span`-second stretch of chat in [a, b) -> (wall time of its middle, heat) or (None, None)."""
        best, at = None, None
        t = a
        while t + span <= b + 1e-6:
            h = self.heat(t, t + span)
            if h and (best is None or h["ratio"] * (1 + h["hype"]) > best["ratio"] * (1 + best["hype"])):
                best, at = h, t + span / 2
            t += step
        return at, best

    def stop(self):
        self.stop_flag.set()
        if self.state != "unavailable":
            self.state = "stopped"


def _kick_chatroom(slug):
    """The channel's chatroom id from Kick's public channel info (the same request the Kick website makes)."""
    import yt_dlp
    from yt_dlp.networking import Request
    from yt_dlp.networking.impersonate import ImpersonateTarget
    import engine
    with yt_dlp.YoutubeDL(engine._ydl_base({"quiet": True})) as ydl:
        last = None
        for ext in ({"impersonate": ImpersonateTarget()}, {}):     # browser-like first (Kick's site checks), plain second
            try:
                r = ydl.urlopen(Request(f"https://kick.com/api/v2/channels/{slug}", headers={"Accept": "application/json"},
                                        extensions=ext))
                d = json.loads(r.read().decode("utf-8", "replace"))
                cid = (d.get("chatroom") or {}).get("id")
                if cid:
                    return int(cid)
            except Exception as e:           # noqa: BLE001
                last = e
    raise RuntimeError(f"Kick chat room not found ({last})" if last else "Kick chat room not found")


def _kick_loop(counter, slug):
    from websockets.sync.client import connect
    room = _kick_chatroom(slug)
    with connect(KICK_PUSHER, open_timeout=20, close_timeout=2, max_size=2 ** 20) as ws:
        ws.send(json.dumps({"event": "pusher:subscribe", "data": {"auth": "", "channel": f"chatrooms.{room}.v2"}}))
        counter.state = "live"
        while not counter.stop_flag.is_set():
            try:
                raw = ws.recv(timeout=30)
            except TimeoutError:
                ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                continue
            m = json.loads(raw)
            ev = m.get("event")
            if ev == "pusher:ping":
                ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
            elif ev == KICK_MSG_EVENT:
                try:
                    d = json.loads(m.get("data") or "{}")
                except ValueError:
                    d = {}
                counter.add(d.get("content") or "")


def _twitch_loop(counter, login):
    s = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=20)
    try:
        s.sendall(f"NICK justinfan{int(time.time()) % 100000}\r\nJOIN #{login.lower()}\r\n".encode())
        counter.state = "live"
        s.settimeout(30)
        buf = b""
        while not counter.stop_flag.is_set():
            try:
                got = s.recv(65536)
            except socket.timeout:
                s.sendall(b"PING :tmi.twitch.tv\r\n")
                continue
            if not got:
                raise ConnectionError("chat closed the connection")
            buf += got
            *lines, buf = buf.split(b"\r\n")
            for ln in lines:
                t = ln.decode("utf-8", "replace")
                if t.startswith("PING"):
                    s.sendall(b"PONG :tmi.twitch.tv\r\n")
                elif " PRIVMSG " in t:
                    counter.add(t.split(" :", 1)[-1] if " :" in t else "")
    finally:
        s.close()


LOOPS = {"kick": _kick_loop, "twitch": _twitch_loop}


def follow(platform, handle):
    """Start reading a channel's chat in the background. -> ChatCounter (state 'unavailable' if the platform has none)."""
    c = ChatCounter(f"{platform}:{handle}")
    fn = LOOPS.get(platform)
    if not fn or not handle:
        c.state = "unavailable"
        return c

    def run():
        fails = 0
        while not c.stop_flag.is_set():
            try:
                fn(c, handle)
                fails = 0
            except Exception as e:           # noqa: BLE001
                fails += 1
                c.error = str(e)[:200]
                if fails == 1:
                    traceback.print_exc()
                if fails >= 4:
                    c.state = "unavailable"   # watching carries on without chat
                    return
                c.state = "connecting"
                c.stop_flag.wait(min(60, 5 * 2 ** fails))
    threading.Thread(target=run, daemon=True, name=f"chat-{platform}").start()
    return c
