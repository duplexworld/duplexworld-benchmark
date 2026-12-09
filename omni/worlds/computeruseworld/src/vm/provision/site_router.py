# runs INSIDE the VM (python3.10, stdlib only): the site router on 127.0.0.1:80, Host header to each local site's port.
"""The site runtime's front door.

Plain words: Chrome in the VM opens http://supplier.test; /etc/hosts sends every.test name to 127.0.0.1, port 80.
This small server listens there and passes each request to the site the name belongs to, which runs on its own
port (supplier.test on 8101, and so on). Sites stay separate programs; this file only forwards.

Rules:
- binds 127.0.0.1 only; the routes file is re-read when it changes, so a site can be added without a restart;
- paths under a blocked prefix (default /__state, the checker endpoint) are refused here: the checker calls the
 site's own port directly (http://127.0.0.1:<site port>/__state/...), so the page never reaches it by name;
- an unknown name or a site that is not running gets a plain 502 page.

Run: /usr/bin/python3 router.py --config /opt/cuw/sites/routes.json
routes.json: {"port": 80, "routes": {"supplier.test": 8101,...}, "block_prefixes": ["/__state"]}
"""
import argparse
import http.client
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade"}
DEFAULT_BLOCK = ["/__state"]
CHUNK = 64 * 1024


class Routes:
    """routes.json, re-read when its mtime changes."""

    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._data = {"routes": {}, "block_prefixes": DEFAULT_BLOCK}
        self._lock = threading.Lock()

    def get(self):
        try:
            m = os.stat(self.path).st_mtime
        except OSError:
            return self._data
        with self._lock:
            if m != self._mtime:
                try:
                    with open(self.path, encoding="utf-8") as f:
                        d = json.load(f)
                    d.setdefault("routes", {})
                    d.setdefault("block_prefixes", DEFAULT_BLOCK)
                    self._data, self._mtime = d, m
                except (OSError, ValueError) as e:
                    sys.stderr.write("router: bad routes file %s: %s\n" % (self.path, e))
            return self._data


def host_name(header_value):
    """The host part of a Host header, lower case, without the port."""
    h = (header_value or "").strip().lower()
    if h.startswith("["):
        return h.split("]")[0] + "]"
    return h.split(":")[0]


def page(code, title, text):
    body = ("<!doctype html><html><head><meta charset='utf-8'><title>%s</title>"
            "<style>body{font-family:sans-serif;margin:15vh auto;max-width:36em;color:#333}"
            "h1{font-size:1.4em}</style></head><body><h1>%s</h1><p>%s</p></body></html>" % (title, title, text))
    return code, body.encode("utf-8")


def make_handler(routes):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "cuw-router"
        sys_version = ""

        def log_message(self, fmt, *args):  # one short line per request
            sys.stderr.write("router: %s %s\n" % (self.address_string(), fmt % args))

        def _send_page(self, code, title, text):
            code, body = page(code, title, text)
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _proxy(self):
            cfg = routes.get()
            name = host_name(self.headers.get("Host"))
            port = cfg["routes"].get(name)
            path_only = self.path.split("?", 1)[0]
            if any(path_only == p or path_only.startswith(p.rstrip("/") + "/") for p in cfg["block_prefixes"]):
                return self._send_page(404, "Not Found", "The requested URL was not found on this server.")
            if port is None:
                return self._send_page(502, "Site not available", "No site answers to %s." % (name or "this name"))
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers["X-Forwarded-For"] = self.client_address[0]
            headers["X-Forwarded-Host"] = self.headers.get("Host", "")
            headers["X-Forwarded-Proto"] = "http"
            conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=60)
            try:
                conn.request(self.command, self.path, body=body, headers=headers)
                resp = conn.getresponse()
            except (OSError, http.client.HTTPException):
                conn.close()
                return self._send_page(502, "Site not available", "%s is not running right now." % name)
            try:
                self.send_response_only(resp.status, resp.reason)
                has_length = False
                for k, v in resp.getheaders():
                    if k.lower() in HOP_BY_HOP:
                        continue
                    if k.lower() == "content-length":
                        has_length = True
                    self.send_header(k, v)
                if not has_length:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                if self.command != "HEAD":
                    while True:
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, socket.timeout):
                self.close_connection = True
            finally:
                conn.close()

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _proxy

    return Handler


def serve(config_path, host="127.0.0.1", port=None):
    routes = Routes(config_path)
    if port is None:
        port = routes.get().get("port", 80)
    p = int(port)  # 0 asks the OS for a free port (tests)
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((host, p), make_handler(routes))
    return srv


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="/opt/cuw/sites/routes.json")
    ap.add_argument("--port", type=int, default=None, help="overrides the routes file's port")
    a = ap.parse_args(argv)
    srv = serve(a.config, port=a.port)
    sys.stderr.write("router: listening on 127.0.0.1:%d\n" % srv.server_address[1])
    srv.serve_forever()


if __name__ == "__main__":
    main()
