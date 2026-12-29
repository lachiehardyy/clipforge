"""Animated captions: words that pop in as they are said, light up and bounce, drawn with Remotion (captionfx/).

This file decides what is shown and when: which words make a line, when it comes and goes, its look. Remotion draws it on
a transparent strip, and ffmpeg lays the strip over the clip in the same pass that makes the clip.
Only the moments where something moves are drawn; the rest repeat the last picture, so a clip takes far less work than
30 pictures a second. When it can't draw, engine.render_clip burns the plain captions in as before.
"""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import captionkit

HERE = Path(__file__).resolve().parent
BROWSER = os.environ.get("CLIPFORGE_CAPTION_BROWSER") or None      # tests; otherwise the one Remotion fetched
FPS = 30
MOVE = 0.36            # seconds a word keeps moving after it appears
LEAD = 0.03            # a word shows this much before it is heard: eyes are quicker to notice "late" than "early"
HOLD = 0.35            # a line stays up this long after its last word...
BRIDGE = 0.6           # ...or until the next line, when that comes this soon (no blinking between lines)
BREAK = 0.45           # a pause this long inside a line starts a new line

# em: the font's size in CSS that comes out as big as the same style in the plain captions (libass counts line height)
# reveal: "word" = words pop in one by one as they are said; "line" = the line rises in, the word being said jumps
LOOKS = {
    "punch":    {"em": 0.665, "reveal": "word", "from": 0.55, "damping": 11, "stiffness": 210, "activePop": 0, "lift": 0,
                 "gap": 0.32, "tilt": 3.0},
    "emphasis": {"em": 0.87, "reveal": "word", "from": 0.5, "damping": 10, "stiffness": 200, "activePop": 0, "lift": 0,
                 "gap": 0.32, "tilt": 3.0},
    "bold":     {"em": 0.87, "reveal": "line", "damping": 12, "stiffness": 230, "activePop": 0.12, "lift": 0.05, "gap": 0.28},
    "gaming":   {"em": 0.87, "reveal": "line", "damping": 10, "stiffness": 230, "activePop": 0.16, "lift": 0.07, "gap": 0.28},
    "clean":    {"em": 0.67, "reveal": "line", "damping": 16, "stiffness": 190, "activePop": 0.05, "lift": 0.02, "gap": 0.27},
    "minimal":  {"em": 0.87, "reveal": "line", "damping": 20, "stiffness": 200, "activePop": 0, "lift": 0, "gap": 0.27},
}
_LEFT = set("a an the to of in on at for with and but or if my your his her our their this that i i'm it's he's she's is are "
            "was so".split())          # words that belong to the next one: a line doesn't end on them


def css_colour(ass):
    """"&HBBGGRR&" -> "#RRGGBB"."""
    m = re.fullmatch(r"&H([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})&?", ass or "")
    return f"#{m[3]}{m[2]}{m[1]}".upper() if m else None


def _shown(word, upper):
    """A word the way a person types it on a clip: no full stops or commas, but ? ! and ... stay."""
    t = re.sub(r"[{}\\]", "", str(word or "")).strip()
    if not re.search(r"\.{2,}$|…$", t):
        t = re.sub(r"(?<=[^\s.,;:])[.,;:]+(?=[\"'”’)]?$)", "", t)
    return t.upper() if upper else t


def group(items, most, speaker=lambda k: 0):
    """[(index, word, tag)] -> lines of up to `most` words, broken where a person would break them: at the end of a
    sentence, at a pause, when someone else talks, and not right after "the" or "my"."""
    lines, cur = [], []

    def end():
        if cur:
            lines.append(list(cur))
            cur.clear()

    for n, (k, w, tag) in enumerate(items):
        if cur:
            pk, pw, ptag = cur[-1]
            if tag or ptag or speaker(pk) != speaker(k) or w["s"] - pw["e"] > BREAK:
                end()
        cur.append((k, w, tag))
        if tag or re.search(r"[.?!,;:…][\"'”’)]?$", str(w["w"])):
            end()
        elif len(cur) >= most:
            bare = re.sub(r"[^\w']", "", str(w["w"])).lower()
            nxt = items[n + 1] if n + 1 < len(items) else None
            room = len(cur) == most and most > 1 and sum(len(str(x[1]["w"])) for x in cur) <= 7
            if not (bare in _LEFT and nxt and not nxt[2] and room and nxt[1]["s"] - w["e"] <= BREAK
                    and speaker(nxt[0]) == speaker(k)):
                end()
    end()
    return lines


def plan(words, start, length, style, sty, tags=False):
    """The lines for a clip that begins at `start` (in the words' seconds) and lasts `length`:
    [{"s", "e", "words": [{"t", "s", "color", "size", "tilt"}]}], in the clip's seconds."""
    import editstyle
    import engine
    items = []
    for k, w in enumerate(words):
        tag = editstyle.tag_for(w.get("w", ""))
        if tag is None and re.match(r"^\s*[\[(].*[\])]\s*$", str(w.get("w", ""))):
            continue
        if (tag is not None and not tags) or not _shown(w.get("w"), False):
            continue
        items.append((k, w, tag))
    two = any("sp" in w for w in words)
    emph_col, emph_size = (sty["emph"] if "emph" in sty else engine.EMPH_DEFAULT) or (None, 100)
    out, tilts = [], 0
    for ln in group(items, sty["chunk"], lambda k: int(words[k].get("sp") or 0)):
        ws = []
        for k, w, tag in ln:
            x = {"t": tag or _shown(w["w"], sty["upper"]), "s": round(max(0.0, w["s"] - start - LEAD), 3)}
            if two:
                x["color"] = css_colour(engine.SPEAKER_COLOURS[min(int(w.get("sp") or 0), 1)])
            if emph_col and (tag or w.get("em")):
                x.update(color=css_colour(emph_col), size=max(emph_size, 100) / 100)
                if LOOKS[style].get("tilt"):
                    x["tilt"] = LOOKS[style]["tilt"] * (-1 if tilts % 2 == 0 else 1)
                    tilts += 1
            ws.append(x)
        for a, b in zip(ws, ws[1:]):
            b["s"] = max(b["s"], a["s"])
        out.append({"s": ws[0]["s"], "e": round(ln[-1][1]["e"] - start + HOLD, 3), "words": ws})
    for a, b in zip(out, out[1:]):
        b["s"] = max(b["s"], round(a["s"] + 0.05, 3))
        a["e"] = b["s"] if b["s"] - a["e"] < BRIDGE - HOLD else a["e"]
    return [ln for ln in out if ln["s"] < length and ln["e"] > ln["s"]]


