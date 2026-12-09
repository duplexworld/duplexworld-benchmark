# deterministic sha256 seeds for the calc path (harness C-29; USER_SIM Section 12)
"""Process-independent integer seeds.

``derive_seed`` replaces ``seed + hash(task.id) % 1000000`` (``runner/build.py:240``) on the calc path
only: ``hash`` of a ``str`` is salted per process (``PYTHONHASHSEED``), so two runs of the same task
drew different user voices, Luna seeds and TTS seeds. sha256 is stable across processes, machines and
Python versions.

Label conventions (USER_SIM 12, C-29): ``(trial_seed, task_id, seed_id, label)`` for the episode seeds
(see ``tau2.orchestrator.calc_types.CalcSeeds``), ``(trial_seed, task_id, seed_id, "tts", utt_idx)`` for
live TTS, ``("calcworld-stock-v1", key, sha8(text))`` for StockBank renders, and
``(seed_id, task_id, "b2_variant" | "b5_variant") % 3`` for the paraphrase choice (brief.yaml).
"""

import hashlib

__all__ = ["derive_seed"]


def derive_seed(*labels: object) -> int:
    """Return ``int(sha256(":".join(map(str, labels))).hexdigest[:8], 16)`` (C-29, USER_SIM 12).

 The result is in ``[0, 2**32)``. Labels are joined with ":" exactly as the spec writes it, so a label
 that itself contains ":" can collide with a split of it; the spec's label sets contain none.

 Raises:
 ValueError: when called without labels (always a caller bug: every seed in the spec is keyed).
 """
    if not labels:
        raise ValueError("derive_seed needs at least one label")
    return int(hashlib.sha256(":".join(map(str, labels)).encode()).hexdigest()[:8], 16)
