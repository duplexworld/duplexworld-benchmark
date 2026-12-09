// C04 meshopt prototype: rewrite raw city3d tiles into meshopt-encoded copies, losslessly, into a new output dir.
//
// What it does. Reads the raw .bin tiles (4-byte LE uint32 header length, JSON header, binary buffer; see
// web/src/real/data.js fetchTile and src/city3d/mesh.py TileFile) and, for each mesh section, meshopt-encodes the
// position buffer (encodeVertexBuffer), the colour buffer (encodeVertexBuffer) and the index buffer
// (encodeIndexBuffer). The encoded blobs replace the raw ones in the buffer. The section's header gains codec,
// the three encoded byte lengths and the element counts and strides the decoder needs. Every other field on the
// section (vertices, triangles, index, box) is kept as is, so the loader draws it exactly as before.
//
// Backward compatible by construction. A section without codec set is copied byte for byte, header and blob, so a
// file that has no meshopt sections comes out identical to the source. Heightfield sections (offset, nx, nz; int16)
// are passed through unchanged and never meshopted. The reader (web/src/real/data.js sectionMesh) only decodes when
// it sees codec === "meshopt"; with no codec flag it parses raw exactly as today.
//
// Safety. This script is read-only on the source directory: it never opens a source file for writing and refuses to
// run if the output directory resolves inside the source directory. Paths come from config/world.yaml
// (paths.city3d_page for the source tiles, paths.city3d_meshopt_proto for the output), each overridable by its
// CALIFORNIAWORLD_* variable; no machine path is hardcoded here.
//
// Usage (from the repo root or anywhere):
//node web/tools/meshopt-rewrite.mjs [--level 8] [--limit 20] [--all]
// With no --all it takes the first --limit tiles (default 20) of the level (default 8). Prints a size table.

import fs from "node:fs";
import path from "node:path";
import url from "node:url";
import zlib from "node:zlib";
import { MeshoptEncoder } from "meshoptimizer";

