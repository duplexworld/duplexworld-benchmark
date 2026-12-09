# offline tests of the gimp backend: Scheme values, colours, targets, every tool op's Script-Fu program, locate's geometry
"""src/vm/app_ops/gimp.py without a VM: the Script-Fu server is a fake that records each program and answers the
image and layer listings as GIMP 2.10.30 prints them; export programs create the file they name."""
import os
import re

import pytest

from computeruseworld.vm.app_ops import core
from computeruseworld.vm.app_ops import gimp as g

IMAGES = '((1 "[thumb_raw] (imported)" "%s" 1000 600 0 2))'
LAYERS = ('((3 "Big Day Out" 400 80 60 40 1 1 "Big Day Out" 100.0 1) '
          '(2 "Background" 1000 600 0 0 1 0 "" 100.0 0))')


class FakeLink(object):
    def __init__(self, image_path, images=None, layers=None):
        self.programs = []
        self.images = images if images is not None else IMAGES % image_path
        self.layers = layers if layers is not None else LAYERS
        self.reply = {}

    def up(self):
        return True

    def raw(self, code, timeout=20.0):
        self.programs.append(code)
        for key, val in self.reply.items():
            if key in code:
                return val
        if "gimp-image-list" in code:
            return 0, self.images
        if "gimp-image-get-layers" in code:
            return 0, self.layers
        m = re.search(r'(?:save|xcf-save)[^"]*"(/[^"]+)"', code)
        if m:
            with open(m.group(1), "w") as f:
                f.write("image")
        if "gimp-file-load" in code:
            return 0, "(5 6)"
        return 0, "#t"

    def last(self):
        return self.programs[-1]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    img = tmp_path / "thumb_raw.png"
    img.write_bytes(b"png")
    f = FakeLink(str(img))
    monkeypatch.setattr(g, "LINK", f)
    return f


def run(op, args):
    return core.DEFAULT.handle({"op": op, "args": args})


# == values
def test_parse_scheme():
    v = g.parse_scheme('((1 "a \\"b\\"" 2.5 #t) #(3 4) TRUE FALSE "x\\ny" sym)')
    assert v == [[1, 'a "b"', 2.5, True], [3, 4], True, False, "x\ny", "sym"]
    for bad in ('("open', "(1 2", ""):
        with pytest.raises(ValueError):
            g.parse_scheme(bad)


def test_sq_escapes():
    assert g.sq('say "hi" \\ now') == '"say \\"hi\\" \\\\ now"'


@pytest.mark.parametrize("v,rgb", [("white", (255, 255, 255)), ("#00C000", (0, 192, 0)), ("00c000", (0, 192, 0)),
                                   ("#fff", (255, 255, 255)), ("rgb(10, 20, 30)", (10, 20, 30)),
                                   ("Light Gray", (211, 211, 211)), ("sky-blue", (135, 206, 235))])
def test_parse_color(v, rgb):
    assert g.parse_color(v) == rgb


@pytest.mark.parametrize("v", ["", "#12345", "rgb(1,2,300)", "chartreuse-ish", 7])
def test_parse_color_refuses(v):
    with pytest.raises(g.OpError):
        g.parse_color(v)


def test_targets_by_the_names_on_screen(tmp_path):
    imgs = [{"id": 1, "name": "[thumb_raw] (imported)", "filename": "/home/user/Studio/thumb_raw.png"},
            {"id": 4, "name": "logo.xcf", "filename": "/home/user/Studio/logo.xcf"}]
    assert g.find_image(imgs, "thumb_raw.png")["id"] == 1
    assert g.find_image(imgs, "thumb_raw")["id"] == 1
    assert g.find_image(imgs, "/home/user/Studio/logo.xcf")["id"] == 4
    with pytest.raises(g.OpError) as e:
        g.find_image(imgs, None)
    assert e.value.code == "ambiguous"
    with pytest.raises(g.OpError) as e:
        g.find_image(imgs, "cover.png")
    assert e.value.code == "not_found"
    assert g.display_name({"name": "[Untitled] (imported)", "filename": ""}) == "Untitled"
    lays = [{"id": 3, "name": "Big  Day Out"}, {"id": 2, "name": "Background"}]
    assert g.find_layer(lays, "big day out")["id"] == 3
    assert g.find_layer(lays, None, active_id=2)["id"] == 2
    with pytest.raises(g.OpError):
        g.find_layer(lays, None)


