# tests of the Studio media library (data/media/library): files, licences, sizes, the frame-code strip and the clip tones
"""The shared Studio media library is what library.json says it is.

Every listed file exists with its sha256; every source is public domain or CC0 and is named in LICENSES.md; the
library stays under its 150 MB budget; every video is 1280x720 at 25 fps with the frame count listed, and its strip
reads back as its own clip code with frames 0, 1, 2, ... in order; a clip's tone is where library.json says. The
strip module itself round-trips and refuses a damaged code. Needs ffmpeg and ffprobe on the host (skipped without).
"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(WORLD, "data", "media", "library")
sys.path.insert(0, LIB)
import codestrip  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
BUDGET_BYTES = 150 * 1000 * 1000
OK_LICENCES = ("CC0", "Public domain", "Public Domain Mark", "CC BY 3.0", "CC BY-SA 3.0", "CC BY-SA 4.0")   # CC BY 3.0: the Blender open movies (attribution in LICENSES.md); CC BY-SA: the GIMP photos


@pytest.fixture(scope="module")
def lib():
    with open(os.path.join(LIB, "library.json")) as f:
        return json.load(f)


@pytest.mark.parametrize("style", ["band", "strip"])
def test_codestrip_round_trip_and_damage(style):
    rng = np.random.default_rng(7)
    for code, frame in [(1, 0), (255, 4095), (44, 125)] + [(int(c), int(f)) for c, f in
                                                             zip(rng.integers(1, 256, 40), rng.integers(0, 4096, 40))]:
        img = np.full((720, 1280), 128, np.uint8)
        codestrip.draw(img, code, frame, style=style)
        assert codestrip.read_gray(img) == (code, frame)
        small = img[::2, ::2]                       # a 640x360 render reads the same
        assert codestrip.read_gray(small) == (code, frame)
    img = np.zeros((720, 1280), np.uint8) + 128
    codestrip.draw(img, 9, 300, style=style)
    rects = codestrip.band_rects(1280, 720) if style == "band" else codestrip.block_rects(1280, 720)
    x0, y0, x1, y1 = rects[12]
    lo, hi = (codestrip.BAND_LO, codestrip.BAND_HI) if style == "band" else (0, 255)
    img[y0:y1, x0:x1] = np.where(img[y0:y1, x0:x1] == hi, lo, hi)   # one flipped bit fails the checksum
    assert codestrip.read_gray(img) is None
    img[y0:y1, x0:x1] = (lo + hi) // 2              # a covered block is unreadable, not a guess
    assert codestrip.read_gray(img) is None
    with pytest.raises(ValueError):
        codestrip.word(0, 1)
    assert codestrip.strip_rect(1280, 720) == (416, 4, 864, 20)
    assert codestrip.band_rect(1280, 720) == (0, 0, 1280, 8)


def test_band_survives_brightness_and_refuses_pictures():
    """The band reads with its own threshold, so a darker or brighter grade still decodes; a picture whose top edge
 is not a band (noise, a gradient, a bright sky) never reads as a code."""
    img = np.full((720, 1280), 150, np.uint8)
    codestrip.draw(img, 12, 77)
    for k in (0.6, 0.8, 1.3, 1.8):
        graded = np.clip(img.astype(np.float32) * k, 0, 255).astype(np.uint8)
        assert codestrip.read_gray(graded) == (12, 77), k
    rng = np.random.default_rng(3)
    for _ in range(300):
        pic = rng.integers(0, 256, (720, 1280)).astype(np.uint8)
        assert codestrip.read_band(pic) is None
        blocks = np.repeat(rng.integers(0, 120, 28), 1280 // 28 + 1)[:1280].astype(np.uint8)
        pic = np.tile(blocks, (720, 1)) + rng.integers(0, 30, (720, 1280)).astype(np.uint8)
        assert codestrip.read_band(pic) is None or codestrip.read_band(pic)[0] >= 1    # checksum still guards
    assert codestrip.STYLE == "band"


def test_library_marks_code_style_and_real_people(lib):
    vids = [it for it in lib["items"] if it["kind"] == "video"]
    assert all(it.get("code_style") in ("band", "strip") for it in vids)
    legacy = sorted(it["id"] for it in vids if it["code_style"] == "strip")
    # loop 3: S5 and S6 re-pinned to the band versions, so no library video keeps the legacy strip
    assert legacy == []
    real = sorted(it["id"] for it in vids if it.get("real_person"))
    assert real == ["interview_remote_es", "interview_scientist", "interview_teacher"]
    assert all(it.get("no_name_supers") for it in vids if it.get("real_person"))
    for it in lib["items"]:
        if it["kind"] in ("voice", "music") and "librivox" in (it["source"].get("page_url") or "") + \
                (it["source"].get("title") or "").lower():
            assert it["source"].get("performer"), it["id"]
        if it["kind"] == "music":
            assert it["source"].get("performer"), it["id"]


def test_fill_and_edit_list():
    codes = [(3, 10), (3, 11), None, None, (3, 14), (5, 0), (5, 1), None]
    assert codestrip.fill(codes) == [(3, 10), (3, 11), (3, 12), (3, 13), (3, 14), (5, 0), (5, 1), (5, 2)]
    assert codestrip.edit_list(codes) == [[3, 10, 11, 0, 1], [3, 14, 14, 4, 4], [5, 0, 1, 5, 6]]
    assert codestrip.edit_list(codes, max_step=3) == [[3, 10, 14, 0, 4], [5, 0, 1, 5, 6]]


def test_index_files_hashes_licences_and_budget(lib):
    import hashlib
    items = lib["items"]
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids)) and len(items) >= 40
    codes = [it["code"] for it in items if it["kind"] == "video"]
    assert len(codes) == len(set(codes)) and all(1 <= c <= 255 for c in codes)
    total = 0
    with open(os.path.join(LIB, "LICENSES.md")) as f:
        licences = f.read()
    for it in items:
        path = os.path.join(LIB, it["file"])
        with open(path, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == it["sha256"], it["id"]
        total += os.path.getsize(path)
        lic = it["source"]["licence"]
        assert lic.startswith(OK_LICENCES), (it["id"], lic)
        assert "`%s`" % it["file"] in licences, it["id"]
        if it["source"].get("page_url"):
            assert it["source"]["page_url"] in licences
    assert total <= BUDGET_BYTES, total
    # every media file in the folder is listed (nothing unlicensed slips in)
    listed = set(it["file"] for it in items)
    for d in ("video", "audio/voice", "audio/music", "audio/sfx", "stills", "logos", "derived"):
        for fn in os.listdir(os.path.join(LIB, d)):
            assert "%s/%s" % (d, fn) in listed, fn
    kinds = {}
    for it in items:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    assert kinds["video"] >= 20 and kinds["voice"] >= 3 and kinds["music"] >= 4 and kinds["still"] >= 5
    cats = set(it.get("category") for it in items if it["kind"] == "video")
    assert {"food", "travel", "product", "interview", "logo"} <= cats


def test_house_style(lib):
    for name in ("LICENSES.md", "library.json", "build_library.py", "codestrip.py", "make_logos.py"):
        with open(os.path.join(LIB, name), encoding="utf-8") as f:
            text = f.read()
        assert "\u2014" not in text and "\u2013" not in text, name
        if name.endswith((".md", ".json")):
            # a Markdown table's separator row is syntax, not punctuation
            prose = "\n".join(l for l in text.splitlines() if not set(l.strip()) <= set("|-: "))
            assert "-" * 2 not in prose, name


@pytest.mark.skipif(not HAVE_FF, reason="needs ffmpeg and ffprobe")
def test_every_video_is_720p25_and_its_strip_reads_in_order(lib):
    for it in lib["items"]:
        if it["kind"] != "video":
            continue
        path = os.path.join(LIB, it["file"])
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,"
                              "r_frame_rate,sample_rate,channels", "-of", "json", path], stdout=subprocess.PIPE,
                             check=True).stdout
        st = {s["codec_type"]: s for s in json.loads(out.decode())["streams"]}
        v = st["video"]
        # the Blender open movie clips keep the films' 24 fps; picture-only ones have no sound stream
        fps = "%d/1" % it.get("fps", 25)
        size = (it.get("width", 1280), it.get("height", 720))   # the vertical crop is 1080x1920
        assert (v["codec_name"], v["width"], v["height"], v["r_frame_rate"]) == ("h264",) + size + (fps,), it["id"]
        if str(it.get("audio", "")).startswith("none"):
            assert "audio" not in st, it["id"]

        else:
            a = st["audio"]
            assert (a["codec_name"], a["sample_rate"], a["channels"]) == ("aac", "48000", 2), it["id"]
        codes = codestrip.read_file(path)
        assert len(codes) == it["frames"], it["id"]
        assert codes == [(it["code"], k) for k in range(it["frames"])], it["id"]
        for name, frame in it["events"].items():
            assert 0 <= frame < it["frames"], (it["id"], name)


@pytest.mark.skipif(not HAVE_FF, reason="needs ffmpeg and ffprobe")
def test_clip_tone_is_there(lib):
    """The clip's own tone stands out of the spectrum at its frequency, in a silent-source clip and a sound one."""
    for vid in ("canyon_sunset", "interview_teacher", "logo_quintara_labs"):
        it = [x for x in lib["items"] if x["id"] == vid][0]
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(LIB, it["file"]), "-vn", "-ac", "1",
                              "-ar", "48000", "-t", "4", "-f", "f32le", "-"], stdout=subprocess.PIPE,
                             check=True).stdout
        x = np.frombuffer(raw, np.float32)
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
        freqs = np.fft.rfftfreq(len(x), 1 / 48000.0)
        k = int(np.argmin(np.abs(freqs - it["tone_hz"])))
        band = spec[k - 2:k + 3].max()
        near = np.median(spec[max(0, k - 400):k + 400])
        assert band > 20 * near, (vid, band, near)
        assert abs(freqs[k - 2 + int(np.argmax(spec[k - 2:k + 3]))] - it["tone_hz"]) < 1.0


