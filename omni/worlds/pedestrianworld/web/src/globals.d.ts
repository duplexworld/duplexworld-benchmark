// The test-mode handle the page puts on window (see core/testmode.js).
interface Window { __world?: { ready: boolean; state(): any; [k: string]: any } }
// Vite's ?inline import: a stylesheet as text (the minimap adds and removes its own <style>).
declare module "*.css?inline" { const css: string; export default css; }
// Vite's import.meta.env: BASE_URL is "/" in dev and web/dist, "./" in the viewer's copy (N10, the real Midtown)
interface ImportMeta { env: { BASE_URL: string; [k: string]: any } }
//config/world.yaml settings, built in by web/vite.config.js (absent when a module runs under node)
declare const __WORLD_SETTINGS__: { people?: number, traffic?: number, [k: string]: number | boolean | undefined };