def test_image_shown_reads_the_title():
    t = "*[thumb_raw] (imported)-1.0 (RGB color 8-bit gamma integer, GIMP built-in sRGB, 2 layers) 1000x600 \u2013 GIMP"
    assert g.image_shown({"id": 1}, t) and not g.image_shown({"id": 4}, t)


# == tool ops
def test_ops_are_registered():
    names = {r["name"] for r in core.op_table() if r["app"] == "gimp"}
    for v in ("open_image", "scale_image", "crop_image", "add_text_layer", "adjust_colors", "edit_layer",
              "convert_mode", "export_image", "locate", "snapshot", "undo"):
        assert "gimp." + v in names
    assert "gimp.color_to_alpha" not in names  # an action of edit_layer since loop 2


def test_every_program_runs_with_errors_on_the_console_and_caught(fake):
    run("gimp.crop_image", {"x": 0, "y": 0, "width": 10, "height": 10})
    for p in fake.programs:
        assert "(gimp-message-set-handler CONSOLE)" in p and '(catch (list "CUW-ERROR")' in p


def test_scale_keeps_the_ratio_and_one_undo_group(fake):
    rep = run("gimp.scale_image", {"width": 1280})
    assert rep["ok"] and rep["receipt"]["summary"] == "Scaled thumb_raw.png to 1280 x 768 pixels."
    p = fake.last()
    assert "(gimp-image-scale 1 1280 768)" in p
    assert "(gimp-image-undo-group-start 1)" in p and "(gimp-image-undo-group-end 1)" in p
    assert "(gimp-displays-flush)" in p
    rep = run("gimp.scale_image", {"layer": "Background", "height": 300})
    assert "(gimp-layer-scale 2 500 300 TRUE)" in fake.last()
    assert run("gimp.scale_image", {})["error"]["code"] == "bad_argument"


def test_crop_inside_the_image(fake):
    rep = run("gimp.crop_image", {"x": 100, "y": 50, "width": 800, "height": 400})
    assert rep["ok"] and "(gimp-image-crop 1 800 400 100 50)" in fake.last()
    rep = run("gimp.crop_image", {"x": 500, "y": 0, "width": 800, "height": 400})
    assert rep["error"]["code"] == "bad_argument" and "past the image's edge" in rep["error"]["message"]


def test_add_text_layer(fake):
    rep = run("gimp.add_text_layer", {"text": 'Big "Day" Out', "x": 60, "y": 40, "size": 72, "color": "yellow",
                                      "font": "Sans-serif Bold"})
    assert rep["ok"], rep
    p = fake.last()
    assert '(gimp-text-layer-new 1 "Big \\"Day\\" Out" "Sans-serif Bold" 72 UNIT-PIXEL)' in p
    assert "(gimp-layer-set-offsets l 60 40)" in p and "(gimp-text-layer-set-color l '(255 255 0))" in p
    assert "gimp-item-set-name" not in p   # GIMP names a text layer after its text
    assert rep["receipt"]["summary"] == "Added a text layer 'Big \"Day\" Out' to thumb_raw.png at 60,40 (72 px, #FFFF00)."


def test_adjust_colors(fake):
    rep = run("gimp.adjust_colors", {"layer": "Background", "brightness": 40, "saturation": -20})
    assert rep["ok"], rep
    p = fake.last()
    assert "(gimp-drawable-brightness-contrast 2 0.315 0)" in p
    assert "(gimp-drawable-hue-saturation 2 HUE-RANGE-ALL 0 0 -20 0)" in p
    assert rep["receipt"]["summary"] == "Adjusted layer Background of thumb_raw.png: brightness +40, saturation -20."
    run("gimp.adjust_colors", {"layer": "Background", "levels_black": 10, "levels_white": 240, "levels_gamma": 1.2})
    assert "(gimp-drawable-levels 2 HISTOGRAM-VALUE 0.0392 0.9412 TRUE 1.2 0 1 TRUE)" in fake.last()
    assert run("gimp.adjust_colors", {"layer": "Big Day Out", "contrast": 10})["error"]["code"] == "bad_argument"
    assert run("gimp.adjust_colors", {"layer": "Background"})["error"]["code"] == "bad_argument"
    assert run("gimp.adjust_colors", {"brightness": 300})["error"]["code"] == "bad_argument"


