"""Auto framing: split screen only for a face cam over content (or people far apart), follow face for people on
camera, blur fill when there's no clear face."""
import subprocess

import numpy as np
import pytest

import engine
import framing


def _look(faces, boxes=(), lines=0, t=0.0):
    return {"faces": list(faces), "boxes": list(boxes), "lines": lines, "t": t}


def test_face_cam_box_over_content_is_split():
    face = (0.15, 0.8, 0.06, 0.1)
    box = (0.0, 0.62, 0.3, 1.0)
    looks = [_look([face], [(face, box)], lines=4, t=i) for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "split" and detail["kind"] == "cam"
    assert detail["box"] == pytest.approx(box)


def test_one_person_vlog_is_follow_face_not_split():
    # the old rule split any mid-sized face; a single person on camera must be followed instead
    looks = [_look([(0.4 + 0.02 * i, 0.4, 0.1, 0.18)], t=i) for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "crop"
    assert len(detail["track"]) == 8 and detail["track"][0][1] == pytest.approx(0.4)


def test_two_people_far_apart_get_one_half_each():
    looks = [_look([(0.2 + 0.01 * (i % 2), 0.5, 0.1, 0.18), (0.8, 0.5 + 0.01 * (i % 2), 0.1, 0.18)], t=i)
             for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "split" and detail["kind"] == "duo"
    assert detail["a"][0] < detail["b"][0]


def test_two_people_side_by_side_share_one_crop():
    looks = [_look([(0.45 + 0.005 * (i % 2), 0.5, 0.08, 0.15), (0.58, 0.5 + 0.01 * (i % 2), 0.08, 0.15)], t=i)
             for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "crop" and detail["cx"] == pytest.approx(0.515, abs=0.01)


def test_a_face_that_never_moves_is_not_a_person():
    # a poster or a figure on a shelf stays put to the pixel; it must not make a two-person split
    looks = [_look([(0.25 + 0.01 * (i % 3), 0.5, 0.1, 0.18), (0.85, 0.3, 0.07, 0.12)], t=i) for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "crop"


def test_no_face_or_tiny_faces_is_blur_fill():
    assert framing.decide([_look([], t=i) for i in range(8)])[0] == "blur"
    assert framing.decide([_look([(0.5, 0.5, 0.035, 0.06)], t=i) for i in range(8)])[0] == "blur"


def test_screen_with_a_steady_small_face_is_split_even_without_a_clear_border():
    looks = [_look([(0.86 + 0.004 * (i % 2), 0.18, 0.055, 0.1)], lines=5, t=i) for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "split" and detail["kind"] == "cam" and detail["box"] is None


def test_a_face_in_a_still_photo_on_screen_is_not_the_face_cam():
    # reacting to a photo of a crowd: the faces in the photo never move; the streamer's cam in the corner does
    looks = [_look([(0.40, 0.53, 0.05, 0.09), (0.19, 0.57, 0.05, 0.09), (0.84 + 0.005 * (i % 2), 0.2, 0.04, 0.07)],
                   lines=5, t=i) for i in range(8)]
    layout, detail, _ = framing.decide(looks)
    assert layout == "split" and detail["face"][0] == pytest.approx(0.84, abs=0.01)


def _noise(h, w, lo, hi, seed):
    return np.random.default_rng(seed).integers(lo, hi, (h, w)).astype(np.uint8)


def test_finds_the_face_cam_box_border():
    gray = _noise(540, 960, 0, 6, 1)                       # a dark page
    gray[340:540, 0:300] = _noise(200, 300, 60, 110, 2)     # a camera picture in the bottom-left corner
    face = (150 / 960, 430 / 540, 60 / 960, 70 / 540)
    box = framing.find_cam_box(gray, face)
    assert box is not None
    assert box[0] == pytest.approx(0.0, abs=0.01) and box[1] == pytest.approx(340 / 540, abs=0.01)
    assert box[2] == pytest.approx(300 / 960, abs=0.01) and box[3] == pytest.approx(1.0, abs=0.01)


def test_texture_is_not_a_box():
    gray = (np.indices((540, 960)).sum(axis=0) % 6 * 40).astype(np.uint8)   # stripes everywhere, like a jumper
    assert framing.find_cam_box(gray, (0.5, 0.5, 0.08, 0.14)) is None


def test_hint_from_the_stream():
    assert framing.hint_for(None, "LIVE TRADING MARKET OPEN WITH TJR") == "desk"
    assert framing.hint_for(None, "CORE SNOW TRIP DAY 1") == "camera"
    assert framing.hint_for(None, "hello") is None


def test_follow_face_track_lands_on_the_clip_clock():
    fx = {"cx": 0.5, "track": [(10.0, 0.3), (14.0, 0.6), (20.0, 0.7)]}
    assert engine._out_track(fx, 9.0, None)["track"] == [(1.0, 0.3), (5.0, 0.6), (11.0, 0.7)]
    # with jump cuts: 10-12 and 13-21 kept; 14 s is 1 s into the second piece, after 2 s of the first
    got = engine._out_track(fx, 9.0, [(10.0, 12.0), (13.0, 21.0)])["track"]
    assert got == [(0.0, 0.3), (3.0, 0.6), (9.0, 0.7)]


@pytest.mark.parametrize("layout,fx,cam", [
    ("crop", {"cx": 0.5, "track": [(0.0, 0.2), (0.5, 0.25), (1.0, 0.8)]}, None),
    ("split", None, {"kind": "duo", "a": (0.2, 0.5, 0.1, 0.18), "b": (0.8, 0.5, 0.1, 0.18)}),
    ("split", None, {"kind": "cam", "face": (0.15, 0.8, 0.06, 0.1), "box": (0.0, 0.62, 0.3, 1.0)}),
    ("split", None, {"kind": "cam", "face": (0.86, 0.18, 0.055, 0.1), "box": None}),
])
def test_every_framing_makes_a_9_16_picture(tmp_path, layout, fx, cam):
    graph = engine.vertical_graph(layout, fx, False, cam, (1920, 1080))
    out = tmp_path / "o.mp4"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=1920x1080:d=1.2:r=30", "-filter_complex", graph, "-map", "[base]",
                    "-c:v", "libx264", "-preset", "ultrafast", str(out)], check=True)
    w, h, _ = engine.probe(out)
    assert (w, h) == (engine.OUT_W, engine.OUT_H)


def test_review_queue_clips_on_auto_are_reframed_once(client):
    import db
    import pipeline
    from helpers import clip, me, project
    uid = me(client)
    pid = project(uid)
    auto = clip(pid)
    picked = clip(pid)
    db.update("clips", picked, layout="blur")          # framing picked by hand: left alone
    done = clip(pid, decision="approved")
    ids = pipeline.reframe_review_clips()
    assert auto in ids and picked not in ids and done not in ids
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], pipeline.FRAMING_KEY, pipeline.FRAMING_VERSION)
    assert pipeline.reframe_review_clips() == []


def test_a_split_only_framing_change_redoes_only_split_clips(client, monkeypatch):
    import db
    import pipeline
    monkeypatch.setattr(pipeline, "FRAMING_ONLY", {pipeline.FRAMING_VERSION: "split"})
    from helpers import clip, me, project
    uid = me(client)
    pid = project(uid)
    split = clip(pid)
    crop = clip(pid)
    db.update("clips", split, used="split")
    db.update("clips", crop, used="crop")
    for u in db.q("SELECT id FROM users"):
        db.set_setting(u["id"], pipeline.FRAMING_KEY, str(int(pipeline.FRAMING_VERSION) - 1))
    ids = pipeline.reframe_review_clips()
    assert split in ids and crop not in ids


def test_a_game_with_a_small_face_in_the_corner_is_split_without_any_straight_lines():
    # Fortnite: no straight lines, and the camera is covered by a sniper scope for part of the clip
    cam = (0.088, 0.834, 0.044, 0.113)
    looks = [_look([(cam[0] + 0.004 * (i % 2), *cam[1:])] if i < 4 else [], lines=0, t=i) for i in range(10)]
    layout, detail, _ = framing.decide(looks, "screen")
    assert layout == "split" and detail["face"][0] == pytest.approx(0.09, abs=0.01)
    assert framing.decide(looks)[0] == "blur"                       # not known to be a game: as before
    middle = [_look([(0.5 + 0.004 * (i % 2), 0.5, 0.044, 0.1)], lines=0, t=i) for i in range(10)]
    assert framing.decide(middle, "screen")[0] == "blur"            # a character in the game, not a camera


def test_the_top_half_is_filled_and_only_charts_and_boards_keep_their_width():
    x, _, w, h = engine._split_content({}, (1920, 1080))
    assert h == 1.0 and w * 1920 / 1080 == pytest.approx(engine.OUT_W / engine.SPLIT_TOP) and x == pytest.approx((1 - w) / 2)
    assert engine._split_content({"keep": framing.SCREEN_KEEP}, (1920, 1080))[2] == framing.SCREEN_KEEP
    assert engine._split_content({}, (1080, 1080))[2] == 1.0      # a square picture is never cut to a sliver
    assert framing.hint_for("trading") == framing.hint_for("", "Chess with Magnus") == "desk" and framing.hint_for("gaming") == "screen"
    looks = [_look([(0.09 + 0.004 * (i % 2), 0.83, 0.044, 0.1)], lines=6, t=i) for i in range(10)]
    assert framing.decide(looks, "desk")[1]["keep"] and not framing.decide(looks, "screen")[1]["keep"]      # a game's menus have lines too
    board = [_look([(0.858 + 0.004 * (i % 2), 0.69, 0.114, 0.254)], lines=13, t=i) for i in range(10)]
    assert framing.decide(board, "screen")[1]["keep"] == framing.BOARD_KEEP
    x = engine._split_content({"keep": framing.BOARD_KEEP}, (1920, 1080), (0.0, 0.5, 0.3, 0.47))[0]
    assert x <= 0.214                                               # clip 301: the board starts there


def test_a_box_somewhere_else_than_the_streamer_is_ignored():
    """Clip 306: two frames had a box on the chess board, nine had his face on the right."""
    looks = [_look([(0.83 + 0.004 * (i % 2), 0.69, 0.114, 0.25)], lines=13, t=i) for i in range(9)]
    for l in looks[:2]:
        l["faces"].append((0.45, 0.7, 0.05, 0.1))
        l["boxes"].append(((0.45, 0.7, 0.05, 0.1), (0.22, 0.44, 0.76, 1.0)))
    layout, detail, _ = framing.decide(looks, "screen")
    assert layout == "split" and detail["face"][0] == pytest.approx(0.83, abs=0.01) and detail["box"] is None


def test_the_face_half_stays_inside_the_sides_of_a_tight_camera():
    x, _, w, _ = engine._face_half((0.9, 0.55, 0.12, 0.26), (0.8, 0.375, 1.0, 0.845), (1920, 1080), (engine.OUT_W, engine.SPLIT_BOT))
    assert x >= 0.8 - 1e-6 and x + w <= 1.0 + 1e-6


# clips of 29 December 2026: the face, the box that was found (too big), and where the camera really was
@pytest.mark.parametrize("face, box, cam", [
    ((0.893, 0.673, 0.101, 0.211), (0.75, 0.376, 0.998, 0.994), (0.8, 0.375, 1.0, 0.845)),
    ((0.121, 0.264, 0.041, 0.095), (0.0, 0.103, 0.209, 0.5), (0.0, 0.105, 0.21, 0.405)),
    ((0.091, 0.456, 0.041, 0.094), None, (0.0, 0.35, 0.18, 0.65)),
])
def test_the_face_half_shows_the_camera_and_the_game_half_doesnt(face, box, cam):
    x, y, w, h = engine._face_half(face, box, (1920, 1080), (engine.OUT_W, engine.SPLIT_BOT))
    assert w * 1920 / (h * 1080) == pytest.approx(engine.OUT_W / engine.SPLIT_BOT)
    assert x >= cam[0] - 0.02 and y >= cam[1] - 0.01 and x + w <= cam[2] + 0.01 and y + h <= cam[3] + 0.01
    gx, _, gw, _ = engine._split_content({}, (1920, 1080), (x, y, w, h))
    assert gx + gw <= cam[0] + 0.01 or gx >= cam[2] - 0.03


def _frame(video, t, tmp_path):
    import cv2
    png = tmp_path / f"f{t}.png"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", str(png)], check=True)
    return cv2.imread(str(png))


def test_the_hook_is_on_the_very_first_frame(tmp_path):
    src, out = tmp_path / "s.mp4", tmp_path / "o.mp4"
    subprocess.run([engine.ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=4:r=30",
                    "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
    engine._render_clip(src, 0.0, 3.0, [], out, layout="blur", captions=False,
                        cards=[{"text": "One Move Changed It All", "start": 0.3, "end": 1.5}])
    band = slice(engine.OUT_H // 2 - 60, engine.OUT_H // 2 + 60)
    assert _frame(out, 0, tmp_path)[band].max() > 230
    assert _frame(out, 2.5, tmp_path)[band].max() < 40
