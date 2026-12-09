# lock a batch to one harness fingerprint, and check that a batch's records all ran on one
"""Lock a paid batch to the code it starts on, and check afterwards that its calls all ran on that code.

 python scripts/harness_lock.py lock --who "name, what the batch is"
 prints ``export CALIFORNIAWORLD_HARNESS_LOCK=<fingerprint>`` and appends a row to ``experiments/harness_locks.tsv`` (the
 time, the fingerprint, git HEAD, whether the tree was clean, who asked)
 python scripts/harness_lock.py check <record dirs...>
 lists each record's fingerprint (from its record/harness.json) and says whether the batch is mixed; exits 1
 when it is mixed or a record has no fingerprint

See src/californiaworld/harness_version.py. Nothing here touches the network.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from californiaworld.harness_version import LOCK_ENV, fingerprint  # noqa: E402
from californiaworld.repo import ROOT, git  # noqa: E402

LOG = ROOT / "experiments" / "harness_locks.tsv"


def lock(who: str, log: Path = LOG) -> str:
    fp, _ = fingerprint()
    head = git("rev-parse", "--short", "HEAD") or "none"
    clean = "clean" if not git("status", "--porcelain") else "uncommitted changes"
    row = "\t".join([time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), fp, head, clean, who.replace("\t", " ").replace("|", "/")])
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(row + "\n")
    if clean != "clean":
        print("note: the tree has uncommitted changes; commit before a paid batch", file=sys.stderr)
    return f"export {LOCK_ENV}={fp}"


def record_of(d: Path) -> Path:
    """A call's record folder, given it or the run folder above it."""
    return d / "record" if (d / "record").is_dir() else d


def check(dirs: list) -> int:
    seen: dict = {}
    for d in dirs:
        f = record_of(Path(d)) / "harness.json"
        fp = json.loads(f.read_text())["fingerprint"] if f.is_file() else None
        seen.setdefault(fp, []).append(str(d))
        print(f"{fp or 'none (no harness.json)'}  {d}")
    known = [k for k in seen if k]
    if len(known) > 1:
        print(f"MIXED: {len(known)} fingerprints in {len(dirs)} records: " + ", ".join(f"{k} ({len(seen[k])})" for k in known))
    elif None in seen:
        print(f"UNKNOWN: {len(seen[None])} of {len(dirs)} records have no fingerprint (from before the lock?)")
    else:
        print(f"one version: all {len(dirs)} records ran on {known[0] if known else 'nothing'}")
    return 1 if len(known) > 1 or None in seen else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lock", help="print the export line for this code and log it in experiments/harness_locks.tsv")
    lk.add_argument("--who", required=True, help="who asked for the batch, and what it is")
    ck = sub.add_parser("check", help="list each record's fingerprint and say whether the batch is mixed")
    ck.add_argument("dirs", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "lock":
        print(lock(a.who))
        return 0
    return check(a.dirs)


if __name__ == "__main__":
    sys.exit(main())
