# tests of the X9 inspection module (archive, inspect handler, loaders, draft declaration, off by default)
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from tau2.worlds import HARNESS_ROOT, worlds_dir
from tau2.perception.inspect import (
    DRAFT_DECLARATION_PATH,
    MAX_VIEWS,
    FrameArchive,
    InspectSettings,
    InspectTool,
    inspect,
    load_draft_declaration,
    to_function_response,
)

def _pattern(w: int = 100, h: int = 50, seed: int = 0) -> Image.Image:
    """A frame where every pixel differs from its neighbours, so a crop identifies its exact source pixels."""
    im = Image.new("RGB", (w, h))
    im.putdata([((x * 7 + seed) % 256, (y * 13 + seed) % 256, (x * y + seed) % 256) for y in range(h) for x in range(w)])
    return im


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _decode(png: bytes) -> Image.Image:
    with Image.open(io.BytesIO(png)) as im:
        return im.convert("RGB")


@pytest.fixture
def arc() -> FrameArchive:
    a = FrameArchive()
    for i, t in enumerate([1.0, 2.0, 3.0, 4.0], start=1):
        a.add(i, t, _png(_pattern(seed=i)))  # PNG bytes: lossless, so pixel checks are exact
    return a


# ------------------------------------------------------------------------------------------- archive
def test_time_lookup_picks_frame_at_or_before(arc: FrameArchive) -> None:
    assert arc.at_time(2.0).seq == 2
    assert arc.at_time(2.9).seq == 2
    assert arc.at_time(3.0).seq == 3
    assert arc.at_time(99).seq == 4
    assert arc.at_time(0.5) is None
    assert arc.latest().seq == 4 and arc.first().seq == 1
    assert arc.by_frame(3).t == 3.0 and arc.by_frame(9) is None


def test_archive_keeps_time_order_and_refuses_duplicates() -> None:
    a = FrameArchive()
    a.add(2, 5.0, b"x")
    a.add(1, 1.0, b"y")
    assert [f.seq for f in a] == [1, 2]
    with pytest.raises(ValueError):
        a.add(2, 6.0, b"z")


def test_bytes_kept_as_sent(tmp_path: Path) -> None:
    jpeg = io.BytesIO()
    _pattern().save(jpeg, format="JPEG", quality=85)
    data = jpeg.getvalue()
    a = FrameArchive()
    f = a.add(1, 0.0, data)
    assert f.read_bytes() == data
    p = tmp_path / "f.jpg"
    p.write_bytes(data)
    g = a.add(2, 1.0, p)
    assert g.path == p and g.data is None and g.read_bytes() == data


# ------------------------------------------------------------------------------------------- inspect
def test_exact_crop_nearest_pixel_equal(arc: FrameArchive) -> None:
    # pixels: 10..30 x, 5..15 y of frame 2; 20 by 10 crop, fit to 160 gives 8 times exactly
    r = inspect(arc, "what is there", [{"label": "a", "frame": 2, "region": {"x": 10, "y": 5, "width": 20, "height": 10}}],
                region_units="pixel", max_side=160, resample="nearest")
    assert r.ok, r.text
    out = _decode(r.images[0].png)
    assert out.size == (160, 80)
    src = _pattern(seed=2).crop((10, 5, 30, 15))
    assert out.resize((20, 10), Image.Resampling.NEAREST).tobytes() == src.tobytes()
    assert out.getpixel((0, 0)) == src.getpixel((0, 0)) and out.getpixel((159, 79)) == src.getpixel((19, 9))


def test_norm1000_region_maps_to_pixels(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "half", "region": {"x": 500, "y": 0, "width": 500, "height": 1000}}],
                max_side=50, resample="nearest")
    assert r.ok
    v = r.views[0]
    assert v["crop_px"] == {"left": 50, "top": 0, "width": 50, "height": 50}
    assert _decode(r.images[0].png).tobytes() == _pattern(seed=4).crop((50, 0, 100, 50)).tobytes()  # factor 1


