"""Watch a creator's live stream and clip the standout moments while it is still live, without saving the stream.

Two parts work together, like two bots:

  The watcher  follows the live stream the way a viewer does. It keeps only the last few minutes in a rolling
               buffer (pieces older than that are deleted as new ones arrive), listens to each 30-second piece, and
               reads the chat. When something stands out (what is said, how loud it gets, chat suddenly flooding
               with "KEKW" and "CLIP IT"), it reports that moment.
  The clipper  takes the reported moment, cuts just that stretch (about 90 seconds around it) out of the buffer and
               sends it through the normal clip finder: the Viral Judge, your clip profiles and campaign rules, the
               quality bar (72), the 20-second minimum, AI hooks, captions and hashtags. Only clips that pass reach
               the Review Queue.

Nothing else is kept: the buffer is deleted when the stream ends, and each cut is deleted once its clip is made
(or turned down). At most 3 clips per stream (Settings > Clip production), as with replays. When a stream was
clipped live, its replay is not clipped again: it only fills in what the live watch missed.
"""
import json
import threading
import time
import traceback
from pathlib import Path

import db
import engine
import live

CHECK_EVERY = 180          # seconds between "is this creator live?" checks while not watching
BUFFER_MIN = 4             # minutes kept in the rolling buffer (default; Settings > Monitoring)
WATCH_BAR = 58             # how strong a moment must look to the watcher before the clipper takes it to the judge
CUT_BEFORE, CUT_AFTER = 50.0, 40.0     # the stretch sent to the clipper around the moment's peak
CUT_GAP = 120.0            # seconds between two moments sent to the clipper
MAX_CUTS = 15              # moments sent to the clipper per stream at most (keeps the Mac cool on long streams)
EXTRA_CUTS = 10            # ...and this many more, only for moments that chat clearly reacts to (long streams use up the first 15)
EXTRA_BOOST = 5.0          # what counts as that: chat_boost points
CHAT_LAG = 6.0             # chat reacts a few seconds after the moment itself
KEEP_CUTS = 2 * 3600       # a cut whose clip is made is kept 2 h (so "Make the video again" still works), then deleted
MAX_WATCHES = 2            # streams watched at once at most (each one is a live video download and speech-to-text)
COVERED = 0.8              # a replay whose stream was watched live for 80% or more isn't clipped again

_checked = {}              # creator id -> last time we looked for a live stream
_paused = set()            # creators you stopped watching: not restarted until they go offline
_lock = threading.Lock()
_start_lock = threading.Lock()
DATA = None


def on(st):
    return str(st.get("live_watch", "1")) != "0"


def _num(st, k, d, lo, hi):
    try:
        return max(lo, min(hi, float(st.get(k) or d)))
    except (TypeError, ValueError):
        return d


def cap_of(st):
    try:
        v = int(float(st.get("max_clips_per_stream") or 3))
    except (TypeError, ValueError):
        v = 3
    return v if v > 0 else 3


# ------------------------------------------------------------------ finding the live feed

def resolve_live(url, max_height=1080):
    """The creator's live feed, read the same way as their replays (yt-dlp). -> (ffmpeg input args, info) or None
    when they aren't live. The stream is read straight into the rolling buffer, never saved whole."""
    import monitor
    url = monitor.clean_url(url)
    if any(h in url for h in ("youtube.com/", "youtu.be/")) and "/watch" not in url and not url.rstrip("/").endswith("/live"):
        url = url.rstrip("/") + "/live"           # a YouTube channel's current live stream
    try:
        info = engine.extract_limited(url, monitor._ydl({"noplaylist": True}), 60) or {}
    except Exception as e:
        low = str(e).lower()
        if any(k in low for k in ("offline", "not live", "not currently live", "is not currently", "isn't live", "not streaming")):
            return None
        raise
    if not (info.get("is_live") or (info.get("live_status") or "") == "is_live"):
        return None
    fmts = [f for f in info.get("formats") or [] if f.get("url") and (f.get("vcodec") or "none") != "none"
            and (f.get("acodec") or "none") != "none"]
    ok = [f for f in fmts if (f.get("height") or 0) <= max_height] or fmts
    f = max(ok, key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0))) if ok else info
    if not f.get("url"):
        return None
    hd = {**(info.get("http_headers") or {}), **(f.get("http_headers") or {})}
    args = []
    if hd:
        args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in hd.items())]
    args += ["-rw_timeout", "30000000", "-i", f["url"]]
    return args, {"title": info.get("title"), "started": info.get("release_timestamp") or info.get("timestamp"),
                  "height": f.get("height"), "id": info.get("id")}