def test_edit_layer_actions(fake):
    run("gimp.edit_layer", {"action": "flip_horizontal"})
    assert "(gimp-image-flip 1 ORIENTATION-HORIZONTAL)" in fake.last()
    run("gimp.edit_layer", {"action": "rotate_90"})
    assert "(gimp-image-rotate 1 ROTATE-90)" in fake.last()
    run("gimp.edit_layer", {"action": "flip vertical", "layer": "Big Day Out"})
    assert "(gimp-item-transform-flip-simple 3 ORIENTATION-VERTICAL TRUE 0)" in fake.last()
    rep = run("gimp.edit_layer", {"action": "move", "layer": "Big Day Out", "x": 40, "y": 500})
    assert "(gimp-layer-set-offsets 3 40 500)" in fake.last()
    assert rep["receipt"]["summary"] == "Moved layer Big Day Out so its top-left corner is at 40,500."
    run("gimp.edit_layer", {"action": "center", "layer": "Big Day Out"})
    assert "(gimp-layer-set-offsets 3 300 260)" in fake.last()
    run("gimp.edit_layer", {"action": "fill", "layer": "Background", "color": "#00C000"})
    p = fake.last()
    assert "(gimp-context-set-foreground '(0 192 0))" in p and "(gimp-drawable-edit-fill 2 FILL-FOREGROUND)" in p
    run("gimp.edit_layer", {"action": "fill", "layer": "Big Day Out", "color": "black"})
    assert "(gimp-text-layer-set-color 3 '(0 0 0))" in fake.last()
    assert run("gimp.edit_layer", {"action": "shear"})["error"]["code"] == "bad_argument"
    assert run("gimp.edit_layer", {"action": "move", "layer": "Background"})["error"]["code"] == "bad_argument"


def test_color_to_alpha_is_an_edit_layer_action(fake):
    rep = run("gimp.edit_layer", {"action": "color_to_alpha", "color": "white", "layer": "Background"})
    assert rep["ok"] and "(plug-in-colortoalpha RUN-NONINTERACTIVE 1 2 '(255 255 255))" in fake.last()
    assert "(gimp-layer-add-alpha 2)" in fake.last()
    assert "(gimp-image-undo-group-start 1)" in fake.last()
    assert rep["receipt"]["summary"] == "Made #FFFFFF see-through in layer Background of thumb_raw.png."
    bad = run("gimp.edit_layer", {"action": "color_to_alpha", "color": "white", "layer": "Big Day Out"})
    assert bad["error"]["code"] == "bad_argument"
    assert run("gimp.edit_layer", {"action": "color_to_alpha", "layer": "Background"})["error"]["code"] == \
        "bad_argument"


def test_move_takes_one_axis_and_keeps_the_other(fake):
    # e2dd0213: "move it to the left" names x only; y stays the layer's own (60,40 here)
    rep = run("gimp.edit_layer", {"action": "move", "layer": "Big Day Out", "x": 10})
    assert "(gimp-layer-set-offsets 3 10 40)" in fake.last()
    assert rep["receipt"]["summary"] == "Moved layer Big Day Out so its left edge is at x 10."
    rep = run("gimp.edit_layer", {"action": "move", "layer": "Big Day Out", "y": 0})
    assert "(gimp-layer-set-offsets 3 60 0)" in fake.last()
    assert rep["receipt"]["summary"] == "Moved layer Big Day Out so its top edge is at y 0."


