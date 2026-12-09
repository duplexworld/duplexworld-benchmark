# ComputerUseWorld's prompt composition: the world policy with the scenario's app Basics, the filled world guidelines, the lints
"""See ``compose``: ``policy_blanks`` is the harness hook for the agent's side, ``user_values`` the one requested for
the user's side (``call_user_system`` does the same to a rendered text), ``compose`` builds a scenario's two prompts
and checks them, ``world_problems`` checks the world's own prompt files."""

from .compose import (APPS, POLICY_BLANK, USER_FIELDS, Composed, PromptError, call_user_system, call_values, compose,
                      compose_guidelines, compose_policy, policy_blanks, policy_problems, read_basics, scenario_apps,
                      user_text_problems, user_values, user_values_problems, world_problems)

__all__ = ["APPS", "POLICY_BLANK", "USER_FIELDS", "Composed", "PromptError", "call_user_system", "call_values",
           "compose", "compose_guidelines", "compose_policy", "policy_blanks", "policy_problems", "read_basics",
           "scenario_apps", "user_text_problems", "user_values", "user_values_problems", "world_problems"]