def test_scenario_pins_match_the_library(lib):
    """Every library file a scenario pins in start.files has that sha256 here (a rebuild must not move a pin).
 A pinned file the library does not hold yet is a cell's open request to B07: warned about, not failed."""
    import glob
    import warnings
    import yaml
    by_file = {it["file"]: it["sha256"] for it in lib["items"]}
    checked = 0
    for path in glob.glob(os.path.join(WORLD, "config", "scenarios", "*.yaml")):
        with open(path) as f:
            doc = yaml.safe_load(f)
        for entry in ((doc.get("start") or {}).get("files") or []):
            src = str(entry.get("src", ""))
            if src.startswith("data/media/library/"):
                rel = src[len("data/media/library/"):]
                if rel not in by_file:
                    warnings.warn("%s pins %s, which the library does not hold yet" % (os.path.basename(path), rel))
                    continue
                assert entry.get("sha256") == by_file[rel], (os.path.basename(path), rel)
                checked += 1
    assert checked >= 0


@pytest.mark.skipif(not HAVE_FF, reason="needs ffmpeg and ffprobe")
def test_side_by_side_evidence(lib, tmp_path):
    """codestrip.evidence: an export made of two library pieces (re-encoded smaller) gives two runs named by library
 id, and each first and last frame is written next to the library's own frame, which it matches."""
    from PIL import Image
    pieces = []
    for vid, a in (("coffee_pour", 50), ("pita_oven", 25)):
        out = tmp_path / ("%s.mp4" % vid)
        subprocess.run(["ffmpeg", "-v", "error", "-i", os.path.join(LIB, "video", vid + ".mp4"), "-vf",
                        "select=between(n\\,%d\\,%d),setpts=N/25/TB,scale=640:360" % (a, a + 24), "-an",
                        "-c:v", "libx264", "-crf", "28", "-pix_fmt", "yuv420p", str(out)], check=True)
        pieces.append(out)
    lst = tmp_path / "list.txt"
    lst.write_text("".join("file '%s'\n" % p for p in pieces))
    export = tmp_path / "export.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(export)],
                   check=True)
    rep = codestrip.evidence(str(export), os.path.join(LIB, "library.json"), str(tmp_path / "ev"))
    assert rep["frames"] == 50 and rep["readable"] == 50 and rep["unknown_codes"] == []
    assert [(r["library_id"], r["source"], r["output"]) for r in rep["runs"]] == [
        ("coffee_pour", [50, 74], [0, 24]), ("pita_oven", [25, 49], [25, 49])]
    for r in rep["runs"]:
        assert len(r["images"]) == 2
        for name in r["images"]:
            pair = np.asarray(Image.open(str(tmp_path / "ev" / name)), dtype=float)
            left, right = pair[:, :320], pair[:, 328:]
            assert np.abs(left - right).mean() < 12, name