const HERE = path.dirname(url.fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(HERE, "..", ".."); // web/tools -> web -> repo root

// Minimal YAML path read: we only need two string values under "paths:", so a tiny line scan avoids a yaml dep.
function readConfigPaths() {
  const text = fs.readFileSync(path.join(REPO_ROOT, "config", "world.yaml"), "utf8");
  const lines = text.split(/\r?\n/);
  let inPaths = false;
  const out = {};
  for (const line of lines) {
    if (/^paths:\s*$/.test(line)) { inPaths = true; continue; }
    if (inPaths && /^\S/.test(line)) break; // left the paths block
    if (!inPaths) continue;
    const m = line.match(/^\s+([a-z0-9_]+):\s*([^#\s][^#]*?)\s*(#.*)?$/i);
    if (m) out[m[1]] = m[2].trim();
  }
  return out;
}

function resolvePath(name, env, configValue) {
  const value = process.env[env] || configValue;
  if (!value) throw new Error(`no path for ${name} (config paths.${name} or ${env})`);
  return path.isAbsolute(value) ? value : path.join(REPO_ROOT, value);
}

function parseArgs(argv) {
  const a = { level: 8, limit: 20, all: false };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--level") a.level = parseInt(argv[++i], 10);
    else if (argv[i] === "--limit") a.limit = parseInt(argv[++i], 10);
    else if (argv[i] === "--all") a.all = true;
  }
  return a;
}

// Read one raw tile into { header, buf } where buf is a Node Buffer of the bytes after the JSON header.
function readTile(file) {
  const b = fs.readFileSync(file);
  const n = b.readUInt32LE(0);
  const header = JSON.parse(b.slice(4, 4 + n).toString("utf8"));
  const buf = b.slice(4 + n);
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  return { header, ab, fileBytes: b.length, headerLen: n };
}

// Encode one tile. Returns { header, blobs } ready to write, plus per-tile size counters.
function encodeTile(src) {
  const { header, ab } = src;
  const newHeader = { ...header, sections: {} };
  const blobs = [];
  let off = 0;
  const put = (u8) => {
    const at = off;
    blobs.push(Buffer.from(u8));
    off += u8.length;
    const pad = (4 - (off % 4)) % 4;
    if (pad) { blobs.push(Buffer.alloc(pad)); off += pad; }
    return at;
  };

  let rawMesh = 0, encMesh = 0, passThrough = 0;

  for (const [name, e] of Object.entries(header.sections)) {
    const isHeight = e.offset !== undefined && e.nx !== undefined;
    const isMesh = e.vertices !== undefined && e.positions !== undefined;

    if (isMesh) {
      const v = e.vertices, t = e.triangles;
      const idxBytes = e.index === "u16" ? 2 : 4;
      const posRaw = v * 3 * 4, colRaw = v * 4, idxRaw = t * 3 * idxBytes;
      rawMesh += posRaw + colRaw + idxRaw;

      // positions: float32 vec3, stride 12
      const posU8 = new Uint8Array(ab, e.positions, posRaw);
      const encPos = MeshoptEncoder.encodeVertexBuffer(posU8, v, 12);
      // colours: uint8 vec4, stride 4
      const colU8 = new Uint8Array(ab, e.colours, colRaw);
      const encCol = MeshoptEncoder.encodeVertexBuffer(colU8, v, 4);
      // indices: meshopt index codec, element size = idxBytes (u16 or u32), count = t*3
      const idxU8 = new Uint8Array(ab, e.indices, idxRaw);
      const encIdx = MeshoptEncoder.encodeIndexBuffer(idxU8, t * 3, idxBytes);

      encMesh += encPos.length + encCol.length + encIdx.length;

      const ne = { ...e };
      ne.codec = "meshopt";
      // strides and counts the decoder needs (three.js MeshoptDecoder.decodeVertexBuffer(target, count, size, src))
      ne.pos_stride = 12;
      ne.col_stride = 4;
      ne.idx_size = idxBytes;      // 2 for u16, 4 for u32; equals the element byte size for decodeIndexBuffer
      ne.enc_positions_bytes = encPos.length;
      ne.enc_colours_bytes = encCol.length;
      ne.enc_indices_bytes = encIdx.length;
      // offsets into the new (encoded) buffer
      ne.positions = put(encPos);
      ne.colours = put(encCol);
      ne.indices = put(encIdx);
      newHeader.sections[name] = ne;
      continue;
    }

    // Non-mesh section (heightfield, or any array section): copy its bytes through unchanged.
    // Determine its byte length from the known section shapes.
    let bytes;
    if (isHeight) {
      bytes = e.nx * e.nz * 2; // int16 heightfield
    } else if (e.offset !== undefined && e.dtype !== undefined && e.shape !== undefined) {
      const elem = e.dtype.includes("16") ? 2 : e.dtype.includes("8") ? 1 : e.dtype.includes("64") ? 8 : 4;
      bytes = e.shape.reduce((a, b) => a * b, 1) * elem;
    } else {
      throw new Error(`cannot size pass-through section ${name}: ${JSON.stringify(e)}`);
    }
    passThrough += bytes;
    const raw = new Uint8Array(ab, e.offset, bytes);
    const ne = { ...e };
    ne.offset = put(raw);
    newHeader.sections[name] = ne;
  }

  return { header: newHeader, blobs, rawMesh, encMesh, passThrough };
}

// Write a tile in the same container format (4-byte LE length, space-padded JSON header, then blobs).
function writeTile(file, header, blobs) {
  let h = Buffer.from(JSON.stringify(header), "utf8");
  const pad = (4 - ((h.length + 4) % 4)) % 4;
  if (pad) h = Buffer.concat([h, Buffer.alloc(pad, 0x20)]);
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32LE(h.length, 0);
  const data = Buffer.concat([lenBuf, h, ...blobs]);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, data);
  return data.length;
}

async function main() {
  await MeshoptEncoder.ready;
  const args = parseArgs(process.argv.slice(2));
  const cfg = readConfigPaths();

  const srcRoot = resolvePath("city3d_page", "CALIFORNIAWORLD_CITY3D_PAGE", cfg.city3d_page);
  const outRoot = resolvePath("city3d_meshopt_proto", "CALIFORNIAWORLD_CITY3D_MESHOPT_PROTO", cfg.city3d_meshopt_proto);

  const srcTiles = path.join(srcRoot, "data", "tiles", String(args.level));
  const outTiles = path.join(outRoot, "data", "tiles", String(args.level));

  // Safety: never write inside the source tree.
  const srcReal = fs.realpathSync(srcRoot);
  const outResolved = path.resolve(outRoot);
  if (outResolved === srcReal || outResolved.startsWith(srcReal + path.sep)) {
    throw new Error(`refusing to run: output ${outResolved} is inside source ${srcReal}`);
  }

  const files = fs.readdirSync(srcTiles).filter((f) => f.endsWith(".bin")).sort();
  const pick = args.all ? files : files.slice(0, args.limit);
  if (!pick.length) throw new Error(`no .bin tiles under ${srcTiles}`);

  const gz = (buf) => zlib.gzipSync(buf, { level: 9 }).length;
  let rawFileTot = 0, outFileTot = 0, outGzTot = 0, rawMeshTot = 0, encMeshTot = 0, passTot = 0, meshTiles = 0;

  fs.mkdirSync(outTiles, { recursive: true });
  for (const f of pick) {
    const src = readTile(path.join(srcTiles, f));
    const { header, blobs, rawMesh, encMesh, passThrough } = encodeTile(src);
    const outFile = path.join(outTiles, f);
    const outBytes = writeTile(outFile, header, blobs);
    const outGz = gz(fs.readFileSync(outFile));

    rawFileTot += src.fileBytes;
    outFileTot += outBytes;
    outGzTot += outGz;
    rawMeshTot += rawMesh;
    encMeshTot += encMesh;
    passTot += passThrough;
    if (encMesh > 0) meshTiles++;
  }

  // Also copy the index.json so the output dir is a servable page data root (harmless, read-only on source).
  const srcIndex = path.join(srcRoot, "data", "index.json");
  if (fs.existsSync(srcIndex)) {
    fs.mkdirSync(path.join(outRoot, "data"), { recursive: true });
    fs.copyFileSync(srcIndex, path.join(outRoot, "data", "index.json"));
  }

  const mb = (x) => (x / 1e6).toFixed(2) + " MB";
  const pct = (x, base) => (100 * x / base).toFixed(1) + "%";
  console.log(`\n=== meshopt-rewrite: ${pick.length} tiles, level ${args.level} (${meshTiles} had mesh sections) ===`);
  console.log(`source     : ${srcTiles}`);
  console.log(`output     : ${outTiles}\n`);
  console.log(`raw .bin on disk        : ${mb(rawFileTot)}  (100%)`);
  console.log(`meshopt .bin on disk    : ${mb(outFileTot)}  (${pct(outFileTot, rawFileTot)})`);
  console.log(`meshopt .bin + gzip     : ${mb(outGzTot)}  (${pct(outGzTot, rawFileTot)})`);
  console.log(`  (mesh geometry only: raw ${mb(rawMeshTot)} -> meshopt ${mb(encMeshTot)} = ${pct(encMeshTot, rawMeshTot)}; heightfields passed through ${mb(passTot)})`);
}

main().catch((e) => { console.error(e); process.exit(1); });
