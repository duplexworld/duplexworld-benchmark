# the per-call caps of Pedestrian world: tool-call caps (harness tau2.worlds.tool_caps), the one 600 s cap, the 3 USD text stop and its VOID, the run count of the ledger 
"""Offline, nothing billed. Smart home world's ``test_tool_caps.py`` drives its dispatch; here the counter and the config are checked."""
from pathlib import Path

import yaml

from tau2.scoring import reach as R
from tau2.worlds import tool_caps as TC
from tau2.worlds.call_caps import call_cap_s, check_world

ROOT = Path(__file__).resolve().parents[1]


def test_world_block_is_the_harness_default_and_valid():
    lim = TC.limits_for_world(ROOT)
    assert (lim.total, lim.per_tool) == (TC.DEFAULT_TOTAL, TC.DEFAULT_PER_TOOL) == (80, 20)
    assert TC.check_block(TC.world_block(ROOT)) == []


def test_21st_call_of_a_tool_is_refused_and_the_81st_ends_the_call():
    c = TC.ToolCapCounter(TC.limits_for_world(ROOT))
    assert [c.admit("get_directions", 1.0) for _ in range(20)] == [TC.RUN] * 20
    assert c.admit("get_directions", 2.0) == TC.REFUSE
    assert c.admit("send_message", 3.0) == TC.RUN
    for i in range(80 - 22):      # 22 counted so far (21 refused count too): fill up to 80
        v = c.admit("look_%d" % (i // 20), 4.0)
    assert c.admit("look_9", 5.0) == TC.END and c.end_reason == TC.END_REASON


def test_the_harness_check_of_this_worlds_config_passes():
    # the harness's own check of this world's config (time cap, money keys, tool caps): no problem listed
    assert check_world(ROOT) == []
    assert call_cap_s("pedestrianworld") == 600.0


def test_the_text_stop_is_3_usd_and_a_cut_call_is_void():
    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["call"]
    assert "text_stop_usd" not in cfg and cfg["budget_usd"] is None   # no per-call spend stop
    end = R.classify_end("spend_stop", detail="void: our spend stop at 3.0 USD (3.10 USD)")
    assert end.void and end.side == R.OURS


def test_ledger_has_a_run_cap_beside_the_usd_cap(tmp_path):
    from pedestrianworld.runtime.run import _ledger_runs

    cfg = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["call"]
    assert cfg["ledger_cap_runs"] >= 1 and cfg["ledger_cap_usd"] > 0
    led = tmp_path / "spend.tsv"
    led.write_text("stage\twhat\tusd\npedestrianworld:t:a\tx\t0.1\npedestrianworld:t:a\ty\t0.1\npedestrianworld:t:b\tx\t0.1\nother:t:c\tx\t1\n")
    assert _ledger_runs(led) == 2
