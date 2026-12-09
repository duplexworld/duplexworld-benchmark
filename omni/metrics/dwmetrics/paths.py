# every location the metrics use, relative to the package root (config/paths.env and var/, as SETUP.md)
"""Locations, all under the package's var/ folder (scripts/setup_paths.sh links var/<name> to the machine's disks).

 PKG the package root: the folder holding harness/, worlds/, metrics/ and var/
 CUW_RECORDS ComputerUseWorld call records var/runs/computeruseworld/scenarios (env DWM_CUW_RECORDS)
 HOME_RECORDS HomeWorld call records var/runs/homeworld_experiments/scenarios (env DWM_HOME_RECORDS)
 REVIEW metric outputs and pages var/runs/review (env DWM_REVIEW)
 MOS_MODELS DNSMOS and NISQA files var/models/mos (metrics/fetch_models.sh)
An environment variable, when set, replaces the default (a checkout whose records live elsewhere).
model_env points the model caches into var/ unless the caller already set them: HF_HOME (var/hf_cache),
TORCH_HOME (var/cache/torch_hub, UTMOS22 via torch.hub) and UTMOSV2_CHACHE (var/models/utmosv2, UTMOSv2's own
cache variable, spelled as the library spells it).
"""
from __future__ import annotations

import os
from pathlib import Path

PKG = Path(__file__).resolve().parents[2]
VAR = PKG / "var"
CUW_RECORDS = Path(os.getenv("DWM_CUW_RECORDS", str(VAR / "runs/computeruseworld/scenarios")))
HOME_RECORDS = Path(os.getenv("DWM_HOME_RECORDS", str(VAR / "runs/homeworld_experiments/scenarios")))
REVIEW = Path(os.getenv("DWM_REVIEW", str(VAR / "runs/review")))
MOS_MODELS = VAR / "models/mos"


def model_env() -> None:
    os.environ.setdefault("HF_HOME", str(VAR / "hf_cache"))
    os.environ.setdefault("TORCH_HOME", str(VAR / "cache/torch_hub"))
    os.environ.setdefault("UTMOSV2_CHACHE", str(VAR / "models/utmosv2"))


def resolve(p: str | Path) -> Path:
    """A path from a config file: absolute as given, otherwise relative to the package root."""
    p = Path(p)
    return p if p.is_absolute() else PKG / p
