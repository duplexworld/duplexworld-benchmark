# no event line of a call names the event's own fields twice (paid pool 1: guard 1 crashed 3 calls)
"""Paid calls skill_live_x01_a, x02_a and x05_a ended in ``ended: error``: the driver tried a move with no
word of the assistant's for it, guard 1 (src/cardrive/driver_moves.py) refused it, and the event line for that,
``self._event(t, "driver_move_refused",..., kind=...)``, gave ``kind`` twice. ``_event(t, kind, **kw)`` owns ``t`` and
``kind``, so no call may pass them again as keywords. Checked over the source, so a new event line cannot bring it back."""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "cardrive"


def test_no_event_call_passes_t_or_kind_as_a_keyword():
    bad = []
    for f in sorted(SRC.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_event":
                for kw in node.keywords:
                    if kw.arg in ("t", "kind"):
                        bad.append(f"{f.name}:{node.lineno} {kw.arg}=")
    assert not bad, bad
