# ComputerUseWorld's simulated user: SheetsWorld's screen user generalized to any app
"""The user of a ComputerUseWorld call: Tau Voice's voice user plus screen sharing, generalized from SheetsWorld.

- ``settings``: the ``screen_user`` section of ``config/world.yaml`` (every key has a default).
- ``plan``: what a scenario gives the user (point targets, windows, pop-ups, stage requests) and its user tools.
- ``regions``: a ``<app>.locate`` reply turned into the region the user's pointer aims at.
- ``triggers``: when each pop-up goes up (``after_tool_completed``, ``at_user_request``, ``after_stage_reported``).
- ``frames``: the user's own screen frames, with the rows of new emails masked out.
- ``screen_user`` and ``build``: the user class and the harness builder hook.

``plan``, ``regions``, ``triggers`` and ``frames`` import nothing from the harness, so they can be tested and used
alone. See ``docs/USER.md``.
"""
