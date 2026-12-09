# loader for the frozen metric constants of a world, its config/metrics.yaml (METRICS Section 2)
"""The pre-registered metric constants (a world's ``config/metrics.yaml``, version ``calc-metrics-3``).

The file is frozen before the first Stage 2 episode. Its sha256 goes into every ``metrics.json``
(METRICS Section 2, Section 14 rule 13). Unknown or missing top-level keys are an error, as in the
reference scorer (``cw_metrics_ref.load_cfg``).
"""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Union

import yaml

from tau2.metrics.calc.errors import MetricsConfigError

METRICS_CONFIG_VERSION = "calc-metrics-3"
CFG_KEYS = frozenset(
    {
        "version",
        "time_base",
        "windows",
        "holds",
        "stop_levels",
        "claims",
        "asr_gate",
        "overlay",
        "validity",
        "lexicons",
        "visual_policy",
        "statistics",
        "stage1",
    }
)

PathLike = Union[str, Path]


@dataclass(frozen=True)
class MetricsConfig:
    """The parsed metrics config. Sections are plain dicts keyed exactly as in the YAML file."""

    raw: Mapping[str, Any]
    sha256: str
    path: str
    version: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "version", self.raw["version"])

    @property
    def time_base(self) -> Mapping[str, Any]:
        return self.raw["time_base"]

    @property
    def windows(self) -> Mapping[str, Any]:
        return self.raw["windows"]

    @property
    def holds(self) -> Mapping[str, Any]:
        return self.raw["holds"]

    @property
    def stop_levels(self) -> Mapping[str, Any]:
        return self.raw["stop_levels"]

    @property
    def claims(self) -> Mapping[str, Any]:
        return self.raw["claims"]

    @property
    def asr_gate(self) -> Mapping[str, Any]:
        return self.raw["asr_gate"]

    @property
    def overlay(self) -> Mapping[str, Any]:
        return self.raw["overlay"]

    @property
    def validity(self) -> Mapping[str, Any]:
        return self.raw["validity"]

    @property
    def lexicons(self) -> Mapping[str, Any]:
        return self.raw["lexicons"]

    @property
    def visual_policy(self) -> Mapping[str, Any]:
        return self.raw["visual_policy"]

    @property
    def statistics(self) -> Mapping[str, Any]:
        return self.raw["statistics"]


def metrics_config_path(world: Any = None) -> Path:
    """``<world>/config/metrics.yaml`` of a world (a ``World``, a ``DesktopCall``, a folder), else of the active call."""
    from tau2.desktop.call import DesktopCall, active_call
    from tau2.worlds import World, find_world

    if world is None:
        root = active_call().root
    elif isinstance(world, (World, DesktopCall)):
        root = world.root
    else:
        root = find_world(world).root
    return Path(root) / "config" / "metrics.yaml"


def load_metrics_config(path: Optional[PathLike] = None, *, world: Any = None) -> MetricsConfig:
    """Load and check a metrics config: ``path``, else the world's ``config/metrics.yaml`` (``world``, else the
 active call's).

 Raises:
 MetricsConfigError: unreadable file, a top-level key set other than ``CFG_KEYS``, or a version
 other than ``calc-metrics-3``.
 """
    p = Path(path) if path is not None else metrics_config_path(world)
    try:
        data = p.read_bytes()
        raw = yaml.safe_load(data)
    except (OSError, yaml.YAMLError) as e:
        raise MetricsConfigError(f"cannot read metrics config {p}: {e}") from e
    if not isinstance(raw, dict):
        raise MetricsConfigError(f"metrics config {p} is not a mapping")
    if set(raw) != CFG_KEYS:
        raise MetricsConfigError(
            "metrics_config.yaml: top-level keys %s differ from %s"
            % (sorted(raw), sorted(CFG_KEYS))
        )
    if raw["version"] != METRICS_CONFIG_VERSION:
        raise MetricsConfigError(
            f"metrics_config.yaml version {raw['version']!r}, expected {METRICS_CONFIG_VERSION!r}"
        )
    return MetricsConfig(raw=raw, sha256=hashlib.sha256(data).hexdigest(), path=str(p))
