"""Auto framing: look at a few frames of a clip and pick how to fit it into 9:16.

  follow face (crop)  one person, or a few people standing together, filmed by a camera (IRL, vlog, podcast).
  split screen        a face camera box laid over gameplay, a trading chart, a desktop or a video being reacted to:
                      the content goes on top and the face camera box below.
                      Also people talking who are too far apart to fit in one 9:16 crop: one person in each half.
  blur fill           no clear face (gameplay with no face cam, a screen, a wide shot, faces too small to follow).

The face camera box is found from the picture itself: a stream overlay is a rectangle with hard straight edges that
holds the face, and it sits in the same place in every frame. A face in a room is not boxed in like that, so a
person filmed in a room or outdoors is never split just because their face is mid-sized."""
import statistics
from pathlib import Path

WORK_W = 960            # frames are looked at this wide
EDGE_STEP = 12          # brightness jump between neighbouring pixels that counts as an edge
LINE_COVER = 0.72       # share of a box side that has to be a clean edge
SIDE_COVER = 0.5        # ... for the second clean side
WEAK_COVER = 0.3        # ... for any other side
PEN_D, PEN_K = 6, 0.6     # texture check: how far beside a line to look, and how much edginess there counts against it
MIN_FACE = 0.03         # faces narrower than this (share of frame width) are ignored
FOLLOW_MIN_FACE = 0.045 # smallest face worth following with a crop; below it the shot is "wide" -> blur fill
SCREEN_KEEP = 0.8     # charts, desktops and chess streams: anything on them can matter
BOARD_KEEP = 0.72
BOARD_LINES = 8
CORNER_FACE = 0.09      # a face cam's face in the corner of a game is no wider than this
CROP_W = 9 / 16 / (16 / 9)   # a 9:16 crop of a 16:9 frame is this share of the width (0.316)

_det = {}
MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"   # YuNet (MIT licence)
FACE_SCORE = 0.78       # YuNet confidence needed to count as a face


def _haar():
    import cv2
    if "haar" not in _det:
        c = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        _det["haar"] = None if c.empty() else c
    return _det["haar"]


def _yunet(w, h):
    """The YuNet face finder (sees faces turned to the side, in goggles, small and in the dark, which the old
    detector missed). None if this OpenCV can't run it; the old detector is used then."""
    import cv2
    if "yunet" not in _det:
        try:
            _det["yunet"] = cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), FACE_SCORE, 0.3, 5000) \
                if MODEL.exists() else None
        except Exception as e:
            print(f"[clipforge] Better face finder unavailable ({e}); using the basic one.")
            _det["yunet"] = None
    d = _det["yunet"]
    if d is not None:
        d.setInputSize((w, h))
    return d


