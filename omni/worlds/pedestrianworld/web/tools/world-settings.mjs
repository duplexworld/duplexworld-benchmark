//(new) The world's lever defaults, read from config/world.yaml's `settings` block: one place for the crowd,
// the traffic and the agent frame. web/vite.config.js hands them to the page at build time (__WORLD_SETTINGS__, read by
// src/core/settings.js), and tools/walk-capture.mjs reads them for its own defaults. Only flat `key: number` or
// `key: true|false` lines directly under `settings:` are read; anything else there is left to the harness's loader.
import { readFileSync } from "node:fs";

export const WORLD_YAML = new URL("../../config/world.yaml", import.meta.url).pathname;

/** @returns {Record<string, number | boolean>} */
export function worldSettings(path = WORLD_YAML) {
  const out = {};
  let inside = false;
  for (const raw of readFileSync(path, "utf8").split("\n")) {
    const line = raw.replace(/\s+#.*$/, "");
    if (/^\S/.test(line)) { inside = /^settings:\s*$/.test(line); continue; }
    if (!inside) continue;
    const m = line.match(/^ {2}([a-z_]+):\s*(-?[0-9.]+|true|false)\s*$/);
    if (m) out[m[1]] = m[2] === "true" ? true : m[2] === "false" ? false : Number(m[2]);
  }
  return out;
}
