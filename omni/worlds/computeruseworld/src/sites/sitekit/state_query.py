# the checker's command line for /__state inside the VM (reads the port and the token, prints JSON)
"""Ask a local site what changed, from inside the VM.

Plain words: the scorer runs this inside the virtual machine; it finds the site's own port and secret token in the
site's state folder, asks the site's /__state door, and prints the JSON answer.

 /usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py supplier /orders/new
 /usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py crm "/sql?q=SELECT stage FROM deals WHERE id=12"
 /usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py supplier /reset --post

Also importable: query(site, path, root=..., post=False) -> dict.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit, urlunsplit

DEFAULT_ROOT = "/opt/cuw/sites"


def state_dir(site, root=DEFAULT_ROOT):
    return os.path.join(root, site, "state")


def query(site, path, root=DEFAULT_ROOT, post=False, state=None, timeout=20):
    sd = state or state_dir(site, root)
    with open(os.path.join(sd, "server.json"), encoding="utf-8") as f:
        port = int(json.load(f)["port"])
    with open(os.path.join(sd, "state.token"), encoding="utf-8") as f:
        token = f.read().strip()
    if not path.startswith("/"):
        path = "/" + path
    parts = urlsplit(path)
    q = parts.query
    if q:
        # keep = and & as given, quote the rest (spaces and quotes inside an SQL query; a + stays a plus sign)
        q = quote(q, safe="=&%/,()*'<>!:")
    url = urlunsplit(("http", "127.0.0.1:%d" % port, "/__state" + parts.path, q, ""))
    req = urllib.request.Request(url, data=b"" if post else None, method="POST" if post else "GET",
                                 headers={"X-CUW-State": token})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return json.loads(body)
        except ValueError:
            return {"ok": False, "error": "HTTP %d" % e.code}


def main(argv=None):
    ap = argparse.ArgumentParser(description="query a local site's /__state")
    ap.add_argument("site")
    ap.add_argument("path")
    ap.add_argument("--post", action="store_true")
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--state", default=None, help="the site's state folder (overrides --root)")
    a = ap.parse_args(argv)
    out = query(a.site, a.path, root=a.root, post=a.post, state=a.state)
    json.dump(out, sys.stdout, indent=1, default=str)
    sys.stdout.write("\n")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