def test_new_layer_is_an_edit_layer_action(fake):
    # b148e375: Layer > New Layer, the image's size, above the active layer
    rep = run("gimp.edit_layer", {"action": "new", "layer": "Square"})
    p = fake.last()
    assert rep["ok"], rep
    assert '(gimp-layer-new 1 1000 600 (+ 1 (* 2 (car (gimp-image-base-type 1)))) "Square" 100 LAYER-MODE-NORMAL)' in p
    assert "(gimp-image-insert-layer 1 l 0 -1)" in p and "(gimp-drawable-fill l FILL-TRANSPARENT)" in p
    assert "(gimp-image-set-active-layer 1 l)" in p and "(gimp-image-undo-group-start 1)" in p
    assert rep["receipt"]["summary"] == "Added a new layer Square to thumb_raw.png (see-through)."
    rep = run("gimp.edit_layer", {"action": "new", "layer": "Lower third", "color": "#202020"})
    assert "(gimp-context-set-foreground '(32 32 32)) (gimp-drawable-fill l FILL-FOREGROUND)" in fake.last()
    assert rep["receipt"]["summary"] == "Added a new layer Lower third to thumb_raw.png (filled with #202020)."
    n = len(fake.programs)
    assert run("gimp.edit_layer", {"action": "new"})["error"]["code"] == "bad_argument"
    assert run("gimp.edit_layer", {"action": "new", "layer": "background"})["error"]["code"] == "bad_argument"
    assert run("gimp.edit_layer", {"action": "new", "layer": "Sq", "x": 4})["error"]["code"] == "bad_argument"
    assert not any("gimp-layer-new" in p for p in fake.programs[n:])


def test_agent_facing_errors_carry_no_counts_and_no_window_titles(tmp_path, monkeypatch):
    # an ambiguity says "more than one", a dialog's title stays out of the message
    imgs = [{"id": 1, "name": "a.png", "filename": "/x/a.png"}, {"id": 2, "name": "a.png", "filename": "/y/a.png"},
            {"id": 3, "name": "b.png", "filename": "/y/b.png"}]
    for name in (None, "a.png"):
        with pytest.raises(g.OpError) as e:
            g.find_image(imgs, name)
        assert e.value.code == "ambiguous" and not re.search(r"\d", e.value.message)
    with pytest.raises(g.OpError) as e:
        g.find_layer([{"id": 1, "name": "Logo"}, {"id": 2, "name": "logo"}], "logo")
    assert not re.search(r"\d", e.value.message)

    class Down(object):
        def up(self):
            return False
    monkeypatch.setattr(g, "LINK", Down())
    monkeypatch.setattr(g, "gimp_dialogs", lambda: ["Image Recovery", "Convert to RGB Working Space?"])
    monkeypatch.setattr(g, "gimp_running", lambda: True)
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: type("P", (), {"returncode": 0, "stdout": "",
                                                                            "stderr": ""})())
    with pytest.raises(g.OpError) as e:
        g.start_server(wait_s=0.01)
    assert e.value.message == "GIMP shows a dialog and is not ready"
    assert e.value.extra["detail"]["dialogs"][0] == "Image Recovery"


def test_undo_is_an_agent_tool():
    """2026-10-21: a wrong crop could not be taken back, so Edit, Undo is the agent's gimp_undo."""
    rows = {r["name"]: r for r in core.op_table()}
    assert rows["gimp.undo"]["internal"] is False


def test_convert_mode(fake, tmp_path):
    rep = run("gimp.convert_mode", {"mode": "indexed"})
    assert rep["ok"] and "(gimp-image-convert-indexed 1 0 0 255 FALSE TRUE \"\")" in fake.last()
    assert "(gimp-image-undo-group-start 1)" in fake.last()
    assert rep["receipt"]["summary"] == "Converted thumb_raw.png to Indexed mode with at most 255 colours."
    run("gimp.convert_mode", {"mode": "Palette", "colors": 16})
    assert "(gimp-image-convert-indexed 1 0 0 16 FALSE TRUE" in fake.last()
    run("gimp.convert_mode", {"mode": "greyscale"})
    assert "(gimp-image-convert-grayscale 1)" in fake.last()
    assert run("gimp.convert_mode", {"mode": "cmyk"})["error"]["code"] == "bad_argument"
    assert run("gimp.convert_mode", {"mode": "rgb", "colors": 8})["error"]["code"] == "bad_argument"
    assert run("gimp.convert_mode", {"mode": "indexed", "colors": 1})["error"]["code"] == "bad_argument"
    # the image is already RGB (base type 0, GIMP's eighth image field): nothing is sent
    fake.images = '((1 "[thumb_raw] (imported)" "%s" 1000 600 0 2 0))' % (tmp_path / "thumb_raw.png")
    n = len(fake.programs)
    rep = run("gimp.convert_mode", {"mode": "RGB"})
    assert rep["ok"] and "already in RGB mode" in rep["receipt"]["summary"]
    assert not any("convert" in p for p in fake.programs[n:])


