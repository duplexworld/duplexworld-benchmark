// Copied from NYC World, tag N13-moving-life (commit 5b96ada), web/src/globals.d.ts; adapted: a plain stylesheet import (src/main.js), not NYC World's inline one.
// The test-mode handle the page puts on window (see core/testmode.js).
interface Window { __world?: { ready: boolean; state(): any; [k: string]: any } }
// Vite's stylesheet import (src/main.js)
declare module "*.css";
// Vite's import.meta.env: BASE_URL is "/" in dev and "./" in the built page (C04)
interface ImportMeta { env: { BASE_URL: string; [k: string]: any } }
