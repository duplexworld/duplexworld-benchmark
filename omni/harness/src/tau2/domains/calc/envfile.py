# load.env.calcworld for the calc domain only and map key aliases (names only, never values)
"""The calc domain's environment file (C-36).

``load_calc_env`` loads ``<repo>/.env.calcworld`` with python-dotenv (``override=False``: a variable
already set in the shell wins), then copies a few alias names onto the names the calc code and litellm
read, each only when the target is unset or empty:

========================== ===============================================================
target aliases, first set one wins
========================== ===============================================================
GEMINI_API_KEY GOOGLE_API_KEY
AZURE_API_KEY AZURE_OPENAI_API_KEY
AZURE_API_BASE AZURE_OPENAI_ENDPOINT
AZURE_API_VERSION OPENAI_API_VERSION, AZURE_OPENAI_API_VERSION
CALC_LUNA_AZURE_DEPLOYMENT AZURE_OPENAI_LUNA_DEPLOYMENT (generic deployment names are not
 aliased: in the shared env file they name the realtime voice
 deployment, not Luna)
========================== ===============================================================

Then, when ``USER_LLM_MODEL`` is unset, it is set to ``azure/<CALC_LUNA_AZURE_DEPLOYMENT or
gpt-5.6-luna>``, the value ``calc.user.llm`` of the runtime config expands to, so ``user.llm``,
``--user-llm "$USER_LLM_MODEL"`` and ``USER_LLM_MODEL`` agree (``config.check_env_consistency``).

``CALC_ENV_FILE`` overrides the file path; an empty ``CALC_ENV_FILE`` disables the whole step, file,
aliases and default (the tests set it so no test process ever reads the real file). Nothing here prints, logs or returns a value: the
report carries names only.
"""

import os
from collections.abc import MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

from dotenv import dotenv_values, load_dotenv

__all__ = [
    "ALIASES",
    "DEFAULT_ENV_FILE",
    "ENV_FILE_VAR",
    "DEFAULT_LUNA_DEPLOYMENT",
    "EnvLoadReport",
    "apply_aliases",
    "load_calc_env",
]

# src/tau2/domains/calc/envfile.py -> repository root is four levels up
DEFAULT_ENV_FILE: Path = Path(__file__).resolve().parents[4] / ".env.calcworld"
ENV_FILE_VAR = "CALC_ENV_FILE"
# must match the default of ${CALC_LUNA_AZURE_DEPLOYMENT:-...} in the worlds' config/world.yaml calc.user.llm
DEFAULT_LUNA_DEPLOYMENT = "gpt-5.6-luna"

ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("GEMINI_API_KEY", ("GOOGLE_API_KEY",)),
    ("AZURE_API_KEY", ("AZURE_OPENAI_API_KEY",)),
    ("AZURE_API_BASE", ("AZURE_OPENAI_ENDPOINT",)),
    ("AZURE_API_VERSION", ("OPENAI_API_VERSION", "AZURE_OPENAI_API_VERSION")),
    (
        "CALC_LUNA_AZURE_DEPLOYMENT",
        ("AZURE_OPENAI_LUNA_DEPLOYMENT",),
    ),
)


@dataclass
class EnvLoadReport:
    """What ``load_calc_env`` did, by name only (no value, length or prefix is ever kept)."""

    path: Optional[Path]
    found: bool = False
    loaded: list[str] = field(default_factory=list)  # names the file set (not already in the env)
    kept: list[str] = field(default_factory=list)  # names in the file the shell had already set
    aliased: list[tuple[str, str]] = field(default_factory=list)  # (target, alias) copied
    disabled: bool = False  # CALC_ENV_FILE set and empty: nothing was done
    defaulted: list[str] = field(default_factory=list)  # names given their default (USER_LLM_MODEL)


def apply_aliases(env: MutableMapping[str, str]) -> list[tuple[str, str]]:
    """Copy each alias onto its target when the target is unset or empty. Returns (target, alias) pairs."""
    done: list[tuple[str, str]] = []
    for target, aliases in ALIASES:
        if env.get(target):
            continue
        for alias in aliases:
            if env.get(alias):
                env[target] = env[alias]
                done.append((target, alias))
                break
    return done


def _resolve_path(
    path: Optional[Union[str, os.PathLike[str]]], env: MutableMapping[str, str]
) -> Optional[Path]:
    if path is not None:
        return Path(path)
    if ENV_FILE_VAR in env:
        chosen = env[ENV_FILE_VAR]
        return Path(os.path.expanduser(chosen)) if chosen else None
    return DEFAULT_ENV_FILE


def load_calc_env(
    path: Optional[Union[str, os.PathLike[str]]] = None,
    *,
    env: Optional[MutableMapping[str, str]] = None,
) -> EnvLoadReport:
    """Load the calc env file into ``env`` (default ``os.environ``) without overriding, then map aliases.

 Args:
 path: the file; None uses ``$CALC_ENV_FILE`` when set (empty: load nothing), else
 ``<repo>/.env.calcworld``.
 env: the mapping to fill; None is ``os.environ``.

 A missing file is not an error (the shell may already hold every variable); the report says so.
 """
    env = os.environ if env is None else env
    source = _resolve_path(path, env)
    report = EnvLoadReport(path=source)
    if source is None:
        report.disabled = True
        return report
    if source is not None and source.is_file():
        report.found = True
        values = dotenv_values(source)  # parsed for the names; values are never shown
        for name, value in values.items():
            if value is None:
                continue
            (report.kept if name in env else report.loaded).append(name)
        if env is os.environ:
            load_dotenv(source, override=False)
        else:
            for name in report.loaded:
                env[name] = values[name]  # type: ignore[assignment]
    report.aliased = apply_aliases(env)
    if not env.get("USER_LLM_MODEL"):
        deployment = env.get("CALC_LUNA_AZURE_DEPLOYMENT") or DEFAULT_LUNA_DEPLOYMENT
        env["USER_LLM_MODEL"] = f"azure/{deployment}"
        report.defaulted.append("USER_LLM_MODEL")
    return report
