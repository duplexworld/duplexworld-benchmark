# build one call's page with the universal call viewer (tau2.viewer), for any world
"""Build call pages with the universal call viewer.

 <python> harness/scripts/make_call_page.py CALL_DIR [CALL_DIR...]
 <python> harness/scripts/make_call_page.py CALL_DIR --out OUT_DIR --media link # a review copy elsewhere
 <python> harness/scripts/make_call_page.py CALL_DIR --attach manim_replay.mp4=PATH # an extra player

CALL_DIR is a call folder (``<scenario>/<settings label>/<call>``, its ``record`` beside it). The page is written to
``CALL_DIR/page/index.html`` unless ``--out`` is given; with several calls, ``--out`` is a folder that gets one
sub-folder per call. The world is found from the path or the record; ``--world`` overrides. Media the world's builder
made (the smooth replay, the rendering card, the agent's frames) are copied beside the page, or linked with a
relative symlink (``--media link``). Nothing here calls a model or a billed service.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv=None) -> int:
    from tau2.viewer import WORLDS, build_page

    ap = argparse.ArgumentParser(description="Build call pages with the universal call viewer.")
    ap.add_argument("calls", nargs="+", help="call folders")
    ap.add_argument("--out", default=None, help="output folder (default: CALL/page)")
    ap.add_argument("--world", default=None, choices=WORLDS, help="the world, when the path does not say")
    ap.add_argument("--media", default="copy", choices=("copy", "link"), help="copy the media, or link them (relative)")
    ap.add_argument("--attach", action="append", default=[], help="NAME=PATH: an extra video player beside the main one")
    ap.add_argument("--back", default=None, help="a relative link back to the list of calls")
    args = ap.parse_args(argv)
    attach = dict(a.split("=", 1) for a in args.attach)
    bad = 0
    for c in args.calls:
        d = Path(c)
        out = None
        if args.out:
            out = Path(args.out) / d.name if len(args.calls) > 1 else Path(args.out)
        try:
            print("wrote", build_page(d, out, world=args.world, media=args.media, attach=attach, back=args.back))
        except Exception as exc:  # noqa: BLE001 - one bad call must not stop the rest
            import traceback

            traceback.print_exc()
            print("FAILED %s: %s" % (c, exc), file=sys.stderr)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