def test_proportional_and_never_shrunk(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "whole"}], max_side=40)  # 100 by 50 frame is larger than 40: kept native
    assert r.ok and (r.images[0].width, r.images[0].height) == (100, 50)
    assert r.views[0]["scale"] == 1.0 and r.views[0]["resample"] == "none"
    r = inspect(arc, "q", [{"label": "strip", "region": {"x": 0, "y": 0, "width": 30, "height": 7}}],
                region_units="pixel", max_side=1024)
    w, h = r.images[0].width, r.images[0].height
    assert w == 1024 and abs(w / h - 30 / 7) < 0.02
    r = inspect(arc, "q", [{"label": "capped", "region": {"x": 0, "y": 0, "width": 20, "height": 10}}],
                region_units="pixel", max_side=1024, max_scale=4)
    assert (r.images[0].width, r.images[0].height) == (80, 40)


def test_lanczos_default_and_png(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "a", "region": {"x": 0, "y": 0, "width": 100, "height": 100}}])
    assert r.ok and r.views[0]["resample"] == "lanczos"
    assert r.images[0].png[:8] == b"\x89PNG\r\n\x1a\n"


def test_default_latest_and_selectors(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "now"}, {"label": "ago", "seconds_ago": 1.5}, {"label": "t", "t": 1.2},
                           {"label": "n", "frame": 1}])
    assert r.ok
    assert [v["frame"] for v in r.views] == [4, 2, 1, 1]
    assert [v["selected_by"] for v in r.views] == ["latest", "seconds_ago", "t", "frame"]
    r = inspect(arc, "q", [{"label": "ago", "seconds_ago": 1.0}], now=10.0)  # now beyond the latest frame
    assert r.views[0]["frame"] == 4 and r.views[0]["seconds_before_now"] == 6.0


def test_reply_text_lists_labels_frames_times(arc: FrameArchive) -> None:
    r = inspect(arc, "is the total legible", [{"label": "total cell", "frame": 2, "region": {"x": 0, "y": 0, "width": 500, "height": 500}},
                                              {"label": "header"}])
    assert r.ok
    assert '1. "total cell": frame 2 at 2.0 s (2.0 s before now)' in r.text
    assert '2. "header": frame 4 at 4.0 s (now); the whole frame' in r.text
    assert "region x 500" not in r.text and "region x 0, y 0, width 500, height 500 (0 to 1000 across the frame)" in r.text
    for bad in ("\u2014", "\u2013", "-" "-"):
        assert bad not in r.text


def test_nothing_drawn_on_image(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "LABEL TEXT", "frame": 3}], max_side=100)
    assert _decode(r.images[0].png).tobytes() == _pattern(seed=3).tobytes()


def test_view_cap_and_refusals(arc: FrameArchive) -> None:
    ok = inspect(arc, "q", [{"label": f"v{i}"} for i in range(MAX_VIEWS)], max_side=100)
    assert ok.ok and len(ok.images) == MAX_VIEWS
    too_many = inspect(arc, "q", [{"label": f"v{i}"} for i in range(MAX_VIEWS + 1)])
    assert not too_many.ok and "at most 16" in too_many.text and not too_many.images
    cases = [
        ("", [{"label": "a"}], "question"),
        ("q", [], "1 to 16"),
        ("q", [{"frame": 1}], "label is required"),
        ("q", [{"label": "a", "frame": 1, "t": 2.0}], "one way only"),
        ("q", [{"label": "a", "frame": 9}], "no frame 9"),
        ("q", [{"label": "a", "t": 0.2}], "first frame is at 1.0 s"),
        ("q", [{"label": "a", "seconds_ago": -1}], "0 or more"),
        ("q", [{"label": "a", "region": {"x": -5, "y": 0, "width": 10, "height": 10}}], "0 or more"),
        ("q", [{"label": "a", "region": {"x": 0, "y": 0, "width": 0, "height": 10}}], "more than 0"),
        ("q", [{"label": "a", "region": {"x": 1000, "y": 0, "width": 10, "height": 10}}], "outside the frame"),
        ("q", [{"label": "a", "region": {"x": 0, "y": 0, "width": 10}}], "exactly x, y, width, height"),
        ("q", [{"label": "a", "region": {"x": 0, "y": 0, "width": 1, "height": 1}}], "smaller than"),
        ("q", [{"label": "a", "zoom": 2}], "unknown field"),
        ("q", [{"label": "a", "frame": "two"}], "must be a number"),
        ("q", [{"label": "ok"}, {"label": "bad", "frame": 77}], "view 2"),
    ]
    for question, views, needle in cases:
        r = inspect(arc, question, views)
        assert not r.ok and needle in r.text and not r.images, (views, r.text)
        assert r.error == r.text


