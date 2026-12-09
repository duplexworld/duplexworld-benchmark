# runs INSIDE the VM (python3 3.10, pyatspi): shows a dock panel of the running Shotcut through its View menu, over AT-SPI.
"""Show one of Shotcut's panels (default: Notes) the way a user does it, View > Notes, through the accessibility
bus, and report whether the panel is on screen afterwards. Used by build_image.py `layouts`, which then closes
Shotcut so it saves the layout. Prints one JSON line.

Usage: python3 shotcut_layout.py [PANEL]
"""
import json
import os
import sys
import time

os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/%d/bus" % os.getuid())


def find(acc, pred, depth=0, out=None, max_depth=12):
    out = [] if out is None else out
    if acc is None or depth > max_depth:
        return out
    try:
        if pred(acc):
            out.append(acc)
        for i in range(acc.childCount):
            find(acc.getChildAtIndex(i), pred, depth + 1, out, max_depth)
    except Exception:  # noqa: BLE001 - a node can vanish while the tree is walked
        pass
    return out


def main(panel="Notes", wait_s=30.0):
    import pyatspi
    t0, app = time.time(), None
    while time.time() - t0 < wait_s and app is None:
        desk = pyatspi.Registry.getDesktop(0)
        apps = [desk.getChildAtIndex(i) for i in range(desk.childCount)]
        app = next((a for a in apps if a is not None and (a.name or "").lower() == "shotcut"), None)
        if app is None:
            time.sleep(1)
    if app is None:
        return {"ok": False, "error": "Shotcut is not on the accessibility bus"}

    def item_in_view(a):
        if a.getRoleName() not in ("menu item", "check menu item") or a.name != panel:
            return False
        p = a.parent
        return p is not None and p.parent is not None and p.parent.name == "View"

    def panels():
        return find(app, lambda a: a.getRoleName() == "panel" and a.name == panel)

    def showing():
        return any(p.getState().contains(pyatspi.STATE_SHOWING) for p in panels())

    items = find(app, item_in_view)
    if not items:
        return {"ok": False, "error": "no View > %s menu item" % panel}
    item = items[0]
    was_checked = item.getState().contains(pyatspi.STATE_CHECKED)
    if not (was_checked and showing()):
        item.queryAction().doAction(0)
    t1 = time.time()
    while time.time() - t1 < 10 and not showing():
        time.sleep(0.5)
    ext = [list(p.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)) for p in panels()]
    return {"ok": showing(), "panel": panel, "was_checked": was_checked, "extents": ext}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1] if len(sys.argv) > 1 else "Notes")))
