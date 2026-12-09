#!/usr/bin/env python3
# pack the CUW Bridge Thunderbird add-on (addon/) into cuw-bridge.xpi, byte for byte reproducible
"""Zip ``addon/`` into an.xpi (a zip with manifest.json at its root). Fixed file times and order, so the same
sources always give the same bytes and the same sha256.

 python3 build_xpi.py /tmp/cuw-bridge.xpi # prints the path and its sha256
"""

import hashlib
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.join(HERE, "addon")
ADDON_ID = "cuw-bridge@cuw.test"
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def files(root=ADDON):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.startswith(".") or fn.endswith("~"):
                continue
            full = os.path.join(dirpath, fn)
            out.append((os.path.relpath(full, root).replace(os.sep, "/"), full))
    return sorted(out)


def build(out_path, root=ADDON):
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, full in files(root):
            info = zipfile.ZipInfo(rel, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(full, "rb") as f:
                z.writestr(info, f.read())
    with open(out_path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main(argv):
    out = argv[1] if len(argv) > 1 else os.path.join(os.getcwd(), "cuw-bridge.xpi")
    digest = build(out)
    print("%s %s" % (out, digest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
