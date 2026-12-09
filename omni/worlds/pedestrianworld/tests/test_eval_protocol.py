# the eval protocol families of the scorer (S state, A action, L language) and the claim as a separate item 
"""Offline, nothing billed. Smart home world's ``test_eval_protocol.py`` also tests its frozen claims and speech ladder; Pedestrian world has
none yet ."""
import os
import shutil
from pathlib import Path

import pytest

from pedestrianworld.call import scoring as SC
from pedestrianworld.call.task import load_task



def test_families_are_the_three_of_the_protocol():
    assert SC.STAGE_FAMILY == "S" and set(SC.CUE_FAMILY.values()) <= {"S", "A", "L"}
    assert SC.CUE_FAMILY["meeting_place_change"] == "A"          # a tool call (send_message) and the destination that stays


