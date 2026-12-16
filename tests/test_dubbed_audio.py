"""ClipForge listens to a video's original audio, never YouTube's automatic AI dub (e.g. Italian over a Chinese stream)."""
import source


def _f(fid, vcodec="none", acodec="opus", tbr=50, note="", lp=None, url=None, height=None):
    return source._norm_format({"format_id": fid, "url": url or f"https://x/{fid}", "protocol": "https", "vcodec": vcodec,
                                "acodec": acodec, "tbr": tbr, "format_note": note, "language_preference": lp,
                                "height": height}, {})


def test_the_cheapest_audio_is_the_original_not_an_auto_dub():
    fmts = [_f("249-it", tbr=40, note="Italian, low", lp=-1, url="https://x/a?xtags=acont%3Ddubbed-auto%3Alang%3Dit"),
            _f("249-zh", tbr=48, note="Chinese original (default), low", lp=10),
            _f("251-zh", tbr=130, note="Chinese original (default), medium", lp=10),
            _f("251-it", tbr=120, note="Italian, medium", lp=-1),
            _f("137", vcodec="avc1", acodec="none", tbr=4000, height=1080)]
    got = source.choose_formats(fmts)
    assert got["audio"]["id"] == "249-zh"
    assert got["final"]["id"] == "137" and got["final_audio"]["id"] == "251-zh"


def test_a_video_with_one_unlabelled_track_is_unchanged():
    fmts = [_f("140", acodec="mp4a", tbr=128, lp=-1), _f("249", tbr=50, lp=-1),
            _f("18", vcodec="avc1", acodec="mp4a", tbr=500, height=360, lp=-1)]
    got = source.choose_formats(fmts)
    assert got["audio"]["id"] == "249"
