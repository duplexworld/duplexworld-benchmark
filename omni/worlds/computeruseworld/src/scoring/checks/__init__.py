# the check kinds, one module per kind of state they read (each registers its kinds on import)
"""Stage and rubric check kinds (CONTRACT.md section 11). ``load`` imports every module once, which registers its
kinds in ``registry.KINDS``. docs/SCORING.md lists each kind with its exact semantics."""

_LOADED = False


def load() -> None:
    global _LOADED
    if _LOADED:
        return
    from . import sheets, files, mail, sites, media, studio, conversation  # noqa: F401  (registration on import)
    from . import listening  # noqa: F401  (audio_event_quiet, audio_phrases_kept, audio_segment_iou, audio_gain_vs, audio_fade_out: audacity edits found by listening)
    from . import positional  # noqa: F401  (sheets by position: the SheetsWorld task 1 port)
    from . import iou  # noqa: F401  (media_iou, media_still_in: cuts and stills asked for by what they show, 2026-10-21)
    from . import speech  # noqa: F401  (agent_said, speech_cadence: the extras' speech rubrics)
    from . import code  # noqa: F401  (hidden_tests, http_probe, metric_rerun, unit_state, git_state: the ide rebuild)
    from . import noise  # noqa: F401  (noise_ignored: an N1 background noise taken for the user, 2026-10-28)

    # scoring fix: "any tool that achieved X" (scoring/effects.py): the check modules that match
    # the agent's tool calls get calllog.action_matcher widened to the same effect through another tool. calllog.py
    # is left as it is; fold this into it at the next lock.
    from .. import effects
    for mod in (conversation, speech):
        if not hasattr(mod.action_matcher, "__wrapped__"):
            mod.action_matcher = effects.with_effects(mod.action_matcher)

    _LOADED = True
