# the local demo hub server (127.0.0.1 only) with byte ranges, keep-alive, gzip and cache headers
"""Serve the demo hub so pages load fast through an SSH tunnel.

Python's ``http.server`` speaks HTTP/1.0 and ignores ``Range``, so a browser must fetch a whole 100 MB call video
before it can play or seek. This server answers ``Range`` with 206, keeps connections alive, gzips text, and lets
the browser cache media (videos and images change only when a page is rebuilt, and a rebuild writes new files).

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s scripts/serve_hub.py --port 8857

By default it serves the worlds folder, so a world's pages are at ``/<world>/experiments/world/demo/`` and a call's at
``/<world>/experiments/scenarios/<scenario>/<settings label>/<call>/page/``; ``--dir`` serves another folder.
Binds 127.0.0.1 only (house rule); reach it through an SSH tunnel or a VS Code port forward.
"""

from __future__ import annotations

import argparse
import gzip
import io
import os
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

TEXT_TYPES = ("text/html", "text/css", "application/javascript", "text/javascript", "application/json", "text/plain",
              "image/svg+xml")
MEDIA_EXT = (".mp4", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".wav", ".mp3", ".m4a", ".woff2", ".woff")
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


class HubHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet: the hub is read by one person at a time
        pass

    def end_headers(self):
        path = (getattr(self, "path", "") or "").split("?", 1)[0].lower()  # a malformed request has no path
        if path.endswith(MEDIA_EXT):
            self.send_header("Cache-Control", "no-cache")  # revalidate every load (Last-Modified, 304 if unchanged), so a re-rendered video or image is never shown stale
        else:
            self.send_header("Cache-Control", "no-cache")
        self.send_header("Accept-Ranges", "bytes")
        super().end_headers()

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            idx = os.path.join(path, "index.html")
            if not self.path.split("?", 1)[0].endswith("/") or not os.path.isfile(idx):
                return super().send_head()  # redirect to "dir/" or list the directory
            path = idx  # serve the page itself, so it gets gzip and cache headers too
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None
        ctype = self.guess_type(path)
        fs = os.fstat(f.fileno())
        size = fs.st_size
        lm = self.date_time_string(fs.st_mtime)
        if self.headers.get("If-Modified-Since") == lm and "Range" not in self.headers:
            f.close()
            self.send_response(304)
            self.send_header("Last-Modified", lm)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        rng = self.headers.get("Range")
        if rng:
            m = RANGE_RE.match(rng.strip())
            if m:
                a, b = m.groups()
                if a == "":
                    start, end = max(0, size - int(b or 0)), size - 1
                else:
                    start, end = int(a), (int(b) if b else size - 1)
                end = min(end, size - 1)
                if start >= size or start > end:
                    f.close()
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                self.send_response(206)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Last-Modified", lm)
                self.end_headers()
                f.seek(start)
                self._remaining = end - start + 1
                return f
        accept = self.headers.get("Accept-Encoding", "")
        if ctype.split(";")[0] in TEXT_TYPES and "gzip" in accept and size < 64 * 1024 * 1024:
            data = gzip.compress(f.read(), compresslevel=6)
            f.close()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Last-Modified", lm)
            self.end_headers()
            self._remaining = None
            return io.BytesIO(data)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Last-Modified", lm)
        self.end_headers()
        self._remaining = None
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_remaining", None)
        try:
            if left is None:
                while True:
                    buf = source.read(256 * 1024)
                    if not buf:
                        break
                    outputfile.write(buf)
            else:
                while left > 0:
                    buf = source.read(min(256 * 1024, left))
                    if not buf:
                        break
                    outputfile.write(buf)
                    left -= len(buf)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser cancelled a range it no longer needs (a seek)


def main() -> None:
    ap = argparse.ArgumentParser(description="local demo hub server with ranges, gzip and caching (127.0.0.1 only)")
    ap.add_argument("--dir", default=None, help="the folder to serve (default: the worlds folder)")
    ap.add_argument("--port", type=int, default=8857)
    a = ap.parse_args()
    if a.dir is None:
        from tau2.worlds import worlds_dir

        a.dir = str(worlds_dir())
    handler = lambda *x, **k: HubHandler(*x, directory=a.dir, **k)  # noqa: E731
    ThreadingHTTPServer.request_queue_size = 128  # a page asks for many images at once through the tunnel
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
