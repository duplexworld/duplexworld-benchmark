# tests of FrameGuard: the user never sees a new email's row before the agent mentions it
"""Frames before an email pop-up pass; after it they are held until the email arrived and its rows were located
after that, then painted over. Real JPEG frames, no harness."""

import io
from types import SimpleNamespace

from PIL import Image

from computeruseworld.user.frames import FrameGuard, paint_boxes


def _jpeg(color=(250, 250, 250), size=(384, 216), stripe=None):
    img = Image.new("RGB", size, color)
    if stripe is not None:  # text-like lines where the new message's row would be
        x0, y0, x1, y1 = stripe
        for x in range(x0, x1):
            for y in range(y0, y1):
                if (x // 3 + y) % 2 == 0:
                    img.putpixel((x, y), (20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def _frame(seq, t, **kw):
    return SimpleNamespace(seq=seq, t_capture=t, jpeg=_jpeg(**kw), changed_vs_prev=True)


def _region(box, visible=True):
    return SimpleNamespace(box_norm=box, visible=visible, aim_px=(1, 1) if visible else None)


MASKS = {"victor_returned": ("mask:victor_returned:row", "mask:victor_returned:folder")}


def test_frames_pass_until_a_pop_up_is_asked_for():
    g = FrameGuard(MASKS)
    f = _frame(0, 1.0)
    assert g.offer(f) is f
    g.popup_fired("victor_returned", 5.0)
    f2 = _frame(1, 4.0)  # captured before the request
    assert g.offer(f2) is f2
    assert g.stats["passed"] == 2


def test_frames_are_held_until_arrival_and_fresh_regions():
    g = FrameGuard(MASKS, hold_warn_s=4.0)
    before = _frame(0, 1.0)
    g.offer(before)
    g.popup_fired("victor_returned", 5.0)
    assert g.offer(_frame(1, 6.0)) is before  # asked for, not yet arrived
    g.popup_arrived("victor_returned", 6.5)
    # regions located before the arrival do not count
    g.update_regions({"mask:victor_returned:row": _region((400, 200, 700, 230)),
                      "mask:victor_returned:folder": _region((0, 150, 150, 170))}, t=6.0)
    assert g.offer(_frame(2, 8.0)) is before
    assert g.offer(_frame(3, 10.5)) is before
    assert any(r["kind"] == "stuck" for r in g.rows)
    g.update_regions({"mask:victor_returned:row": _region((400, 200, 700, 230)),
                      "mask:victor_returned:folder": _region((0, 150, 150, 170))}, t=7.0)
    out = g.offer(_frame(4, 11.0))
    assert out is not before and out.seq == 4
    assert g.stats["masked"] == 1 and g.stats["held"] == 3


def test_the_row_is_painted_over():
    # the row spans x 40 % to 70 %, y 50 % to 55 % of the screen; the frame has text-like lines exactly there
    w, h = 384, 216
    box = (400, 500, 700, 550)
    stripe = (int(w * 0.4), int(h * 0.5), int(w * 0.7), int(h * 0.55))
    raw = _jpeg(stripe=stripe)

    def spread(data):
        img = Image.open(io.BytesIO(data)).convert("L")
        px = [img.getpixel((x, y)) for x in range(stripe[0] + 2, stripe[2] - 2) for y in range(stripe[1] + 1, stripe[3] - 1)]
        return max(px) - min(px), img

    before, _ = spread(raw)
    after, img = spread(paint_boxes(raw, [box], pad_px=0))
    assert before > 100  # the lines are readable before
    assert after < 25  # one flat colour after (JPEG noise only)
    assert img.getpixel((5, 5)) > 240  # outside the box nothing changed


def test_a_region_not_on_screen_needs_no_paint():
    g = FrameGuard(MASKS)
    g.popup_fired("victor_returned", 5.0)
    g.popup_arrived("victor_returned", 5.3)
    g.update_regions({"mask:victor_returned:row": _region((0, 0, 0, 0), visible=False),
                      "mask:victor_returned:folder": _region((0, 0, 0, 0), visible=False)}, t=5.5)
    f = _frame(1, 6.0)
    assert g.offer(f) is f  # Thunderbird is behind another window: nothing to hide
    assert g.stats["masked"] == 0


def test_a_refused_pop_up_holds_nothing_back():
    g = FrameGuard(MASKS)
    g.offer(_frame(0, 1.0))
    g.popup_fired("victor_returned", 5.0)
    g.popup_failed("victor_returned")
    f = _frame(1, 6.0)
    assert g.offer(f) is f


def test_pop_ups_without_masks_and_a_disabled_guard_pass_everything():
    g = FrameGuard({"banner": ()})
    g.popup_fired("banner", 1.0)
    f = _frame(1, 2.0)
    assert g.offer(f) is f
    off = FrameGuard(MASKS, enabled=False)
    off.popup_fired("victor_returned", 1.0)
    f = _frame(2, 3.0)
    assert off.offer(f) is f


def test_a_frame_without_jpeg_is_ignored():
    g = FrameGuard(MASKS)
    f = _frame(0, 1.0)
    g.offer(f)
    assert g.offer(SimpleNamespace(seq=1, t_capture=2.0, jpeg=b"")) is f


def test_rows_show_what_they_showed_before_the_email_was_asked_for():
    w, h = 384, 216
    stripe = (int(w * 0.4), int(h * 0.5), int(w * 0.7), int(h * 0.55))
    g = FrameGuard(MASKS)  # fill "before" by default
    g.offer(SimpleNamespace(seq=0, t_capture=1.0, jpeg=_jpeg(color=(200, 230, 200)), changed_vs_prev=True))
    g.popup_fired("victor_returned", 5.0)
    g.popup_arrived("victor_returned", 5.2)
    g.update_regions({"mask:victor_returned:row": _region((400, 500, 700, 550)),
                      "mask:victor_returned:folder": _region((0, 0, 0, 0), visible=False)}, t=5.5)
    after = SimpleNamespace(seq=1, t_capture=6.0, jpeg=_jpeg(color=(200, 230, 200), stripe=stripe),
                            changed_vs_prev=True)
    out = g.offer(after)
    img = Image.open(io.BytesIO(out.jpeg)).convert("RGB")
    px = [img.getpixel((x, y)) for x in range(stripe[0] + 2, stripe[2] - 2) for y in range(stripe[1] + 1, stripe[3] - 1)]
    assert min(p[0] for p in px) > 170  # the earlier frame's light background, not the new row's dark text
    assert g.rows[-1]["fill"] == "before"


def test_mean_fill_when_asked():
    g = FrameGuard(MASKS, fill="mean")
    g.offer(_frame(0, 1.0))
    g.popup_fired("victor_returned", 5.0)
    g.popup_arrived("victor_returned", 5.2)
    g.update_regions({"mask:victor_returned:row": _region((400, 500, 700, 550)),
                      "mask:victor_returned:folder": _region((0, 150, 150, 170))}, t=5.5)
    g.offer(_frame(1, 6.0))
    assert g.rows[-1]["kind"] == "masked" and g.rows[-1]["fill"] == "mean"


def test_a_mask_left_out_of_a_full_push_keeps_its_last_box_and_is_logged_stale():
    g = FrameGuard(MASKS)
    g.offer(_frame(0, 1.0))
    g.popup_fired("victor_returned", 5.0)
    g.popup_arrived("victor_returned", 5.3)
    rows = {"mask:victor_returned:row": _region((400, 200, 700, 230)),
            "mask:victor_returned:folder": _region((0, 150, 150, 170))}
    g.update_regions(rows, t=5.5)
    assert g.offer(_frame(1, 6.0)).seq == 1 and g.stats["masked"] == 1
    g.update_regions({"pt:other": _region((1, 1, 2, 2))}, t=7.0)  # a full push without the mask regions
    out = g.offer(_frame(2, 8.0))
    assert out.seq == 2 and g.stats["masked"] == 2 and g.stats["stale"] == 2  # both rows, logged once each
    g.offer(_frame(3, 9.0))
    assert g.stats["stale"] == 2 and [r["region"] for r in g.rows if r["kind"] == "stale"] == [
        "mask:victor_returned:row", "mask:victor_returned:folder"]
    g.update_regions(rows, t=9.5)  # back again: no longer absent
    assert g.summary()["absent"] == {}


def test_a_partial_push_marks_nothing_absent_and_a_never_located_row_still_holds():
    g = FrameGuard(MASKS)
    before = _frame(0, 1.0)
    g.offer(before)
    g.popup_fired("victor_returned", 5.0)
    g.popup_arrived("victor_returned", 5.3)
    g.update_regions({"mask:victor_returned:row": _region((400, 200, 700, 230))}, t=5.5, full=False)
    assert g.summary()["absent"] == {}
    assert g.offer(_frame(1, 6.0)) is before  # the folder row was never located after the arrival
    g.update_regions({"mask:victor_returned:row": _region((400, 200, 700, 230))}, t=6.5)  # full, folder missing
    assert g.offer(_frame(2, 7.0)) is before and "mask:victor_returned:folder" in g.summary()["absent"]
