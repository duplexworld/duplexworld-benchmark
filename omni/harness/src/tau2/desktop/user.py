# how the calc builder asks a desktop-VM world for its user, and what that user must do
"""A desktop-VM world builds its own simulated user. The calc builder (stage B10) calls the world's
``desktop.user.builder`` hook with one:class:`UserBuildContext` and runs whatever it returns as the tau2 user,
through the calls:class:`WorldUser` lists.

Optional hooks of the world's ``desktop.user`` section:

- ``plot_slots(seed_slots, sham_flags, task_id) -> dict``: the ``${...}`` values of the world's plot (the
 harness loads the apparatus side of the plot with them; without the hook it uses the seed slots and the sham
 flags);
- ``info(run_config) -> dict | None``: the ``results.json`` ``info.user_info`` fields describing the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from tau2.orchestrator.calc_types import CalcSeeds, UserArmFlags, UserSeedSlots

__all__ = ["UserBuildContext", "WorldUser"]


@dataclass(frozen=True)
class UserBuildContext:
    """Everything a world's user builder gets.

 ``call`` is the ``DesktopCall`` (its ``prompts``, ``tools.user``, settings and world sections); ``cfg`` the
 loaded ``CalcConfig``; ``seed_slots`` the user's allowlisted seed values; ``sham_flags`` the plot's sham
 flags (the ``sham`` setting); ``seeds`` the derived per-episode seeds; ``run_config`` tau2's run config
 (turn-taking thresholds); ``calc_dir`` the record's run directory (the user's own logs go there);
 ``offline`` the all-fake stack (its fakes replace models and TTS) or None; ``distractor_notify_id`` the id
 of a second notification the apparatus was built with, or None.
 """

    call: Any
    cfg: Any
    seed_slots: UserSeedSlots
    sham_flags: UserArmFlags
    seeds: CalcSeeds
    run_config: Any = None
    calc_dir: Optional[Path] = None
    offline: Any = None
    distractor_notify_id: Optional[str] = None


@runtime_checkable
class WorldUser(Protocol):
    """The calls the calc runtime makes on a world's user (besides tau2's streaming user interface).

 ``setup(regions, mask_box_norm=...)`` at pre-loop P5 returns the user half of ``plot_plan.json``;
 ``observe_harness(view, user_frames)`` every tick before the user's turn; ``take_harness_requests``,
 ``take_events`` and ``take_view_records`` drain what the user queued; ``tick_row`` adds the user's
 fields to the tick row; ``plot_log`` is written to ``plot_log.json``; ``is_stop(...)`` and ``stop`` end
 the call (``CalcRuntime.check_required`` checks each is callable). Optional members the runtime looks for: ``bind_budget(gate)``, ``bind_validity(validity)``,
 ``owns_clock``, ``chunk_size``, ``plot`` (the user's plot, checked against the apparatus plot's time scale).
 """

    def setup(self, regions: Any, *, mask_box_norm: Any = None) -> Any: ...

    def observe_harness(self, view: Any, user_frames: Any) -> None: ...

    def take_harness_requests(self) -> list: ...

    def take_events(self) -> list: ...

    def take_view_records(self) -> list: ...

    def tick_row(self) -> Any: ...

    def plot_log(self) -> Any: ...

    def is_stop(self, *args: Any, **kwargs: Any) -> bool: ...

    def stop(self) -> None: ...
