# GIMP tasks: the first two stage checks read the live picture through the shared helper in the check program
import os
import re
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PIL = pytest.importorskip("PIL")
yaml = pytest.importorskip("yaml")
from PIL import Image  # noqa: E402

W = Path(__file__).resolve().parents[1]

IDS = ["gimp_e1", "gimp_e2", "gimp_e3", "gimp_m5", "gimp_e5", "gimp_h1", "gimp_h2", "gimp_m1", "gimp_m2", "gimp_m3", "gimp_m4"]


@pytest.mark.parametrize("sid", IDS)
def test_every_studio_b_task_checks_stage_one_and_two_on_the_live_picture(sid):
    doc = yaml.safe_load((W / "config/scenarios" / (sid + ".yaml")).read_text())
    for st in doc["stages"][:2]:
        c = st["check"]
        cmds = [x["command"] for x in c.get("all_of", [c]) if x.get("kind") == "command_output"]
        assert cmds and all("live()" in x.split("def flat")[-1] for x in cmds), (sid, st["id"])
        assert all("def live" in x for x in cmds)   # the shared helper is in the program the VM runs