class FakeDesk(object):
    """shared desktop helpers (audacity.py) as the GIMP undo uses them."""

    def __init__(self, front=99, refuse=False):
        self.front, self.refuse, self.calls = front, refuse, []

    def bring_to_front(self, wid, what):
        self.calls.append(("front", wid))
        if self.refuse:
            raise g.OpError("app_error", "%s did not come to the front, so nothing was pressed" % what, effect="none")
        prev, self.front = self.front, wid
        return prev

    def press_in(self, wid, combo, what):
        assert self.front == wid, "a key outside the target window"
        self.calls.append(("key", wid, combo))

    def give_front_back(self, prev, raised):
        self.calls.append(("back", prev))
        self.front = prev
        return True


def test_undo_presses_only_into_the_images_own_window_and_gives_the_front_back(fake, monkeypatch):
    t = "*[thumb_raw] (imported)-1.0 (RGB color 8-bit gamma integer, GIMP built-in sRGB, 2 layers) 1000x600 - GIMP"
    monkeypatch.setattr(g, "_gimp_window", lambda img=None: {"id": 7, "title": t, "rect": [0, 0, 1920, 1080]})
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    desk = FakeDesk()
    monkeypatch.setattr(g, "_desk", lambda: desk)
    rep = run("gimp.undo", {})
    assert rep["ok"] and desk.calls == [("front", 7), ("key", 7, "ctrl+z"), ("back", 99)]
    desk2 = FakeDesk(refuse=True)
    monkeypatch.setattr(g, "_desk", lambda: desk2)
    rep = run("gimp.undo", {})
    assert rep["error"]["code"] == "app_error" and rep["effect"] == "none"
    assert not [c for c in desk2.calls if c[0] == "key"]
    # the window shows another image: refused before any key
    other = t.replace("-1.0 (", "-4.0 (")
    monkeypatch.setattr(g, "_gimp_window", lambda img=None: {"id": 7, "title": other, "rect": [0, 0, 1920, 1080]})
    desk3 = FakeDesk()
    monkeypatch.setattr(g, "_desk", lambda: desk3)
    rep = run("gimp.undo", {})
    assert rep["error"]["code"] == "unavailable" and desk3.calls == []


def test_export_formats_sizes_and_xcf(fake, tmp_path):
    out = tmp_path / "thumb.png"
    rep = run("gimp.export_image", {"path": str(out)})
    assert rep["ok"] and out.exists() and "file-png-save-defaults" in fake.last()
    assert "gimp-image-merge-visible-layers dup CLIP-TO-IMAGE" in fake.last() and "(gimp-image-delete dup)" in fake.last()
    rep = run("gimp.export_image", {"path": str(tmp_path / "thumb.jpg"), "width": 1280, "quality": 85})
    p = fake.last()
    assert "gimp-image-flatten dup" in p and "(gimp-image-scale dup 1280 768)" in p and " 0.85 " in p
    assert rep["receipt"]["summary"].endswith("at 1280 x 768 (quality 85).")
    rep = run("gimp.export_image", {"path": str(tmp_path / "keep.xcf")})
    p = fake.last()
    assert "gimp-xcf-save" in p and "gimp-image-set-filename" in p and "gimp-image-clean-all" in p
    assert run("gimp.export_image", {"path": str(tmp_path / "x.xcf"), "width": 10})["error"]["code"] == "bad_argument"
    assert run("gimp.export_image", {"path": str(tmp_path / "x.svg")})["error"]["code"] == "bad_argument"
    assert run("gimp.export_image", {"path": "/no/such/dir/x.png"})["error"]["code"] == "not_found"


