// The world's machine paths for the page tests, read as pytest reads them (src/sim/paths.py world_path): the
// environment variable named in config/world.yaml paths.<key> when it is set (PEDESTRIANWORLD_CITY3D_DATA,
// PEDESTRIANWORLD_RELEASE_COPY, ...), else that entry's path, relative to the world folder. Seam 1 and Seam 2 both use it.
import { readFileSync } from "node:fs";
import { isAbsolute, join } from "node:path";

export const WORLD = new URL("../../", import.meta.url).pathname;

export function worldPath(key) {
  const yaml = readFileSync(join(WORLD, "config/world.yaml"), "utf8");
  //the paths section writes each entry on one line: ` key: {path: <value>, env: <NAME>}`
  const m = yaml.match(new RegExp(`^\\s+${key}:\\s*\\{path:\\s*([^,}]*),\\s*env:\\s*([A-Z0-9_]+)\\s*\\}`, "m"));
  if (!m) throw new Error(`config/world.yaml has no paths.${key}`);
  const value = (process.env[m[2]] || "").trim() || m[1].trim().replace(/^["']|["']$/g, "");
  return isAbsolute(value) ? value : join(WORLD, value);
}
