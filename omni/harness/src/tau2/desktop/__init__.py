# the desktop-VM layer's side of a world: the call, the plot, the user's speech and shared user types
"""What the calc runtime (``tau2.domains.calc``) needs from a desktop-VM world, and what it shares with the world's
user code::

 from tau2.desktop import open_call, activate_call
 call = open_call("computeruseworld", "<scenario>", ["zoom=true"]) # world name or path, scenario, settings
 activate_call(call) # the calc config, tasks and builder now read this world

- ``tau2.desktop.call``: ``DesktopCall`` (world, scenario, settings; prompts, tools, the agent prompt, seeds,
 record folders, the world's hooks) and the process's active call;
- ``tau2.desktop.plot``: the plot schema, its trigger-language compiler and ``load_plot``;
- ``tau2.desktop.tts``: stock line files, persona voice ids, the ElevenLabs and fake TTS backends;
- ``tau2.desktop.types``: ``ResolvedRegion`` and ``UserFrame``, the values the harness hands to the user.
- ``tau2.desktop.app_ops``: a world's own VM-side ops (``desktop.app_ops``: op table and package) in place of
 calc_ops, which ``CalcActionCompiler`` speaks when the world names them; ``desktop.hooks`` (``WORLD_HOOKS``) give
 the agent's tools and the arguments the harness adds, per scenario.
"""

from tau2.desktop.call import (CALL_ENV, HOST_TOOLS, IMAGE_PERCEPTION_TOOLS, PERCEPTION_TOOLS, TEXT_PERCEPTION_TOOLS,
                               DesktopCall, activate_call, active_call, call_from_provenance, deactivate_call,
                               open_call, scenario_ids, world_of_path)

__all__ = [
    "CALL_ENV", "HOST_TOOLS", "IMAGE_PERCEPTION_TOOLS", "PERCEPTION_TOOLS", "TEXT_PERCEPTION_TOOLS", "DesktopCall",
    "activate_call", "active_call", "call_from_provenance", "deactivate_call", "open_call", "scenario_ids",
    "world_of_path",
]