def faces_in(bgr, gray):
    """All faces in a frame, biggest first, as fractions of the frame: [(cx, cy, w, h), ...]."""
    H, W = gray.shape
    out = []
    yn = _yunet(W, H)
    if yn is not None:
        try:
            _, found = yn.detect(bgr)
            for f in (found if found is not None else []):
                x, y, w, h = (float(v) for v in f[:4])
                out.append(((x + w / 2) / W, (y + h / 2) / H, w / W, h / H))
        except Exception:
            yn = None
    # the old detector as well: it is better at very small, front-on faces (a face cam in a corner)
    det = _haar()
    if det is not None:
        for x, y, w, h in det.detectMultiScale(gray, 1.1, 6, minSize=(max(W // 45, 16),) * 2):
            f = ((x + w / 2) / W, (y + h / 2) / H, w / W, h / H)
            if not any(abs(f[0] - g[0]) < max(f[2], g[2]) / 2 and abs(f[1] - g[1]) < max(f[3], g[3]) / 2 for g in out):
                out.append(f)
    out = [f for f in out if f[2] >= MIN_FACE]
    return sorted(out, key=lambda f: -f[2])


def _edge_maps(gray):
    import cv2
    import numpy as np
    g = cv2.blur(gray, (3, 3)).astype(np.int16)      # takes out camera noise so a faint border still shows
    gx = np.zeros(g.shape, dtype=bool)
    gy = np.zeros(g.shape, dtype=bool)
    # a step between column x-1 and x+1 (2 px apart, so a soft 1 px border still counts)
    gx[:, 1:-1] = np.abs(g[:, 2:] - g[:, :-2]) > EDGE_STEP
    gy[1:-1, :] = np.abs(g[2:, :] - g[:-2, :]) > EDGE_STEP
    return gx, gy


def _col_cover(gx, x, y0, y1):
    """Share of the column segment that is a clean edge, minus how edgy the picture is just beside it: a border is
    one line with calm picture next to it, while texture (a knitted jumper, leaves, a crowd) is edgy everywhere."""
    c = _col_raw(gx, x, y0, y1)
    if c <= 0:
        return 0.0
    return c - PEN_K * max(_col_raw(gx, x - PEN_D, y0, y1), _col_raw(gx, x + PEN_D, y0, y1))


def _row_cover(gy, y, x0, x1):
    c = _row_raw(gy, y, x0, x1)
    if c <= 0:
        return 0.0
    return c - PEN_K * max(_row_raw(gy, y - PEN_D, x0, x1), _row_raw(gy, y + PEN_D, x0, x1))


def _col_raw(gx, x, y0, y1):
    x = int(x)
    if x <= 0 or x >= gx.shape[1] - 1 or y1 - y0 < 4:
        return 0.0
    # allow the line to wander by one pixel (scaling blurs it)
    return float((gx[y0:y1, max(0, x - 1):x + 2].any(axis=1)).mean())


def _row_raw(gy, y, x0, x1):
    y = int(y)
    if y <= 0 or y >= gy.shape[0] - 1 or x1 - x0 < 4:
        return 0.0
    return float((gy[max(0, y - 1):y + 2, x0:x1].any(axis=0)).mean())


def _candidates(cover, start, stop, step, need, keep=6):
    """Positions from start towards stop (exclusive) whose line cover is at least need: the keep strongest lines,
    each a local peak (a thick edge counts once)."""
    found = []
    p = start
    while (p - stop) * step < 0:
        c = cover(p)
        if c >= need:
            if found and abs(found[-1][1] - p) <= 2:
                if c > found[-1][0]:
                    found[-1] = (c, p)
            else:
                found.append((c, p))
        p += step
    return [p for _, p in sorted(found, reverse=True)[:keep]]


def find_cam_box(gray, face, edges=None):
    """The rectangle (x0, y0, x1, y1 as fractions) of a face camera overlay around face, or None.
    Each side must be a clean straight edge or the frame's own edge, with at least one real vertical and one real
    horizontal edge, and the box must be small next to the frame but roomy next to the face."""
    H, W = gray.shape
    gx, gy = edges if edges is not None else _edge_maps(gray)
    cx, cy, fw, fh = face[0] * W, face[1] * H, face[2] * W, face[3] * H
    fx0, fx1, fy0, fy1 = cx - fw / 2, cx + fw / 2, cy - fh / 2, cy + fh / 2
    reach_x, reach_y = 5.5 * fw, 4.5 * fh
    ry0, ry1 = int(max(0, cy - 1.1 * fh)), int(min(H, cy + 1.1 * fh))      # probe band beside the face
    rx0, rx1 = int(max(0, cx - 1.1 * fw)), int(min(W, cx + 1.1 * fw))      # probe band above / below the face

    lefts = _candidates(lambda x: _col_cover(gx, x, ry0, ry1), int(fx0 - fw * 0.25), int(max(0, fx0 - reach_x)), -1, WEAK_COVER)
    rights = _candidates(lambda x: _col_cover(gx, x, ry0, ry1), int(fx1 + fw * 0.25), int(min(W, fx1 + reach_x)), 1, WEAK_COVER)
    tops = _candidates(lambda y: _row_cover(gy, y, rx0, rx1), int(fy0 - fh * 0.35), int(max(0, fy0 - reach_y)), -1, SIDE_COVER)
    bots = _candidates(lambda y: _row_cover(gy, y, rx0, rx1), int(fy1 + fh * 0.35), int(min(H, fy1 + reach_y)), 1, SIDE_COVER)
    # the frame's own edge closes a side when the box is in a corner or against an edge
    if fx0 - reach_x <= 2:
        lefts.append(0)
    if fx1 + reach_x >= W - 2:
        rights.append(W - 1)
    if fy0 - reach_y <= 2:
        tops.append(0)
    if fy1 + reach_y >= H - 2:
        bots.append(H - 1)

    best = None
    for x0 in lefts:
        for x1 in rights:
            for y0 in tops:
                for y1 in bots:
                    bw, bh = x1 - x0, y1 - y0
                    if bw * bh > 0.36 * W * H or bw < 1.6 * fw or bh < 1.6 * fh:
                        continue
                    if bw > 0.6 * W or bh > 0.75 * H:
                        continue
                    real = {"l": x0 > 2, "r": x1 < W - 3, "t": y0 > 2, "b": y1 < H - 3}
                    if not ((real["l"] or real["r"]) and (real["t"] or real["b"])):
                        continue
                    # the box's real sides must be clean straight edges along their length. A face cam border can
                    # fade where a dark room meets a dark page, so one vertical and one horizontal side must be
                    # clean and the rest must at least show
                    m = 2
                    vc = [_col_cover(gx, x, y0 + m, y1 - m) for x, r in ((x0, real["l"]), (x1, real["r"])) if r]
                    hc = [_row_cover(gy, y, x0 + m, x1 - m) for y, r in ((y0, real["t"]), (y1, real["b"])) if r]
                    ok = max(vc) >= LINE_COVER and max(hc) >= SIDE_COVER and min(vc + hc) >= WEAK_COVER
                    if ok:
                        # sides against the frame's own edge count as fairly clean: face cams usually sit in a corner
                        # and a bigger box wins over a smaller one inside it (a chair or shelf inside the camera picture)
                        score = (sum(vc + hc) + 0.9 * (4 - len(vc + hc))) / 4 + 0.25 * bw * bh / (0.36 * W * H)
                        if not best or score > best[0]:
                            best = (score, (x0 / W, y0 / H, x1 / W, y1 / H))
    return best[1] if best else None


def look(frame_bgr):
    """What is in one frame: its faces and, for each of the two biggest, a face camera box if it has one."""
    import cv2
    h, w = frame_bgr.shape[:2]
    scale = WORK_W / w if w > WORK_W else 1.0
    if scale != 1.0:
        frame_bgr = cv2.resize(frame_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    faces = faces_in(frame_bgr, gray)
    edges = _edge_maps(gray)
    boxes = []
    for f in faces[:6]:      # the streamer's own camera can be the smallest face on screen (reacting to a crowd)
        b = find_cam_box(gray, f, edges)
        if b:
            boxes.append((f, b))
    return {"faces": faces, "boxes": boxes, "lines": screen_lines(gray, edges)}


def screen_lines(gray, edges=None):
    """How many dead-straight lines run across most of the picture (browser bars, taskbars, chart grids, panel
    edges). A screen capture has several; a camera filming a room or the street has almost none."""
    H, W = gray.shape
    gx, gy = edges if edges is not None else _edge_maps(gray)
    import numpy as np
    gy3 = gy.copy()
    gy3[1:-1] |= gy[:-2] | gy[2:]          # a line may wander by a pixel
    gx3 = gx.copy()
    gx3[:, 1:-1] |= gx[:, :-2] | gx[:, 2:]
    rows = np.flatnonzero(gy3.mean(axis=1) >= 0.6)
    cols = np.flatnonzero(gx3.mean(axis=0) >= 0.6)
    count = 0
    for v in (rows, cols):
        count += sum(1 for i, p in enumerate(v) if i == 0 or p - v[i - 1] > 3)
    return count


def _median_box(boxes):
    return tuple(statistics.median(b[i] for b in boxes) for i in range(4))


def _close(a, b, tol=0.04):
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def _steady_small_face(looks, share=0.4):
    """The face cam among the small faces: one that stays in the same spot through the clip but is a live person
    (it moves a little; a face in a still photo or a poster doesn't move at all), and, of those, the one closest to
    an edge of the picture, where face cams sit. Returns (median face, frames) or None."""
    small = [(i, f) for i, l in enumerate(looks) for f in l["faces"] if f[2] <= 0.15]
    need = max(2, share * len(looks))
    found = []
    for _, ref in small:
        hits = {}
        for i, f in small:
            if i not in hits and abs(f[0] - ref[0]) <= 0.03 and abs(f[1] - ref[1]) <= 0.04:
                hits[i] = f
        if len(hits) < need:
            continue
        xs = [f[0] for f in hits.values()]
        ys = [f[1] for f in hits.values()]
        if max(max(xs) - min(xs), max(ys) - min(ys)) < 0.002:
            continue                       # frozen: a photo or a poster, not someone on camera
        face = tuple(statistics.median(f[k] for f in hits.values()) for k in range(4))
        edge = min(face[0], 1 - face[0], face[1], 1 - face[1])
        found.append((edge, -len(hits), face, len(hits)))
    if not found:
        return None
    _, _, face, n = min(found)
    return face, n


def _in_corner(face):
    return min(face[0], 1 - face[0]) <= 0.2 and min(face[1], 1 - face[1]) <= 0.3


def _steady_any_face(looks):
    """Like _steady_small_face, for any size of face (split screen picked by hand on a talking head)."""
    faces = [(i, f) for i, l in enumerate(looks) for f in l["faces"]]
    best = None
    for _, ref in faces:
        hits = {}
        for i, f in faces:
            if i not in hits and abs(f[0] - ref[0]) <= 0.06 and abs(f[1] - ref[1]) <= 0.08:
                hits[i] = f
        if not best or len(hits) > best[1]:
            best = (tuple(statistics.median(f[k] for f in hits.values()) for k in range(4)), len(hits))
    return best


def keep_width(looks, hint=None):
    """The share of a screen's width that has to stay in view (engine._split_content); 0 = zoom in until it fills its half.
    A chess site or spreadsheet nobody named has far more straight lines (13 on Jynxzi's board) than a game (4 or 5)."""
    if hint == "desk":
        return SCREEN_KEEP
    return BOARD_KEEP if looks and statistics.median(l.get("lines", 0) for l in looks) >= BOARD_LINES else 0


def decide(looks, hint=None):
    """Pick the framing from per-frame looks. hint: "screen" (gaming, reactions), "desk" (trading, chess, desktop), "camera" (IRL,
    vlog, podcast) or None. Returns (layout, detail, why):
      ("split", {"kind": "cam", "face": (cx, cy, w, h), "box": (x0, y0, x1, y1)}, why)   content on top, face cam below
      ("split", {"kind": "duo", "a": face, "b": face}, why)                              one person in each half
      ("crop", {"cx": cx, "track": [(t, cx), ...]}, why)                                  follow the face
      ("blur", None, why)                                                                 whole frame over blur"""
    keep, hint = keep_width(looks, hint), "screen" if hint == "desk" else hint
    n = len(looks)
    if not n:
        return "blur", None, "no frames"
    with_face = [l for l in looks if l["faces"]]

    lines = statistics.median(l.get("lines", 0) for l in looks)

    # 1. a face camera box: the same box in at least 40% of the frames that show a face (and at least 2 frames)
    boxed = [b for l in looks for b in l["boxes"]]
    if boxed:
        # the box that turns up most often (each frame counted once)
        best = []
        for _, ref in boxed:
            agree = {}
            for i, l in enumerate(looks):
                for f, b in l["boxes"]:
                    if _close(b, ref) and i not in agree:
                        agree[i] = (f, b)
            if len(agree) > len(best):
                best = list(agree.values())
        same = best
        need = max(2, 0.4 * len(with_face)) if hint != "screen" else 2
        box = _median_box([b for _, b in same])
        face = tuple(statistics.median(f[i] for f, _ in same) for i in range(4))
        # a box around something else (a figure on a chess board, clip 306) while the streamer sits in another place
        spot = _steady_any_face(looks)
        elsewhere = spot and spot[1] > 2 * len(same) and (abs(spot[0][0] - face[0]) > 0.1 or abs(spot[0][1] - face[1]) > 0.15)
        if len(same) >= need and not elsewhere:
            return "split", {"kind": "cam", "face": face, "box": box, "keep": keep}, f"face camera box in {len(same)}/{n} frames"

    # 2. a screen (browser, desktop, chart, game) with a small face that stays put: a face cam whose border
    # didn't show clearly. The box is then guessed around the face.
    screen = lines >= 3 or (hint == "screen" and lines >= 2)
    if screen:
        spot = _steady_small_face(looks)
        if spot:
            return "split", {"kind": "cam", "face": spot[0], "box": None, "keep": keep}, f"screen with a face cam ({spot[1]}/{n} frames)"
        return "blur", None, "screen with no face cam"
    # a full-screen game has no straight lines, and its colours can hide the camera's border. A small live face that
    # stays in a corner of a game is still the face cam (it may be covered for part of the clip, by a sniper scope say).
    if hint == "screen":
        spot = _steady_small_face(looks, 0.3)
        if spot and spot[1] >= 3 and spot[0][2] <= CORNER_FACE and _in_corner(spot[0]):
            return "split", {"kind": "cam", "face": spot[0], "box": None, "keep": keep}, f"game with a face cam in the corner ({spot[1]}/{n} frames)"

    if len(with_face) < max(2, 0.35 * n):
        return "blur", None, f"no clear face ({len(with_face)}/{n} frames)"

    # 3. people on camera. Faces are followed from frame to frame; a "person" is one that is in at least half the
    # frames and close in size to the biggest (not a passer-by far behind). A face that never moves at all is a
    # poster, a statue or a figure on a shelf, not a person.
    people = [p for p in _people(looks) if p["frames"] >= max(2, 0.5 * n) and p["moved"] >= 0.004]
    if people:
        big = max(p["face"][2] for p in people)
        people = [p for p in people if p["face"][2] >= 0.6 * big]
    if len(people) >= 2:
        a, b = sorted(sorted(people, key=lambda p: -p["face"][2])[:2], key=lambda p: p["face"][0])
        span = (b["face"][0] + b["face"][2] / 2) - (a["face"][0] - a["face"][2] / 2)
        if span > CROP_W * 1.15 and min(a["face"][2], b["face"][2]) >= FOLLOW_MIN_FACE * 0.8:
            return "split", {"kind": "duo", "a": a["face"], "b": b["face"]}, \
                f"two people {span:.2f} of the frame apart"
        if max(a["face"][2], b["face"][2]) >= FOLLOW_MIN_FACE:
            return "crop", {"cx": (a["face"][0] + b["face"][0]) / 2, "track": []}, "people side by side"

    # 4. one person (or a moving camera): follow the biggest face from frame to frame
    track = _follow(looks)
    main = [l["faces"][0] for l in with_face]
    fw = statistics.median(f[2] for f in main)
    if fw >= FOLLOW_MIN_FACE and track:
        cx = statistics.median(x for _, x in track)
        return "crop", {"cx": cx, "track": track}, f"one person (face {fw:.2f} of the frame)"
    return "blur", None, f"wide shot (face {fw:.2f} of the frame)"


def _people(looks):
    """Faces joined up across frames by position: [{"face": median face, "frames": count, "moved": how far}]."""
    tracks = []
    for i, l in enumerate(looks):
        for f in l["faces"]:
            near = [t for t in tracks if t["last"] != i and abs(t["face"][0] - f[0]) <= 0.06
                    and abs(t["face"][1] - f[1]) <= 0.08 and 0.6 <= f[2] / t["face"][2] <= 1.6]
            if near:
                t = min(near, key=lambda t: abs(t["face"][0] - f[0]))
                t["all"].append(f)
                t["last"] = i
                t["face"] = tuple(statistics.median(g[k] for g in t["all"]) for k in range(4))
            else:
                tracks.append({"all": [f], "last": i, "face": f})
    out = []
    for t in tracks:
        xs = [g[0] for g in t["all"]]
        ys = [g[1] for g in t["all"]]
        out.append({"face": t["face"], "frames": len(t["all"]),
                    "moved": max(max(xs) - min(xs), max(ys) - min(ys)) if len(xs) > 1 else 1.0})
    return out


def _follow(looks):
    """[(t, cx)] for a crop that follows one person: in each frame the face nearest to where the person was, as long
    as it is a big face; frames with no face are skipped (the crop glides across them)."""
    track = []
    for l in looks:
        if not l["faces"]:
            continue
        big = l["faces"][0][2]
        cands = [f for f in l["faces"] if f[2] >= 0.6 * big]
        if track:
            f = min(cands, key=lambda f: abs(f[0] - track[-1][1]))
        else:
            f = cands[0]
        track.append((l.get("t", 0.0), f[0]))
    return track


def hint_for(profile_slug=None, title="", creator_niche=""):
    """A nudge from what the stream is: trading, gaming and desktop streams usually have a face cam over content;
    IRL and vlogs usually don't. Only used to break ties; the frames decide. "desk" is a "screen" where anything on it can
    matter (charts, chess boards), so it is zoomed in less (engine._split_content)."""
    s = " ".join(str(x or "") for x in (profile_slug, title, creator_niche)).lower()
    if any(k in s for k in ("trading", "trader", "chart", "stock", "crypto", "forex", "chess", "desktop")):
        return "desk"
    if any(k in s for k in ("trad", "chart", "stock", "crypto", "forex", "gaming", "game", "slots", "stake",
                            "gambl", "desktop", "react", "valorant", "fortnite", "minecraft", "cs2", "league")):
        return "screen"
    if any(k in s for k in ("irl", "vlog", "podcast", "trip", "travel", "snow", "outside", "walk")):
        return "camera"
    return None
