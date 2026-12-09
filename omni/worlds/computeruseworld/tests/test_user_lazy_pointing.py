# tests of lazy pointing (a media-time target located when the user points, not at P3) and its static note
"""vlc_e3 starts VLC with no media open and its ST1 opens the clip, so its time anchor cannot be located at P3. The
harness defers it (``defer_unready``) and the user locates it when she first points, through the resolver the harness
binds. A fake ``vlc.locate`` stands in for the VM."""

import pytest
from cuw_user_kit import Driver, ScriptedLine, build_user, reply

from computeruseworld.scenario.scenario_files import scenario_file
from computeruseworld.user.plan import UserPlan, check_user_parts
from computeruseworld.user.regions import region_from_locate

SID = "vlc_e3"
REGION = "pt:reel_start"
AFFECTED = ("vlc_e3", "vlc_m1", "vlc_m3", "vlc_h1")


class FakeVlcLocate:
    """The harness's ``resolve_now`` as the user sees it: ``media`` False is VLC with no media (locate raises)."""

    def __init__(self):
        self.media = False
        self.calls = 0

    def __call__(self, region):
        self.calls += 1
        if not self.media:
            return None
        return region_from_locate(region, "vlc", {"rect": [900, 1000, 906, 1010], "visible": True})


def _point_line():
    return ScriptedLine([reply(None, tool=("point_at", {"target": "reel start"}), call_id="p1"),
                         reply("Can you open the clip first?")])


