# ------------------------------------------------------------------ the watcher + clipper

class Watch(live.Session):
    """A live session that follows a creator's stream (kind 'creator')."""

    def __init__(self, sid, creator, st, data_dir):
        super().__init__(sid, creator["user_id"], "creator", creator["url"], creator["id"], WATCH_BAR, data_dir)
        self.creator = creator
        self.st = st
        self.threshold = _num(st, "live_watch_bar", WATCH_BAR, 30, 95)
        self.keep = int(max(2, round(_num(st, "live_buffer_min", BUFFER_MIN, 2, 15) * 60 / live.SEG)))
        self.before, self.after = CUT_BEFORE, CUT_AFTER
        self.max_height = int(_num(st, "max_height", 1080, 360, 2160))
        self.cap = cap_of(st)
        import orchestrator
        self.model = orchestrator.config(st)["stage1_model"]     # the quick model: the judge listens again closely
        self.cuts = []            # (peak, project id)
        self.chat = None
        self.info = {}
        self.light = False
        self.reopens = 0
        self.cut_dir = Path(data_dir) / "live" / "cuts"

    # ---- feed
    def input_args(self):
        got = resolve_live(self.source, self.max_height)
        if not got:
            raise RuntimeError("They aren't live right now.")
        args, self.info = got
        import chat
        self.chat = chat.follow(self.creator["platform"], (self.creator.get("handle") or "").lstrip("@"))
        db.update("live_sessions", self.id, stream_started=self.info.get("started"), title=(self.info.get("title") or "")[:200])
        return args

    def next_feed(self):
        """Stream addresses expire and connections drop: reopen while the creator is still live (a few tries)."""
        for wait in (3, 10, 30):
            if self.stop_flag.wait(wait):
                return None
            try:
                got = resolve_live(self.source, self.max_height)
            except Exception:
                traceback.print_exc()
                continue
            if not got:
                return None              # the stream has ended
            self.reopens += 1
            return got[0]
        return None

    # ---- listening (the watcher)
    def transcribe_piece(self, wav, t0, end):
        """Every piece is transcribed with the quick model. On battery, only pieces where chat or the volume jumps."""
        import storage
        self.light = storage.on_battery()
        if self.light and not self._stirring(t0, end):
            return []
        return engine.transcribe(wav, self.model, offset=t0)[0]

    def _stirring(self, t0, end):
        h = self.chat_heat(t0, end)
        if h and h["ratio"] >= 2:
            return True
        dbs = self.energy["db"]
        i0, i1 = int(t0 / 0.5), int(end / 0.5)
        piece, before = dbs[i0:i1], dbs[max(0, i0 - 600):i0]
        if not piece or not before:
            return True
        import statistics
        return max(piece) > statistics.median(before) + 9

    def chat_heat(self, a, b):
        if not self.chat:
            return None
        return self.chat.heat(self.wall0 + a, self.wall0 + b)

    def accepted(self):
        return db.q("SELECT COUNT(*) AS n FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.live_session=?",
                    (self.id,), one=True)["n"]

    def waiting(self):
        return db.q("SELECT COUNT(*) AS n FROM projects WHERE live_session=? AND status NOT IN ('done','error')",
                    (self.id,), one=True)["n"]

    def find_moment(self, now):
        """The strongest new moment in the last ~90 s, from what is said and how loud, lifted by chat; or a chat flood
        on its own. -> (peak, cand) or None."""
        if len(self.cuts) >= MAX_CUTS + EXTRA_CUTS or self.accepted() + self.waiting() >= self.cap:
            return None
        import scoring
        win0 = max(0.0, now - 90)
        best = None
        words = [w for w in self.words if w["s"] >= win0]
        if len(words) >= 8:
            tl = scoring.build_timeline(self.words, self.energy if self.energy["db"] else None, None, t_end=now)
            cands = [c for c in scoring.build_candidates(words, 8, 45, tl) if c["start"] >= win0]
            if cands:
                scoring.score_all(cands, 30, None, tl, None)
                best = max(cands, key=lambda c: c["total"])
        if best:
            peak = float(best.get("peak_t") or (best["start"] + best["end"]) / 2)
            h = self.chat_heat(peak - 5, peak + 5 + CHAT_LAG * 2)
            boost = chat_boost(h)
            best = {**best, "total": round(best["total"] + boost, 1), "chat": h,
                    "reasons": (best.get("reasons") or []) + ([f"Chat went {h['ratio']:.1f}x busier"] if boost else [])}
        if not best or best["total"] < self.threshold:
            at, h = self.chat.peak(self.wall0 + win0, self.wall0 + now) if self.chat else (None, None)
            if h and h["ratio"] >= 3 and h["n"] >= 8 and at - self.wall0 - CHAT_LAG >= win0:
                peak = at - self.wall0 - CHAT_LAG
                best = {"start": peak - 15, "end": peak + 15, "total": self.threshold, "chat": h, "peak_t": peak,
                        "auto_title": "Chat went wild", "reasons": [f"Chat flooded ({h['ratio']:.1f}x the usual)"]}
            else:
                return None
        peak = float(best.get("peak_t") or (best["start"] + best["end"]) / 2)
        if any(abs(peak - p) < CUT_GAP for p, _ in self.cuts):
            return None
        if len(self.cuts) >= MAX_CUTS and chat_boost(best.get("chat")) < EXTRA_BOOST:
            return None
        return (peak, best)

    # ---- cutting (the clipper)
    def make_clip(self, peak, cand, force=False):
        """Cut ~90 s around the moment out of the buffer and send it through the normal clip finder."""
        import monitor
        import pipeline
        import rules
        if self.accepted() >= self.cap:
            return None
        a, b = max(0.0, peak - CUT_BEFORE), peak + CUT_AFTER
        segs = [p for p in self.segs() if p.name in self.done_segs or force]
        have = [p for p in segs if self.span(p)[0] < b and self.span(p)[1] > a]
        if not have:
            return None
        first = self.span(have[0])[0]
        self.cut_dir.mkdir(parents=True, exist_ok=True)
        out = self.cut_dir / f"{self.id}_{len(self.cuts) + 1}_{int(peak)}.mp4"
        lst = self.dir / f"cut_{int(peak)}.txt"
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in have))
        try:
            s0 = max(0.0, a - first)
            engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-ss", f"{s0:.2f}", "-t", f"{b - a:.2f}", "-c", "copy", "-bsf:a", "aac_adtstoasc",
                        "-movflags", "+faststart", str(out)])
        except Exception:
            traceback.print_exc()
            return None
        finally:
            lst.unlink(missing_ok=True)
        h = self.chat_heat(peak - 5, peak + 5 + CHAT_LAG * 2)     # chat has caught up by now (the cut waits 40 s)
        if h and (not cand.get("chat") or h["ratio"] > cand["chat"]["ratio"]):
            cand = {**cand, "chat": h}
        c = db.q("SELECT * FROM creators WHERE id=?", (self.creator_id,), one=True) or self.creator
        ctx = rules.context_for_creator(c)
        opts = rules.project_options(c["user_id"], ctx)
        left = max(0, self.cap - self.accepted())
        opts.update(cap_left=min(1, left), live=True, live_t0=round(first + s0, 2), live_wall0=self.wall0,
                    live_chat=cand.get("chat"))
        who = c.get("name") or c.get("handle") or "Live"
        title = f"{who} live, {time.strftime('%H:%M')}" + (f": {cand['auto_title']}" if cand.get("auto_title") else "")
        with monitor.queue_lock:
            pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, options, created, creator_id, "
                       "campaign_id, profile_id, creator_name, platform, live_session) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (c["user_id"], title[:200], str(out), "url", "queued", 0, "Caught live. Waiting for the judge…",
                        json.dumps(opts), time.time(), c["id"], ctx.get("campaign_id"), ctx.get("profile_id"), who, c["platform"],
                        self.id))
        self.cuts.append((peak, pid))
        self.clips.append((peak, pid))
        pipeline.submit(pipeline.run_project, pid, prio=0)        # ahead of replays: it is happening now
        db.update("live_sessions", self.id, cuts=len(self.cuts))
        return [pid]

    # ---- status
    def on_tick(self):
        db.update("live_sessions", self.id, watched=round(self.last_end(), 1), ended=time.time(), clips=self.accepted())

    def status_text(self):
        mins = int(self.last_end() // 60)
        ch = self.chat
        chat_txt = {"live": "reading chat", "connecting": "connecting to chat", "unavailable": "no chat"}.get(
            ch.state if ch else "unavailable", "")
        n, sent = self.accepted(), len(self.cuts)
        light = ", light mode on battery" if self.light else ""
        return (f"Watching live for {mins} min ({chat_txt}{light}). {sent} moment{'s' if sent != 1 else ''} sent to the judge, "
                f"{n} clip{'s' if n != 1 else ''} made.")

    def end_text(self):
        n = self.accepted()
        return f"Stream ended. {len(self.cuts)} moments checked, {n} clip{'s' if n != 1 else ''} made."

    def shutdown(self):
        if self.chat:
            self.chat.stop()
        try:
            self.on_tick()
        except Exception:
            traceback.print_exc()
        super().shutdown()


def start(creator, st, data_dir=None):
    data_dir = data_dir or DATA
    sid = db.x("INSERT INTO live_sessions(user_id, kind, source, creator_id, threshold, state, message, created, updated) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (creator["user_id"], "creator", creator["url"], creator["id"],
                                             int(_num(st, "live_watch_bar", WATCH_BAR, 30, 95)), "starting",
                                             "Opening the live stream…", time.time(), time.time()))
    s = Watch(sid, creator, st, data_dir)
    with live._lock:
        live._sessions[sid] = s
    s.start()
    return sid


