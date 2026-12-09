// Serve the built world (dist/) with gzip, for viewing over an SSH tunnel.
//
//npx vite build && node tools/serve.mjs (default 8951, binds 127.0.0.1 only)
//
// The models are large (the buildings alone are 17 MB) and compress about 3 to 1, so a slow
// tunnel loads the world in roughly a third of the time. Compressed copies are kept in memory.
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { gzipSync } from "node:zlib";
import { extname, join, normalize } from "node:path";

const ROOT = new URL("../dist/", import.meta.url).pathname;
const PORT = Number(process.argv[2] || process.env.WORLD_PREVIEW_PORT || 8951);
const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".glb": "model/gltf-binary", ".vrm": "model/gltf-binary", ".webp": "image/webp", ".png": "image/png",
  ".svg": "image/svg+xml", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".mp4": "video/mp4",
};
const SKIP_GZIP = new Set([".webp", ".png", ".mp3", ".m4a", ".mp4"]); // already compressed
const cache = new Map(); // path -> { mtime, raw, gz }

async function load(path) {
  const s = await stat(path);
  const hit = cache.get(path);
  if (hit && hit.mtime === s.mtimeMs) return hit;
  const raw = await readFile(path);
  const entry = { mtime: s.mtimeMs, raw, gz: SKIP_GZIP.has(extname(path)) ? null : gzipSync(raw, { level: 6 }) };
  cache.set(path, entry);
  return entry;
}

createServer(async (req, res) => {
  // one line per request, so it is easy to see whether a browser's requests arrive at all
  const t0 = Date.now();
  res.on("finish", () => console.log(`${new Date().toISOString().slice(11, 19)} ${res.statusCode} ${req.method} ${req.url} ${Date.now() - t0} ms from ${req.socket.remoteAddress}`));
  try {
    let url = decodeURIComponent((req.url || "/").split("?")[0]);
    if (url.endsWith("/")) url += "index.html";
    const path = normalize(join(ROOT, url));
    if (!path.startsWith(ROOT)) { res.writeHead(403).end(); return; }
    const f = await load(path).catch(() => load(join(ROOT, "index.html")));
    const type = TYPES[extname(path)] || "application/octet-stream";
    const gz = f.gz && /\bgzip\b/.test(req.headers["accept-encoding"] || "");
    res.writeHead(200, { "Content-Type": type, "Cache-Control": "no-cache", ...(gz ? { "Content-Encoding": "gzip", Vary: "Accept-Encoding" } : {}) });
    res.end(gz ? f.gz : f.raw);
  } catch (e) {
    res.writeHead(500).end(String(e));
  }
}).listen(PORT, "127.0.0.1", () => console.log(`world preview on http://127.0.0.1:${PORT}/ (gzip)`));
