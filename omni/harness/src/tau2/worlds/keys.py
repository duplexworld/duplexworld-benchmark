# copy one API key from a key file into the environment without logging it
"""Keys live in key files outside the repos (for example ``var/keys/openrouter.env``).
``load_api_key`` copies one variable into the environment when the shell has not set it; the value is never
printed or logged. ``$DWO_KEY_FILE`` overrides the file a world names (an empty value disables it).
``persona_voice_id`` (kept for old callers) returns a persona's voice id from ``tau2.user.voices``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import MutableMapping, Optional, Union

KEY_FILE_ENV_VAR = "DWO_KEY_FILE"
VOICE_ID_ENV_PREFIX = "TAU2_VOICE_ID_"


def load_api_key(key_file: Optional[Union[str, os.PathLike]], name: str, *,
                 env: Optional[MutableMapping[str, str]] = None) -> str:
    """Set ``env[name]`` from ``key_file`` unless already set. Returns a status word only: ``already_set``,
 ``loaded``, ``disabled``, ``missing_file`` or ``absent_in_file``."""
    env = os.environ if env is None else env
    if env.get(name):
        return "already_set"
    if KEY_FILE_ENV_VAR in env:
        key_file = env[KEY_FILE_ENV_VAR] or None
    if not key_file:
        return "disabled"
    path = Path(os.path.expanduser(str(key_file)))
    if not path.is_file():
        return "missing_file"
    from dotenv import dotenv_values

    value = dotenv_values(path).get(name)
    if not value:
        return "absent_in_file"
    env[name] = value
    return "loaded"


def persona_voice_id(persona: Optional[str], *, env: Optional[MutableMapping[str, str]] = None) -> str:
    """The ElevenLabs voice id of a Tau Voice persona, from ``$TAU2_VOICE_ID_<PERSONA>`` read now (after any env file
 has loaded). Raises ``WorldError`` when it is not set: upstream's default ids are Sierra's own voices, which other
 ElevenLabs accounts cannot use, so falling back to them only fails later, after other services have started."""
    # voice policy: no voice id is read from the environment any more; the persona is one of
    # tau2.user.voices.PERSONAS (jessica, sarah, roger; None for jessica) and an old per-world name is refused
    from tau2.user import voices as _voices

    return _voices.user_voice(persona)
