# [lab_duplex] new: the lab user's listening sounds and request-timed noises
"""Backchannel words come only from the fixed list per kind (never the same twice in a row), get their tone tag, and
a scenario noise timed to the user's request n (calc_m3's TV, request 2) starts when that request has started."""
import sys
from pathlib import Path

import pytest
import yaml

W = Path(__file__).resolve().parents[1]


def test_backchannel_words_come_from_the_list():
    from computeruseworld.user.lab_user import BC_WORDS, _bc_tone, bc_words

    assert BC_WORDS["agreement"] == ("mm-hm", "okay") and BC_WORDS["reaction"] == ("oh, okay", "great")
    assert BC_WORDS["doubt"] == ("really?",)
    assert bc_words("agreement", "Right") == "mm-hm"           # off the list: the first listed word
    assert bc_words("agreement", "mm-hm", "mm-hm") == "okay"   # never the same twice in a row
    assert bc_words("reaction", "great", "[excited] great") == "oh, okay"  # a tag does not hide a repeat
    assert bc_words("doubt", "Hmm?") == "really?"
    assert _bc_tone("reaction", "great") == "[excited] great" and _bc_tone("doubt", "really?") == "[curious] really?"
    assert _bc_tone("agreement", "okay") == "okay" and _bc_tone("reaction", "oh, okay") == "oh, okay"


