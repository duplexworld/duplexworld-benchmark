# worlds plug into the harness from any folder (see harness/README.md, "Adding a world")
"""Load a world, resolve a call's settings, and build its prompts and tools::

 from tau2.worlds import find_world, resolve_settings, build_prompts, load_tools, to_gemini
 world = find_world("computeruseworld") # a name under the worlds folder, or a path
 settings = resolve_settings(world, ["zoom=false"]) # world defaults plus overrides
 prompts = build_prompts(world, "task1_scenario1", settings)
 tools = load_tools(world, settings)
 gemini_tools = to_gemini(tools.agent)
"""

from tau2.worlds.keys import load_api_key, persona_voice_id
from tau2.worlds.prompts import Prompts, build_prompts
from tau2.worlds.scenario import (check_scenario_values, fill_blanks, load_scenario_values, parse_scenario,
                                  render_scenario, strip_comments)
from tau2.worlds.settings import (AUDIO_VISUAL, VOICE, experiment_dir, mode, resolve_settings,
                                  settings_label)
from tau2.worlds.tools import (FORMAT, ToolSet, load_tools, to_anthropic, to_gemini, to_openai_chat,
                               to_openai_realtime, to_prompt_block, validate)
from tau2.worlds.world import (HARNESS_ROOT, World, WorldError, activate, find_world, load_world, run_call,
                               run_entry, worlds_dir)

__all__ = [
    "AUDIO_VISUAL", "FORMAT", "HARNESS_ROOT", "Prompts", "ToolSet", "VOICE", "World", "WorldError", "activate",
    "build_prompts", "experiment_dir", "find_world", "load_api_key", "load_tools", "load_world", "mode",
    "check_scenario_values", "fill_blanks", "load_scenario_values", "parse_scenario", "persona_voice_id", "render_scenario", "strip_comments",
    "resolve_settings", "run_call", "run_entry",
    "settings_label", "to_anthropic", "to_gemini", "to_openai_chat", "to_openai_realtime", "to_prompt_block",
    "validate", "worlds_dir",
]
