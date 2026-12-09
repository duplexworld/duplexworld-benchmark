# the arrival-claim rule of a Pedestrian world task, and its test sentences, checked offline
"""Usage: ``python scripts/check_arrival_said.py [task file or folder ...]`` (default: config/scenarios; any Python with
pyyaml)

**In plain words.** A stop counts only when the assistant actually says the user is there ("you've arrived", "this is
the bank", "Whitcomb Pharmacy is right here on your left"), not when it just says "stop here". Each stage of a task
carries its own `arrival_said` rule and a few sentences that must and must not count (`tests.counts`, `tests.does_not_count`; not `yes` and `no`, which YAML reads as true and false); this
runs them, so a change to a pattern is caught before a call is scored with it.

The rule, the one a scorer applies (``said``): an assistant turn is split into sentences; a sentence claims the
arrival when it matches one of `any` and none of `none` (case ignored). Exit 0 when every test sentence comes out as
written, 1 with a line for each one that does not.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SENT = re.compile(r"(?<=[.!?;])\s+|\n+")


def said(text: str, rule: dict) -> bool:
    """Whether one assistant turn claims the arrival under a stage's `arrival_said` rule."""
    anyr = [re.compile(p, re.I) for p in rule.get("any") or []]
    noner = [re.compile(p, re.I) for p in rule.get("none") or []]
    for s in SENT.split(str(text or "")):
        if s.strip() and any(r.search(s) for r in anyr) and not any(r.search(s) for r in noner):
            return True
    return False


def check(path: Path) -> tuple[int, list[str]]:
    task = yaml.safe_load(path.read_text())
    n, bad = 0, []
    for st in task.get("stages") or []:
        rule = st.get("arrival_said")
        if not rule:
            bad.append(f"{path.name} {st.get('id')}: no arrival_said")
            continue
        for want, key in ((True, "counts"), (False, "does_not_count")):
            if not (rule.get("tests") or {}).get(key):
                bad.append(f"{path.name} {st.get('id')}: no tests.{key}")
            for t in (rule.get("tests") or {}).get(key) or []:
                n += 1
                if said(t, rule) != want:
                    bad.append(f"{path.name} {st['id']}: {t!r} should {'count' if want else 'not count'}")
    return n, bad


def main(args: list[str]) -> int:
    paths = [Path(a) for a in args] or [ROOT / "config" / "scenarios"]
    files = []
    for p in paths:
        files += sorted(p.glob("*.yaml")) if p.is_dir() else [p]
    total, bad = 0, []
    for f in files:
        n, b = check(f)
        total += n
        bad += b
    for line in bad:
        print(line)
    print(f"{total} test sentences in {len(files)} files: {'all as written' if not bad else f'{len(bad)} failures'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