def stop_by_you(sid):
    """You pressed Stop on a watch: it stays stopped for the rest of this stream."""
    with live._lock:
        s = live._sessions.get(sid)
    if isinstance(s, Watch):
        _paused.add(s.creator_id)


def watching(creator_id):
    with live._lock:
        return next((s for s in live._sessions.values() if isinstance(s, Watch) and s.creator_id == creator_id), None)


def ensure(creator, st=None, force=False):
    """Start watching this creator if they are live and nobody is watching yet. Cheap to call often.
    -> session id if a watch is running (or just started), else None."""
    st = st or db.get_settings(creator["user_id"])
    if not on(st) or creator.get("status") != "active" or not creator.get("auto", 1):
        return None
    import campaigns
    import monitor
    if campaigns.title_words(creator.get("campaign_id"), creator["user_id"]):
        return None                              # only some videos count: the replay is clipped if its title fits
    mine = monitor.person_ids(creator["id"])     # live on Kick and Twitch at once: one of them is watched
    w = next(filter(None, map(watching, mine)), None)
    if w:
        return w.id
    with _lock:
        if not force and time.time() - _checked.get(creator["id"], 0) < CHECK_EVERY:
            return None
        _checked[creator["id"]] = time.time()
    try:
        is_live = bool(resolve_live(creator["url"], int(_num(st, "max_height", 1080, 360, 2160))))
    except Exception:
        traceback.print_exc()
        return None
    if creator["id"] in _paused:
        if not is_live:
            _paused.discard(creator["id"])       # next stream is watched again
        return None
    if not is_live:
        return None
    with live._lock:
        busy = sum(1 for x in live._sessions.values() if isinstance(x, Watch))
    if busy >= (1 if creator.get("found_by") == "rising" else MAX_WATCHES):     # a trending pick never takes the last place
        return None                              # their replay is clipped afterwards instead
    with _start_lock:                            # two channels of one streamer checked at the same moment
        w = next(filter(None, map(watching, mine)), None)
        return w.id if w else start(creator, st)


