# the fixture project's own test
from app import spots_left


def test_spots_left_never_negative():
    assert spots_left(3, 5) == 0