def test_far_edge_clamped_and_reported(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "edge", "region": {"x": 900, "y": 900, "width": 300, "height": 300}}])
    assert r.ok and r.views[0]["clamped"] is True
    assert r.views[0]["crop_px"] == {"left": 90, "top": 45, "width": 10, "height": 5}
    assert "clamped at the frame edge" in r.text


def test_empty_archive_and_misconfig() -> None:
    assert "no video frame" in inspect(FrameArchive(), "q", [{"label": "a"}]).text
    a = FrameArchive()
    a.add(1, 0.0, _png(_pattern()))
    assert not inspect(a, "q", [{"label": "a"}], resample="bicubic").ok
    assert not inspect(a, "q", [{"label": "a"}], region_units="inches").ok


def test_unreadable_frame_is_a_reply_not_an_exception(tmp_path: Path) -> None:
    a = FrameArchive()
    a.add(1, 0.0, tmp_path / "gone.jpg")
    r = inspect(a, "q", [{"label": "a"}])
    assert not r.ok and "could not be read" in r.text


# ------------------------------------------------------------------------------------------- reply shape and tool
def test_function_response_shape(arc: FrameArchive) -> None:
    r = inspect(arc, "q", [{"label": "Total Cell!", "frame": 1}, {"label": "b"}], max_side=100)
    fr = to_function_response(r, call_id="c1")
    assert set(fr) == {"id", "name", "response", "parts"} and fr["name"] == "inspect"
    out = fr["response"]["output"]
    assert out["status"] == "ok" and out["text"] == r.text and [v["frame"] for v in out["views"]] == [1, 4]
    assert len(fr["parts"]) == 2
    assert base64.b64decode(fr["parts"][0]["inlineData"]["data"]) == r.images[0].png
    assert fr["parts"][0]["inlineData"]["mimeType"] == "image/png"
    ref = to_function_response(r, call_id="c1", ref_names=True)
    assert ref["parts"][0]["inlineData"]["displayName"] == "inspect_01_total_cell.png"
    assert ref["response"]["output"]["views"][0]["image"] == {"$ref": "inspect_01_total_cell.png"}
    bad = to_function_response(inspect(arc, "", []), call_id="c2")
    assert "error" in bad["response"] and bad["parts"] is None
    json.dumps(r.record())


def test_tool_off_by_default(arc: FrameArchive) -> None:
    tool = InspectTool(arc)
    assert tool.enabled is False and tool.declaration() is None
    r = tool.handle({"question": "q", "views": [{"label": "a"}]})
    assert not r.ok and "not available" in r.text
    on = InspectTool(arc, InspectSettings.from_mapping({"enabled": True, "max_side": 100}))
    assert on.declaration()["name"] == "inspect"
    assert on.handle({"question": "q", "views": [{"label": "a"}]}).ok
    assert not on.handle({"question": "q", "views": [{"label": "a"}], "extra": 1}).ok
    with pytest.raises(ValueError):
        InspectSettings.from_mapping({"enabled": True, "nope": 1})
    with pytest.raises(ValueError):
        InspectSettings.from_mapping({"max_views": 17})


