# [lab_duplex] new: scenario noises started by the call, not a clock (2026-11-04 and)
"""calc_m3's TV waits until the user's second stage request starts (``at_user_request: 2``): it never plays before,
then starts at the given time with its start and end events, once only. ``trigger: user`` noises (turned on by the
user's play_sound) work the same way through ``NoisePlan.trigger``."""
import copy
from pathlib import Path

import yaml

from tau2.desktop.noise_cues import NoisePlan

W = Path(__file__).resolve().parents[1]


def _doc():
    return yaml.safe_load((W / "config/scenarios/calc_m3.yaml").read_text())