def moments(lines, length):
    """Which pictures to draw. -> (times, use): times[i] is the moment picture i shows, use[n] is the picture for
    frame n of the clip (None = nothing on screen)."""
    times, use, seen = [], [], {}
    k = 0
    for n in range(max(1, int(round(length * FPS)))):
        t = n / FPS
        while k < len(lines) and t >= lines[k]["e"]:
            k += 1
        if k >= len(lines) or t < lines[k]["s"]:
            use.append(None)
            continue
        last = max([w["s"] for w in lines[k]["words"] if w["s"] <= t] + [lines[k]["s"]])
        key = ("move", n) if t - last < MOVE else ("still", k, last)
        if key not in seen:
            seen[key] = len(times)
            times.append(round(t, 4))
        use.append(seen[key])
    return times, use


def look(style, sty, fs):
    x = LOOKS[style]
    import engine
    size = fs * x["em"]
    outline = max(2, fs // sty["outline"])
    return {**{k: v for k, v in x.items() if k not in ("em", "tilt")}, "font": engine.caption_font(style), "size": round(size, 1),
            "weight": 400 if sty.get("font") else 700, "spacing": round(sty.get("spacing", 0) / max(size, 1), 4),
            "stroke": outline * 2, "shadow": sty["shadow"] * 2, "hi": css_colour(sty.get("hi"))}


def workers():
    """How many pictures are drawn at once: each one more takes memory."""
    try:
        import storage
        return 2 if storage.small_mac() or storage.on_battery() else 4
    except Exception:
        return 2


def draw(props, out, timeout=240, cancel=None):
    import engine
    with tempfile.TemporaryDirectory() as td:
        job = Path(td) / "job.json"
        job.write_text(json.dumps({"props": props, "out": str(out), "serve": str(HERE / "captionfx" / "dist"),
                                   "concurrency": workers(), "browser": BROWSER}), encoding="utf-8")
        log = Path(td) / "log.txt"
        with open(log, "w") as lf:
            p = subprocess.Popen([str(captionkit.node()), str(HERE / "captionfx" / "render.mjs"), str(job)], stdout=lf, stderr=lf,
                                 env=captionkit.motion_env(), cwd=str(captionkit.home("motion")), start_new_session=True)
            t0 = time.time()
            try:
                while p.poll() is None:
                    if cancel and cancel():
                        raise engine.Cancelled()
                    if time.time() - t0 > timeout:
                        raise RuntimeError("drawing took too long")
                    time.sleep(0.1)
            finally:
                if p.poll() is None:          # its browser too
                    import signal
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
        if p.returncode != 0:
            raise RuntimeError(log.read_text(errors="replace").strip()[-400:] or f"exit {p.returncode}")
    pics = sorted(Path(out).glob("element-*.png"))
    if len(pics) != len(props["times"]):
        raise RuntimeError(f"{len(pics)} of {len(props['times'])} pictures were drawn")
    return pics


def render(words, start, length, dest, style, width, height, margin_v, fs, tags=False, cancel=None):
    """Draw a clip's captions. -> {"pattern", "y", "drawn", "frames", "seconds"} for ffmpeg, or None if there's nothing to
    show. Raises when it can't be drawn."""
    from PIL import Image

    import engine
    style = style if style in LOOKS else "bold"
    sty = engine.CAPTION_STYLES[style]
    t0 = time.time()
    lines = plan(words, start, length, style, sty, tags)
    if not lines:
        return None
    times, use = moments(lines, length)
    band = int(fs * 2.2) // 2 * 2
    y = int(height - margin_v - fs * 0.5 - band / 2)         # its middle is where the plain captions have theirs
    y = max(0, min(height - band, y))
    dest = Path(dest)
    raw, seq = dest / "raw", dest / "seq"
    raw.mkdir(parents=True)
    seq.mkdir()
    pics = draw({"width": width, "height": band, "times": times, "lines": lines, "look": look(style, sty, fs)}, raw, cancel=cancel)
    blank = dest / "blank.png"
    Image.new("RGBA", (width, band), (0, 0, 0, 0)).save(blank)
    for n, i in enumerate(use):
        os.symlink(blank if i is None else pics[i], seq / f"{n:05d}.png")
    return {"pattern": str(seq / "%05d.png"), "fps": FPS, "y": y, "drawn": len(times), "frames": len(use), "seconds": round(time.time() - t0, 1)}


def self_test():
    """One picture, to know that drawing works here before a clip depends on it."""
    import engine
    with tempfile.TemporaryDirectory() as td:
        words = [{"w": "ready!", "s": 0.0, "e": 0.4}]
        r = render(words, 0.0, 0.2, Path(td) / "t", "punch", engine.OUT_W, engine.OUT_H, 600, 140)
        if not r:
            raise RuntimeError("nothing was drawn")
