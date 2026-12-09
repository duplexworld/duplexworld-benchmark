# tests of region_from_locate: both rectangle forms, the aim, the not-visible replies
"""Locate replies as the app modules write them, turned into the user's pointer regions."""

import pytest

from computeruseworld.user.regions import XYWH_APPS, region_from_locate, to_resolved


def test_office_reply_is_x_y_width_height():
    # office_uno.locate_result: rect and visible_rect are [x, y, w, h], aim 50 % across and 25 % down
    reply = {"summary": "Sheet1!E1 at ...", "rect": [600, 220, 80, 20], "visible": True,
             "visible_rect": [600, 220, 80, 20], "aim": [640, 225], "center": [640, 230]}
    r = region_from_locate("pt:quantity_column", "calc", reply)
    assert r.visible and r.aim_px == (640, 225)
    assert r.box_px == (600, 220, 680, 240)
    assert r.box_norm == (312, 204, 354, 222)
    assert r.form == "xywh"


def test_corner_reply_of_other_apps():
    # audacity, thunderbird, gimp, vlc, shotcut: rect is [x0, y0, x1, y1], no aim: the centre
    reply = {"summary": "Located 7.0 s on track vo.", "rect": [900, 300, 906, 420], "visible": True}
    r = region_from_locate("pt:x", "audacity", reply)
    assert r.box_px == (900, 300, 906, 420)
    assert r.aim_px == (903, 360)
    assert r.form == "xyxy"


def test_the_aim_settles_a_reply_in_the_other_form():
    # an [x, y, w, h] reply from an app the table says writes corners: read as corners the aim is outside (the box is
    # not even a box), read the other way it is inside
    reply = {"rect": [600, 220, 80, 20], "aim": [640, 225], "visible": True}
    r = region_from_locate("pt:y", "thunderbird", reply)
    assert r.form == "xywh_by_aim"
    assert r.box_px == (600, 220, 680, 240)


def test_rect_form_in_the_reply_wins():
    reply = {"rect": [10, 10, 50, 50], "rect_form": "xyxy", "visible": True}
    assert region_from_locate("a", "calc", reply).box_px == (10, 10, 50, 50)


@pytest.mark.parametrize("reply, reason", [
    ({"visible": False, "reason": "covered", "rect": [1, 2, 3, 4]}, "covered"),
    ({"ok": False, "status": "failed", "error": {"code": "not_found", "message": "no such message"}}, "error"),
    ({"summary": "x"}, "no_rect"),
    ({"rect": [2000, 1200, 2100, 1300], "visible": True}, "off_screen"),
    ("not a mapping", "error"),
])
def test_not_visible_replies(reply, reason):
    r = region_from_locate("pt:x", "thunderbird", reply)
    assert not r.visible and r.aim_px is None and r.reason == reason


def test_dispatcher_reply_with_receipt_and_detail():
    reply = {"ok": True, "status": "completed", "receipt": {"summary": "Located.", "rect": [10, 20, 110, 60],
                                                              "visible": True}, "detail": {"window": [0, 0, 1, 1]}}
    r = region_from_locate("mask:p:row", "thunderbird", reply)
    assert r.visible and r.box_px == (10, 20, 110, 60)


def test_the_aim_is_kept_on_screen():
    reply = {"rect": [1900, 1070, 40, 40], "aim": [1930, 1080], "visible": True}
    r = region_from_locate("a", "calc", reply)
    assert r.aim_px == (1919, 1079)
    assert r.box_norm[2] == 1000 and r.box_norm[3] == 1000


def test_to_resolved_for_the_harness():
    r = region_from_locate("pt:q", "calc", {"rect": [600, 220, 80, 20], "aim": [640, 225], "visible": True})
    rr = to_resolved(r)
    assert rr.name == "pt:q" and rr.aim_px == (640, 225) and rr.box_norm == r.box_norm
    with pytest.raises(ValueError):
        to_resolved(region_from_locate("pt:q", "calc", {"visible": False}))
    hidden = to_resolved(region_from_locate("pt:q", "calc", {"visible": False, "reason": "sheet_not_shown"}),
                         allow_hidden=True)
    assert hidden.visible is False and hidden.aim_px is None and hidden.box_norm == (0, 0, 0, 0)


def test_live_calc_locate_replies_of_the_pointing_target():
    """calc.locate's replies measured in a LibreOffice 7.3 container (Sheet1!E1 of BoomerangSales.xlsx,
 the pro_single_1 target; another sheet's cell; a cell far off screen): the aim lands on the Quantity heading."""
    shown = {"summary": "Sheet1!E1 at [425, 121, 84, 18].", "what": "Sheet1!E1", "rect": [425, 121, 84, 18],
             "visible": True, "visible_rect": [425, 121, 84, 18], "center": [467, 130], "aim": [467, 126],
             "window_title": "BoomerangSales.xlsx - LibreOffice Calc", "window_shown": True, "front": None,
             "fully_visible": True, "method": "geometry", "zoom": 100}
    r = region_from_locate("pt:quantity_column", "calc", {"ok": True, "status": "completed", "receipt": shown})
    assert r.visible and r.box_px == (425, 121, 509, 139) and r.aim_px == (467, 126) and r.form == "xywh"
    other = {"rect": None, "visible": False, "visible_rect": None, "aim": None, "reason": "sheet_not_shown"}
    assert region_from_locate("pt:quantity_column", "calc", {"receipt": other}).reason == "sheet_not_shown"
    far = {"rect": [2189, 7303, 84, 18], "visible": False, "visible_rect": None, "aim": None, "reason": "off_screen"}
    assert region_from_locate("pt:quantity_column", "calc", {"receipt": far}).reason == "off_screen"


def test_live_thunderbird_rows_of_a_new_email():
    """thunderbird.locate's replies in Thunderbird 115 container after seminar_rsvp arrived."""
    row = region_from_locate("mask:seminar_rsvp:row", "thunderbird",
                             {"receipt": {"summary": "Located.", "rect": [287, 423, 587, 469], "visible": True}})
    folder = region_from_locate("mask:seminar_rsvp:folder", "thunderbird",
                                {"receipt": {"summary": "Located.", "rect": [52, 138, 280, 164], "visible": True}})
    assert row.box_px == (287, 423, 587, 469) and row.form == "xyxy" and row.box_norm == (149, 392, 306, 434)
    assert folder.box_norm == (27, 128, 146, 152)


def test_the_xywh_apps_are_the_office_apps_and_chrome():
    assert XYWH_APPS == {"calc", "writer", "impress", "chrome"}
