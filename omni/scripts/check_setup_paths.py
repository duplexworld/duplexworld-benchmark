#!/usr/bin/env python3
"""Check that every package path a setup doc names exists in the package.
 python3 scripts/check_setup_paths.py SETUP.md README.md
Paths under var/ and the model repos cloned during setup are created on the new machine, so they are skipped."""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOP = ("harness/", "worlds/", "baselines/", "scripts/", "config/", "requirements/", "docs/", "metrics/")
MADE_LATER = ("var/", "baselines/DuplexOmni", "baselines/Gander", "baselines/Realtime-Venus", "baselines/MiniCPM-o-Demo",
              "harness/.env.calcworld", "baselines/open_runs/STOP_", "worlds/homeworld/experiments", "worlds/homeworld/var")
pat = re.compile(r"(?<![\w./-])((?:%s)[\w./<>*-]*)" % "|".join(re.escape(t) for t in TOP))
bad, seen = [], 0
for doc in sys.argv[1:] or ["SETUP.md"]:
    base, in_code = "", False
    for n, line in enumerate(open(os.path.join(ROOT, doc), encoding="utf-8"), 1):
        if line.lstrip().startswith("```"):
            in_code, base = not in_code, ""
            continue
        cd = re.match(r"^cd (\S+)\s*(#.*)?$", line.strip()) if in_code else None
        if cd:  # a code block that changes folder: later paths in it are relative to that folder
            base = os.path.normpath(os.path.join(base, cd.group(1))) if cd.group(1) != ".." else os.path.dirname(base)
            base = "" if base in (".", "..") else base
        sub = re.search(r"\(cd (\S+) &&", line)   # a one-line subshell: its paths are relative to that folder
        line_base = os.path.normpath(os.path.join(base, sub.group(1))) if sub else base
        for m in pat.finditer(line):
            p = m.group(1).rstrip(".,:;)`'\"")
            if any(p.startswith(x) for x in MADE_LATER) or any(c in p for c in "<>*"):
                continue
            seen += 1
            if not (os.path.exists(os.path.join(ROOT, p)) or os.path.exists(os.path.join(ROOT, line_base, p))):
                bad.append(f"{doc}:{n}: {p}")
print(f"{seen} paths checked, {len(bad)} missing")
for b in bad:
    print("  MISSING", b)
sys.exit(1 if bad else 0)
