"""Live clipping from feeds you are allowed to use: a recording file that OBS is still writing, a direct stream
address (HLS .m3u8 / RTMP / SRT you own or were given), or OBS streaming straight into ClipForge over RTMP.

How it works
- ffmpeg copies the feed into 30-second pieces in a rolling buffer (the last 10 minutes by default). Older pieces
  are deleted as new ones arrive, and the whole buffer is deleted when the session stops.
- Each new piece is transcribed and scored with the same clip finder used for recordings. When a strong moment is
  found, ClipForge waits until 15 seconds after its peak have been recorded, then cuts from 20 seconds before the
  peak to 15 seconds after, and makes a normal clip (captions, Viral Judge, quality check, Review Queue).
- Only feeds you record yourself, or a creator's feed you have a permission record for, can be used. ClipForge
  never pulls a playback address out of a platform's web page.
"""
import json
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path

import db
import engine

SEG = 30            # seconds per buffer piece
BEFORE, AFTER = 20.0, 15.0
KEEP = 20           # pieces kept (10 minutes)
MIN_GAP = 45.0      # seconds between two live clips
_sessions = {}      # id -> Session
_lock = threading.Lock()


class Session:
    def __init__(self, sid, user_id, kind, source, creator_id, threshold, data_dir):
        self.id, self.user_id, self.kind, self.source = sid, user_id, kind, source
        self.creator_id, self.threshold = creator_id, threshold
        self.dir = Path(data_dir) / "live" / str(sid)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.proc = None
        self.stop_flag = threading.Event()
        self.words = []           # [{"w","s","e"}] in session time (seconds since the feed started)
        self.energy = {"t0": 0.0, "step": 0.5, "db": []}      # loudness per 0.5 s, in session time
        self.times = {}           # piece name -> (start, end) in session time, from ffmpeg's segment list
        self.done_segs = set()
        self.clips = []           # (peak_t, clip_id)
        self.pending = None       # a moment waiting for its 15 s after the peak
        self.state, self.message = "starting", "Connecting to the feed…"

    # ---------------------------------------------------------------- recording
    def input_args(self):
        if self.kind == "file":
            return ["-re", "-i", self.source]                 # read at real speed, like a live feed
        if self.kind == "rtmp_listen":
            return ["-listen", "1", "-i", self.source]
        return ["-i", self.source]

    def start(self):
        cmd = [engine.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *self.input_args(),
               "-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy", "-f", "segment", "-segment_time", str(SEG),
               "-reset_timestamps", "1", "-segment_list", str(self.dir / "pieces.csv"), "-segment_list_type", "csv",
               str(self.dir / "seg_%05d.ts")]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        threading.Thread(target=self.loop, daemon=True).start()

    def segs(self):
        return sorted(self.dir.glob("seg_*.ts"))

    def loop(self):
        try:
            while not self.stop_flag.is_set():
                finished = self.proc.poll() is not None
                self.read_times()
                ready = [p for p in self.segs() if p.name in self.times]      # listed = finished writing
                for p in ready:
                    if p.name not in self.done_segs:
                        self.analyse(p)
                        self.done_segs.add(p.name)
                self.update(state="live" if not finished else "ended",
                            message=f"Listening. {len(self.done_segs)} pieces analysed, {len(self.clips)} clips made.")
                self.cleanup()
                if finished:
                    if self.pending:
                        self.make_clip(*self.pending, force=True)
                    err = (self.proc.stderr.read() or "").strip() if self.proc.stderr else ""
                    if self.proc.returncode not in (0, None) and not self.done_segs:
                        self.update(state="error", message="Couldn't read the feed: " + (err[-200:] or "no data"))
                    else:
                        self.update(state="ended", message=f"Feed ended. {len(self.clips)} clips made.")
                    break
                time.sleep(2)
        except Exception as e:
            traceback.print_exc()
            self.update(state="error", message=f"Live clipping stopped: {e}")
        finally:
            self.shutdown()

    def seg_index(self, p):
        return int(p.stem.split("_")[1])

    def read_times(self):
        try:
            for line in (self.dir / "pieces.csv").read_text().splitlines():
                name, a, b = line.split(",")[:3]
                self.times[name] = (float(a), float(b))
        except (FileNotFoundError, ValueError):
            pass

    def span(self, p):
        return self.times.get(p.name) or (self.seg_index(p) * SEG, (self.seg_index(p) + 1) * SEG)

    def analyse(self, p):
        """Transcribe one finished piece and look for a moment worth clipping."""
        t0, end = self.span(p)
        wav = self.dir / (p.stem + ".wav")
        try:
            engine.extract_audio(p, wav)
            got = engine.audio_energy(wav)["db"]
            i0 = int(round(t0 / 0.5))
            dbs = self.energy["db"]
            if len(dbs) < i0:
                dbs.extend([-60.0] * (i0 - len(dbs)))
            dbs[i0:i0 + len(got)] = got
            st = db.get_settings(self.user_id)
            words, _ = engine.transcribe(wav, st.get("whisper_model") or None, offset=t0)
            self.words += words
        except Exception:
            traceback.print_exc()
        finally:
            wav.unlink(missing_ok=True)
        if self.pending and end >= self.pending[0] + AFTER:
            self.make_clip(*self.pending)
            self.pending = None
        if not self.pending:
            self.pending = self.find_moment(end)

    def find_moment(self, now):
        """The best new moment in the last ~90 s, if it is strong enough. -> (peak_t, cand) or None"""
        import scoring
        win0 = max(0.0, now - 90)
        words = [w for w in self.words if w["s"] >= win0]
        if len(words) < 8:
            return None
        tl = scoring.build_timeline(self.words, self.energy if self.energy["db"] else None, None, t_end=now)
        cands = [c for c in scoring.build_candidates(words, 8, 45, tl) if c["start"] >= win0]
        if not cands:
            return None
        scoring.score_all(cands, 30, None, tl, None)
        best = max(cands, key=lambda c: c["total"])
        peak = best.get("peak_t") or (best["start"] + best["end"]) / 2
        if best["total"] < self.threshold or any(abs(peak - p) < MIN_GAP for p, _ in self.clips):
            return None
        return (float(peak), best)

    def make_clip(self, peak, cand, force=False):
        """Cut [peak-20, peak+15] from the buffer into a project and clip, then render it like any other clip."""
        import pipeline
        a, b = max(0.0, peak - BEFORE), peak + AFTER
        segs = [p for p in self.segs() if p.name in self.done_segs or force]
        have = [p for p in segs if self.span(p)[0] < b and self.span(p)[1] > a]
        if not have:
            return None
        first, last = self.span(have[0])[0], self.span(have[-1])[1]
        lst = self.dir / f"cut_{int(peak)}.txt"
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in have))
        pid = db.x("INSERT INTO projects(user_id, title, source, kind, status, progress, message, created, options, creator_id) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (self.user_id, f"Live clip at {time.strftime('%H:%M')}", self.source[:300], "live",
                                                    "rendering", 0.8, "Making the live clip…", time.time(),
                                                    json.dumps({"target": 30, "captions": True, "cards": True}), self.creator_id))
        pdir = pipeline.project_dir(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        src = pdir / "source.mp4"
        try:
            engine.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-c", "copy", str(src)])
        finally:
            lst.unlink(missing_ok=True)
        words = [{**w, "s": round(w["s"] - first, 2), "e": round(w["e"] - first, 2)} for w in self.words
                 if first <= w["s"] and w["e"] <= last]
        (pdir / "transcript.json").write_text(json.dumps(words))
        dur = engine.probe(src)[2]
        s0, s1 = max(0.0, a - first), min(dur - 0.6, b - first)
        text = " ".join(w["w"] for w in words if s0 <= w["s"] <= s1)
        db.update("projects", pid, src_path=str(src.relative_to(pipeline.DATA)), duration=dur, a0=0, a1=dur)
        pick = {"start": s0, "end": s1, "auto_title": cand.get("auto_title") or "Live moment", "total": cand["total"],
                "subs": cand.get("subs") or {}, "reasons": (cand.get("reasons") or []) + ["Clipped live"],
                "flags": cand.get("flags") or [], "text": text, "peak_t": peak - first,
                "words": [w for w in words if s0 <= w["s"] <= s1]}
        ids = pipeline._create_clips(pid, [pick], {"captions": True, "cards": True, "layout": "auto"}, 0)
        db.update("projects", pid, status="done", progress=1.0, message="Live clip")
        for cid in ids:
            pipeline.submit(pipeline.render_clip_row, cid, prio=0)
            pipeline.submit(pipeline.write_captions, cid, prio=1)
        self.clips.append((peak, ids[0] if ids else None))
        return ids

    def cleanup(self):
        """Keep only the newest pieces (minus any a waiting moment still needs)."""
        segs = self.segs()
        need = (self.pending[0] - BEFORE) if self.pending else None
        for p in segs[:-KEEP]:
            if need is not None and self.span(p)[1] > need:
                continue
            p.unlink(missing_ok=True)

    def update(self, **f):
        db.update("live_sessions", self.id, updated=time.time(), clips=len(self.clips), **f)

    def stop(self):
        self.stop_flag.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def shutdown(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        shutil.rmtree(self.dir, ignore_errors=True)        # the buffer never outlives the session
        with _lock:
            _sessions.pop(self.id, None)
        row = db.q("SELECT state FROM live_sessions WHERE id=?", (self.id,), one=True)
        if row and row["state"] in ("starting", "live"):
            db.update("live_sessions", self.id, state="stopped", message=f"Stopped. {len(self.clips)} clips made.")


def start(user_id, kind, source, creator_id, threshold, data_dir):
    sid = db.x("INSERT INTO live_sessions(user_id, kind, source, creator_id, threshold, state, message, created, updated) "
               "VALUES(?,?,?,?,?,?,?,?,?)", (user_id, kind, source, creator_id, threshold, "starting", "Connecting to the feed…",
                                             time.time(), time.time()))
    s = Session(sid, user_id, kind, source, creator_id, threshold, data_dir)
    with _lock:
        _sessions[sid] = s
    s.start()
    return sid


def stop(sid):
    with _lock:
        s = _sessions.get(sid)
    if s:
        s.stop()
        return True
    return False


def running(sid):
    with _lock:
        return sid in _sessions


def stop_all():
    with _lock:
        ss = list(_sessions.values())
    for s in ss:
        s.stop()


import atexit  # noqa: E402
atexit.register(stop_all)          # never leave an ffmpeg recorder running after ClipForge quits
