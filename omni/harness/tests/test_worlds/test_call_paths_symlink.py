# call_paths must read a record under a world whose experiments/ is a symlink to another disk
from pathlib import Path

from tau2.demo.record import call_paths


def test_record_under_symlinked_experiments(tmp_path: Path):
    big = tmp_path / "bigdisk" / "cuw_experiments"
    calc = big / "scenarios" / "calc_e2" / "video_zoom" / "run1" / "record" / "artifacts" / "task_x" / "sim_y" / "calc"
    calc.mkdir(parents=True)
    world = tmp_path / "worlds" / "computeruseworld"
    world.mkdir(parents=True)
    (world / "experiments").symlink_to(big)
    via_link = world / "experiments" / calc.relative_to(big)
    p = call_paths(via_link)
    assert p.world_root == world
    assert (p.scenario, p.label, p.call) == ("calc_e2", "video_zoom", "run1")
    assert p.record == world / "experiments" / "scenarios" / "calc_e2" / "video_zoom" / "run1" / "record"


def test_record_under_plain_experiments(tmp_path: Path):
    calc = tmp_path / "w" / "experiments" / "scenarios" / "s" / "text" / "c" / "record" / "artifacts" / "t" / "sim" / "calc"
    calc.mkdir(parents=True)
    p = call_paths(calc)
    assert p.world_root == tmp_path / "w" and (p.scenario, p.label, p.call) == ("s", "text", "c")
