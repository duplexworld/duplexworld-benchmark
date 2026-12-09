# a hole in the pictures ends a vision call at once (paid skill_live_x17_a: void at 13 s, ran 7 minutes)
"""Paid call skill_live_x17_a: no dashcam picture for 6.1 s from 6.9 s of the call, so the call was void by the hole rule
(src/cardrive/void_rules.py rule 3), and it ran on for 435 s and 1.06 USD. The live loop's watchdog now ends a vision call
once its last dashcam picture is older than the rule's own limit; the rule still names the hole. Read from the source,
as the other live loop guards are: no model is called."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def test_the_watchdog_ends_a_vision_call_on_a_hole():
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    w = src[src.index("async def _watchdog"):src.index("async def _save_audio")]
    assert "self.cfg.get(\"live\") and self.assistant_sees and self._dash_times and now - self._dash_times[-1] > HOLE_END_S" in w
    assert 'self._end("a hole in the pictures")' in w
    assert "from .void_rules import FRAME_GAP_VOID_S as HOLE_END_S" in src


def test_the_end_limit_is_the_void_rule_limit():
    from cardrive import void_rules

    assert void_rules.FRAME_GAP_VOID_S == 5.0


def test_a_pool_may_lower_the_call_cap_never_raise_it():
    src = (ROOT / "src" / "runtime" / "run.py").read_text()
    assert 'cfg["max_call_s"] = min(float(cfg["max_call_s"]), float(os.environ["CALIFORNIAWORLD_MAX_CALL_S"]))' in src