_polling = threading.Lock()


def poll():
    """Called every minute by the monitor: look for creators who just went live (every 3 min each) so watching starts
    within a few minutes of them going live, not at the next regular check."""
    if not _polling.acquire(blocking=False):
        return
    try:
        for c in db.q("SELECT * FROM creators WHERE status='active' AND auto=1"):
            try:
                ensure(c)
            except Exception:
                traceback.print_exc()
        tidy_cuts()
    finally:
        _polling.release()


def chat_boost(h):
    """Points added to a moment's score when chat lit up around it (0 to 15)."""
    if not h:
        return 0.0
    r = h["ratio"]
    if r < 1.5:
        return 0.0
    return round(min(15.0, (r - 1.5) * 4 + h["hype"] * 5), 1)


KEEP_UNDECIDED = 8 * 86400      # (a clip gets a week to be posted, see autopost.FRESH) the most a cut is kept for a clip still waiting in the Review Queue


def _undecided(pid):
    return db.q("SELECT 1 FROM clips WHERE project_id=? AND decision IS NULL AND auto_posted IS NULL AND let_go IS NULL "
                "AND cleared IS NULL AND status IN ('ready','queued','rendering') LIMIT 1", (pid,), one=True) is not None


def tidy_cuts(data_dir=None):
    """Clear up after the clipper. A moment the judge turned down leaves nothing behind (no project, no cut); a cut that
    became a clip is kept 2 hours (so "Make the video again" works), then deleted, unless the AI may still have to render
    the clip again with a new hook (triage.py). The clip itself stays."""
    import pipeline
    for p in db.q("SELECT id, source FROM projects WHERE live_session IS NOT NULL AND status IN ('done','error') AND "
                  "NOT EXISTS (SELECT 1 FROM clips c WHERE c.project_id=projects.id)"):
        pipeline._discard(p["id"])
        Path(p["source"]).unlink(missing_ok=True)
    d = Path(data_dir or DATA or ".") / "live" / "cuts"
    if not d.exists():
        return
    for f in d.glob("*.mp4"):
        age = time.time() - f.stat().st_mtime
        p = db.q("SELECT id, status FROM projects WHERE source=?", (str(f),), one=True)
        if (p is None and age > 600) or (p and p["status"] in ("done", "error") and age > KEEP_CUTS and not (age < KEEP_UNDECIDED and _undecided(p["id"]))):
            f.unlink(missing_ok=True)


