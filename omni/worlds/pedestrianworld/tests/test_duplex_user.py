# the listening walker's config (src/call/duplex_user.py): on by default with backchannels, the parts this world has not built refused
import pytest
import yaml
from pathlib import Path

from pedestrianworld.call.duplex_user import DuplexConfig, build_duplex_user

ROOT = Path(__file__).resolve().parents[1]


def test_world_config_turns_backchannels_on():
    d = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["duplex"]
    cfg = DuplexConfig.from_dict(d)
    assert cfg.enabled and cfg.backchannel and cfg.filler and cfg.cut_in and cfg.yield_on_overlap
    du = build_duplex_user(d, fake=True)
    assert du is not None and du.ears_kind() == "stub" and du.aux_kind() == "stub"
    assert build_duplex_user(d, fake=False).ears_kind() == "vap"


def test_off_and_unknown_keys():
    assert build_duplex_user({"enabled": False}, fake=True) is None
    assert DuplexConfig.from_dict({"cut_in": True}).cut_in   # cut-in and yield are built
    with pytest.raises(ValueError):
        DuplexConfig.from_dict({"nonsense": 1})
