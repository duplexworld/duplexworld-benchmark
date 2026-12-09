# runs INSIDE the VM (python3.10, stdlib only): set keys in an INI-style file, keeping every other line.
"""Set keys in an INI-style settings file (Audacity's audacity.cfg, Shotcut's Shotcut.conf) in place.

Plain words: these apps keep their settings in text files with [Section] headers, and Audacity also writes keys above
the first header. Python's configparser refuses such files, so this edits lines: a key that exists is replaced, a
missing key is added at the end of its section, a missing section is added at the end of the file.

Run: python3 ini_set.py FILE SECTION KEY VALUE [SECTION KEY VALUE...] (SECTION "" is the part above any header)
"""
import os
import re
import sys

_HEADER = re.compile(r"^\s*\[(?P<name>[^\]]*)\]\s*$")


def set_keys(text, items):
    """`text` with each (section, key, value) of `items` set. Pure."""
    lines = text.splitlines()
    for section, key, value in items:
        # the section's line range: [start, end) where start is the first line after its header ("" starts at 0)
        start = end = None
        if section == "":
            start = 0
            end = next((i for i, ln in enumerate(lines) if _HEADER.match(ln)), len(lines))
        else:
            for i, ln in enumerate(lines):
                m = _HEADER.match(ln)
                if m and m.group("name") == section:
                    start = i + 1
                    end = next((j for j in range(i + 1, len(lines)) if _HEADER.match(lines[j])), len(lines))
                    break
        if start is None:
            if lines and lines[-1].strip():
                lines.append("")
            lines += ["[%s]" % section, "%s=%s" % (key, value)]
            continue
        hit = next((i for i in range(start, end) if lines[i].split("=", 1)[0].strip() == key and "=" in lines[i]), None)
        if hit is not None:
            lines[hit] = "%s=%s" % (key, value)
        else:
            ins = end
            while ins > start and not lines[ins - 1].strip():  # before the blank lines that end the section
                ins -= 1
            lines.insert(ins, "%s=%s" % (key, value))
    return "\n".join(lines) + "\n"


def main(argv):
    if len(argv) < 4 or (len(argv) - 1) % 3:
        sys.stderr.write(__doc__)
        return 2
    path = argv[0]
    items = [tuple(argv[i:i + 3]) for i in range(1, len(argv), 3)]
    text = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            text = f.read()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(set_keys(text, items))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