# ------------------------------------------------------------------ the replay afterwards

def replay_plan(stream, st):
    """How a finished stream's replay should be treated when it was (partly) clipped live.
    -> None (not watched live: clip the replay as usual) or {"skip", "cap_left", "skip_ranges", "clips", "covered"}."""
    st0, dur = stream.get("started"), stream.get("duration") or 0
    if not st0 or not dur:
        return None
    st1 = st0 + dur
    import monitor
    ids = monitor.person_ids(stream["creator_id"])       # also when it was watched on another of their channels
    rows = db.q(f"SELECT * FROM live_sessions WHERE creator_id IN ({','.join('?' * len(ids))}) AND kind='creator'", ids)
    hit = []
    for r in rows:
        w0 = r["created"]
        w1 = max(r.get("ended") or 0, r["updated"] or 0, w0)
        ov = max(0.0, min(w1, st1) - max(w0, st0))
        if ov > 0:
            hit.append((r, ov))
    if not hit:
        return None
    covered = min(1.0, sum(ov for _, ov in hit) / dur)
    clips, ranges = 0, []
    for r, _ in hit:
        for c in db.q("SELECT c.t0, c.t1, p.options FROM clips c JOIN projects p ON p.id=c.project_id WHERE p.live_session=?",
                      (r["id"],)):
            clips += 1
            o = json.loads(c["options"] or "{}")
            w = (o.get("live_wall0") or r["created"]) + (o.get("live_t0") or 0)
            ranges.append([round(w + c["t0"] - st0 - 20, 1), round(w + c["t1"] - st0 + 20, 1)])
    left = max(0, cap_of(st) - clips)
    return {"skip": covered >= COVERED or left == 0, "cap_left": left, "skip_ranges": ranges, "clips": clips,
            "covered": round(covered, 2)}


def init(data_dir):
    global DATA
    DATA = Path(data_dir)
    (DATA / "live" / "cuts").mkdir(parents=True, exist_ok=True)
