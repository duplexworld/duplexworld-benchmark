# the player speaks in her own words. gpt-5.6-luna (the benchmark's user model) writes each
# line from the scenario, the call so far and what is happening in her game; the scenario's beats only say WHAT she
# gets across next (before this, the beat's instruction text itself was spoken: "Ask what will happen if ...").
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent

RULES = """Write your next line exactly as you would say it out loud on the call, and nothing else.
How people actually talk while they play:
- Short and casual: usually one sentence, sometimes two. Contractions, "so", "wait", "like", half-finished thoughts are fine.
- Your move says WHAT to get across. Never reuse its wording.
  (move "ask what will happen if you carry on with this one" -> "And if I just keep going with it, what, I lose the lot?")
- React to what the copilot just said when that is natural ("oh, okay", "huh, really?", "nice"), then your bit.
- Stay true to your game right now: what you are holding and what you just did.
- If the copilot has ALREADY answered what your move asks, you must not ask it again. Say what a person would say
  instead: check you got it right, or push one step further on the same thing ("so the stone one's fine for all of it?").
- Your notes are things you may bring up once. The copilot can read your whole inventory and you cannot: once it
  has checked and answered, believe it and move on; do not argue the same point again.
- Never mention Minecraft by name, never say "copilot", no stage directions, no quotes, no speaker name, no dashes."""


class LLMPlayer:
    """``line(move, history, game, cutting_in)`` -> what she says. ``history``: [(who, text)] as she heard it."""

    def __init__(self, scn: Any, mode: str = "audio_visual", backend: Any = None) -> None:
        up = scn.user_prompt[mode]
        guide = "\n".join([f"Role: {up.get('role', '')}", f"Goal: {up.get('goal', '')}"]
                          + [f"- {f}" for f in up.get("facts", [])] + [f"- {n}" for n in up.get("notes", [])])
        # The role-play prompt goes in the SYSTEM role: pasted into a user message, Azure's jailbreak shield blocks it.
        self.system = (ROOT / "prompts" / "system" / "user_system.md").read_text().replace("{world_guidelines}", guide)
        if backend is None:
            from .models import build_user_backend
            backend = build_user_backend()
        self.backend = backend
        self.lines: list = []

    def line(self, move: str, history: list, game: str = "", cutting_in: Optional[str] = None) -> str:
        convo = "\n".join(f"{'YOU' if w == 'player' else 'COPILOT'}: {t}" for w, t in history) or \
            "(nothing yet: you open the call with a quick hello and what you want)"
        task = f"The call so far:\n{convo}\n\n"
        if game:
            task += f"In your game right now: {game}\n"
        if cutting_in:
            task += (f"You are cutting in over the copilot because what it just said sounds wrong to you ({cutting_in}). "
                     "Start with a quick interruption like \"wait\" or \"hang on\".\n")
        task += f"Your next move: {move}\n\n{RULES}"
        text = ""
        for _ in range(2):
            try:
                rep = self.backend.chat([{"role": "system", "content": self.system}, {"role": "user", "content": task}], [])
                text = (rep.get("text") or "").strip()
            except Exception as e:  # noqa: BLE001
                text = ""
                err = repr(e)[:200]
            if text:
                break
        if not text:   # the model failed: say the move itself rather than nothing (logged)
            self.lines.append({"move": move, "text": move, "fallback": True, "error": locals().get("err")})
            return move[0].upper() + move[1:] + ("" if move.endswith("?") else "?")
        text = _clean(text)
        self.lines.append({"move": move, "game": game, "text": text})
        return text


def _clean(t: str) -> str:
    t = t.strip().strip('"').strip("“”").strip()
    t = re.sub(r"^(YOU|PLAYER|ME)\s*:\s*", "", t, flags=re.I)
    t = re.sub(r"\s*[—–]\s*|\s+-\s+", ", ", t)   # dashes read as pauses by the TTS; commas instead
    t = re.sub(r"\s*\*[^*]+\*\s*", " ", t).strip()          # *stage directions*
    return re.sub(r"\s{2,}", " ", t)
