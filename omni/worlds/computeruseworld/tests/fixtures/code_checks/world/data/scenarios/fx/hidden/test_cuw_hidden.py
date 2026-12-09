# the fixture's hidden test
from app import spots_left


def test_full_class_has_no_spots():
    assert spots_left(6, 6) == 0


def test_overbooked_is_zero():
    assert spots_left(6, 7) == 0