def test_draft_declaration_is_valid() -> None:
    doc = json.loads(DRAFT_DECLARATION_PATH.read_text())
    assert doc["_status"].startswith("DRAFT")
    decl = load_draft_declaration()
    assert decl["name"] == "inspect" and decl["behavior"] == "BLOCKING"
    schema = decl["parametersJsonSchema"]
    assert schema["required"] == ["question", "views"]
    assert schema["properties"]["views"]["maxItems"] == MAX_VIEWS
    text = json.dumps(doc, ensure_ascii=False)
    for bad in ("\u2014", "\u2013", " -" "- "):
        assert bad not in text


# ------------------------------------------------------------------------------------------- loaders
def _fake_calc_record(root: Path) -> Path:
    calc = root / "artifacts" / "task_x" / "sim_y" / "calc"
    (calc / "frames" / "agent").mkdir(parents=True)
    events = []
    for k, (seq, t) in enumerate([(38, 0.01), (41, 1.0), (44, 2.0)]):
        jpeg = io.BytesIO()
        _pattern(seed=seq).save(jpeg, format="JPEG", quality=85)
        (calc / "frames" / "agent" / f"{seq:06d}.jpg").write_bytes(jpeg.getvalue())
        events.append({"seq": k, "tick": k, "t_mono": t, "kind": "frame_sent",
                       "payload": {"capture_id": seq, "payload_kind": "passive", "trigger": "E1"}})
    events.append({"seq": 9, "t_mono": 2.5, "kind": "frame_sent",
                   "payload": {"capture_id": 44, "payload_kind": "perception", "tool": "zoom"}})
    events.append({"seq": 10, "t_mono": 3.0, "kind": "frame_sent", "payload": {"capture_id": 50, "payload_kind": "passive"}})
    events.append({"seq": 11, "t_mono": 3.5, "kind": "user_line", "payload": {}})
    (calc / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return calc


def test_calc_loader(tmp_path: Path) -> None:
    calc = _fake_calc_record(tmp_path)
    for target in (calc, tmp_path):
        a = FrameArchive.from_calc_record(target)
        assert [f.seq for f in a] == [38, 41, 44]
        assert a.at_time(1.5).seq == 41
        assert a.by_frame(41).path == calc / "frames" / "agent" / "000041.jpg"  # referenced, not copied
        assert a.load_notes == {"missing_files": 1, "duplicates": 0, "perception_frames_skipped": 1}
    assert FrameArchive.from_record(calc).source.startswith("calc:")
    r = inspect(FrameArchive.from_calc_record(calc), "q", [{"label": "a", "seconds_ago": 1.0}])
    assert r.ok and r.views[0]["frame"] == 41


def test_sent_log_loader(tmp_path: Path) -> None:
    for layout, key, names in (("seq", "seq", ["frames/0001.jpg", "frames/0001.jpg", "frames/0003.jpg"]),
                               ("home", "n", ["frames/v0001.jpg", "frames/v0002.jpg", "frames/v0003.jpg"])):
        root = tmp_path / layout
        (root / "frames").mkdir(parents=True)
        rows = [{"t": 0.3, "kind": "setup", "path": "setup.json"}]
        for i, name in enumerate(names, start=1):
            if not (root / name).exists():
                (root / name).write_bytes(_png(_pattern(seed=i)))
            rows.append({"t": float(i), "kind": "frame", "path": name, key: i})
        rows.append({"t": 1.5, "kind": "board_image", "path": "images/x.jpg"})
        rows.append({"t": 1.6, "kind": "frame_in_context", "path": "frames/c0001.jpg", "n": 1})
        (root / "sent.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        a = FrameArchive.from_record(root)
        assert [f.seq for f in a] == [1, 2, 3] and a.at_time(2.5).seq == 2
        assert a.source.startswith("sent_log:")


