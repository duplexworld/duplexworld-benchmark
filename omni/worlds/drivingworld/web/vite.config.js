// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/vite.config.js; adapted: only the libraries this
// page uses.
import { defineConfig } from "vite";

// One copy of three.js for the whole page. Without this the dev server pre-bundles
// @pixiv/three-vrm with its own copy, and three.js warns about multiple instances.
export default defineConfig({
  resolve: { dedupe: ["three"] },
  build: { target: "es2022", chunkSizeWarningLimit: 2000 }, // top-level await in main.js
  optimizeDeps: {
    include: ["three", "three/addons/loaders/GLTFLoader.js", "three/addons/controls/OrbitControls.js", "@pixiv/three-vrm", "animejs"],
  },
});