def test_open_image(fake, tmp_path):
    rep = run("gimp.open_image", {"path": fake.images.split('"')[3]})
    assert rep["receipt"]["summary"] == "thumb_raw.png is already open in GIMP."
    other = tmp_path / "logo.png"
    other.write_bytes(b"png")
    rep = run("gimp.open_image", {"path": str(other)})
    assert rep["ok"] and "gimp-file-load RUN-NONINTERACTIVE" in fake.last() and "gimp-display-new" in fake.last()
    assert run("gimp.open_image", {"path": str(tmp_path / "none.png")})["error"]["code"] == "not_found"
    assert run("gimp.open_image", {"path": "thumb.png"})["error"]["code"] == "bad_argument"


def test_a_failed_program_is_an_app_error(fake):
    fake.reply["gimp-image-crop"] = (0, '("CUW-ERROR" "Procedure execution failed")')
    rep = run("gimp.crop_image", {"x": 0, "y": 0, "width": 10, "height": 10})
    assert rep["error"]["code"] == "app_error" and rep["effect"] == "unknown"
    fake.reply["gimp-image-crop"] = (1, "Error: eval: unbound variable")
    assert run("gimp.crop_image", {"x": 0, "y": 0, "width": 10, "height": 10})["error"]["code"] == "app_error"


def test_no_gimp_no_server(monkeypatch):
    class Down(object):
        def up(self):
            return False

        def raw(self, code, timeout=20.0):
            raise ConnectionRefusedError("refused")
    monkeypatch.setattr(g, "LINK", Down())
    monkeypatch.setattr(g, "gimp_running", lambda: False)
    rep = run("gimp.crop_image", {"x": 0, "y": 0, "width": 10, "height": 10})
    assert rep["error"]["code"] == "unavailable" and "GIMP is not open" in rep["error"]["message"]


def test_receipts_are_receipts(fake):
    rep = run("gimp.edit_layer", {"action": "center", "layer": "Big Day Out"})
    assert set(rep["receipt"]) == {"summary", "id"} and re.match(r"^gimp-[0-9a-f]{6}$", rep["receipt"]["id"])
    snap = run("gimp.snapshot", {})
    assert snap["ok"] and snap["receipt"]["images"][0]["layers"][0]["text"] == "Big Day Out"
    assert core.DEFAULT.ops["gimp.snapshot"].internal


# == locate's geometry
def _dashed_box(w, h, box):
    import numpy as np
    a = np.full((h, w, 3), 90, dtype="int16")
    x0, y0, x1, y1 = box
    for x in range(x0, x1 + 1):
        c = (255, 255, 0) if (x // 4) % 2 == 0 else (0, 0, 0)
        a[y0, x] = c
        a[y1, x] = c
    for y in range(y0, y1 + 1):
        c = (255, 255, 0) if (y // 4) % 2 == 0 else (0, 0, 0)
        a[y, x0] = c
        a[y, x1] = c
    return a


def test_find_boundary_numpy_and_plain():
    a = _dashed_box(200, 150, (20, 30, 179, 129))
    assert g.find_boundary(a, 200, 150) == (20, 30, 179, 129)
    plain = lambda x, y: tuple(int(v) for v in a[y, x])  # noqa: E731
    assert g.find_boundary(plain, 200, 150) == (20, 30, 179, 129)
    import numpy as np
    assert g.find_boundary(np.full((50, 50, 3), 90, dtype="int16"), 50, 50) is None


def test_image_to_screen_maps_through_the_layer_box():
    lay = {"x": 0, "y": 0, "width": 1000, "height": 600}
    sx, sy, zx, zy = g.image_to_screen((100, 200, 599, 499), lay, 500, 300)
    assert (sx, sy) == (350.0, 350.0) and zx == pytest.approx(0.5)
    off = {"x": 60, "y": 40, "width": 400, "height": 80}
    sx, sy, _, _ = g.image_to_screen((130, 220, 329, 259), off, 60, 40)
    assert (sx, sy) == (130.0, 220.0)
