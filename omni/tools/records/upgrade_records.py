#!/usr/bin/env python3
"""Convert call records made before the rename to the names the current code reads.

    python tools/records/upgrade_records.py <world> <call folder or folder of call folders> [--dry-run]

Loads renames/shared.json and renames/<world>.json (keys: task_ids, files, tokens; any may be missing), then for each
call folder: renames the listed files, replaces tokens and task ids as whole tokens in every .json .jsonl .yaml .yml
.txt .md file (also inside record.tar, rewritten with the same member order), and renames the call folder itself when
its name contains an old task id. Running it twice changes nothing the second time.
A call folder is a folder that has a ``record`` subfolder or a ``record.tar``; a bare .tar path is also accepted.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEXT_EXT = {".json", ".jsonl", ".yaml", ".yml", ".txt", ".md"}


def load_table(world: str, renames_dir: Path = HERE / "renames") -> dict:
    table = {"task_ids": {}, "files": {}, "tokens": {}}
    for name in ("shared", world):
        p = renames_dir / ("%s.json" % name)
        if not p.is_file():
            if name == world and world != "shared":
                print("note: no %s" % p, file=sys.stderr)
            continue
        doc = json.loads(p.read_text())
        for k in table:
            table[k].update(doc.get(k) or {})
    rx = build_regex(table)
    for k in ("task_ids", "tokens"):
        for old, new in table[k].items():
            if old != new and rx and rx.search(new):
                raise SystemExit("rename table is not idempotent: %r -> %r still contains a renamed name" % (old, new))
    return table


def build_regex(table: dict):
    """One pass, longest key first. Task ids may be followed by _ (trial suffix); other tokens may not."""
    parts = []
    for key in sorted(set(table["task_ids"]) | set(table["tokens"]), key=len, reverse=True):
        if key in table["task_ids"]:
            parts.append(r"(?<![A-Za-z0-9])" + re.escape(key) + r"(?![A-Za-z0-9])")
        else:
            parts.append(r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])")
    if not parts:
        return None
    return re.compile("|".join("(?:%s)" % p for p in parts))


class Converter:
    def __init__(self, table: dict):
        self.table = table
        self.map = {**table["tokens"], **table["task_ids"]}
        self.rx = build_regex(table)

    def text(self, s: str) -> str:
        return self.rx.sub(lambda m: self.map[m.group(0)], s) if self.rx else s

    def rename_path(self, rel: str) -> str:
        """A path inside the record with file renames applied (also with the leading record/ left off), then ids."""
        files = self.table["files"]
        if rel in files:
            return files[rel]
        if "record/" + rel in files:
            return files["record/" + rel][len("record/"):] if files["record/" + rel].startswith("record/") else files["record/" + rel]
        return rel

    def bytes(self, name: str, data: bytes) -> bytes:
        if Path(name).suffix.lower() not in TEXT_EXT:
            return data
        try:
            s = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        return self.text(s).encode("utf-8")


def is_call(p: Path) -> bool:
    return p.is_dir() and ((p / "record").is_dir() or (p / "record.tar").is_file())


def find_calls(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    if is_call(root):
        return [root]
    out = []
    for c in sorted(root.iterdir()):
        if c.is_dir():
            out += find_calls(c)
    return out


def convert_tar(conv: Converter, tar_path: Path, dry: bool, log) -> bool:
    members = []
    changed = False
    with tarfile.open(tar_path) as tf:
        for m in tf.getmembers():
            data = tf.extractfile(m).read() if m.isfile() else None
            new_name = conv.rename_path(m.name)
            new_data = conv.bytes(new_name, data) if data is not None else None
            if new_name != m.name:
                log("  tar rename %s -> %s" % (m.name, new_name)); changed = True
            if new_data is not None and new_data != data:
                log("  tar text   %s" % new_name); changed = True
            members.append((m, new_name, new_data))
    if changed and not dry:
        tmp = tar_path.with_name(tar_path.name + ".tmp")
        with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as out:
            for m, name, data in members:
                m.name = name
                if data is not None:
                    m.size = len(data)
                    out.addfile(m, io.BytesIO(data))
                else:
                    out.addfile(m)
        shutil.move(str(tmp), str(tar_path))
    return changed


def convert_call(conv: Converter, call: Path, dry: bool, log) -> Path:
    """Convert one call folder (or a record.tar path); returns its final path."""
    if call.is_file():
        convert_tar(conv, call, dry, log)
        return call
    for old, new in conv.table["files"].items():
        src, dst = call / old, call / new
        if src.exists() and not dst.exists():
            log("  rename %s -> %s" % (old, new))
            if not dry:
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
    for p in sorted(call.rglob("*")):
        if p.is_file() and p.suffix.lower() in TEXT_EXT:
            try:
                s = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            t = conv.text(s)
            if t != s:
                log("  text   %s" % p.relative_to(call))
                if not dry:
                    p.write_text(t, encoding="utf-8")
    if (call / "record.tar").is_file():
        convert_tar(conv, call / "record.tar", dry, log)
    new_name = conv.text(call.name)
    if new_name != call.name:
        dst = call.with_name(new_name)
        log("  folder %s -> %s" % (call.name, new_name))
        if dst.exists():
            print("skip folder rename, exists: %s" % dst, file=sys.stderr)
        elif not dry:
            call.rename(dst)
            return dst
    return call


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("world")
    ap.add_argument("path", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
    ap.add_argument("--renames-dir", type=Path, default=HERE / "renames")
    a = ap.parse_args(argv)
    conv = Converter(load_table(a.world, a.renames_dir))
    calls = find_calls(a.path)
    if not calls:
        print("no call folders under %s" % a.path, file=sys.stderr)
        return 1
    lines = []
    for c in calls:
        mine = []
        convert_call(conv, c, a.dry_run, mine.append)
        if mine:
            print("%s%s" % ("would change " if a.dry_run else "changed ", c))
            print("\n".join(mine))
        lines += mine
    print("%d call folders, %d changes%s" % (len(calls), len(lines), " (dry run)" if a.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
