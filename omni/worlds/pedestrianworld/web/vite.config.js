import { defineConfig } from "vite";
import { worldSettings } from "./tools/world-settings.mjs";

// One copy of three.js for the whole page. Without this the dev server pre-bundles
// @pixiv/three-vrm with its own copy, and three.js warns about multiple instances.
export default defineConfig({
  //the lever defaults from config/world.yaml settings (people, traffic), read by src/core/settings.js
  define: { __WORLD_SETTINGS__: JSON.stringify(worldSettings()) },
  resolve: { dedupe: ["three"] },
  build: { target: "es2022" }, // top-level await in main.js; Safari 15+ and current Chrome have it
  optimizeDeps: {
    include: [
      "three",
      "three/addons/loaders/GLTFLoader.js",
      "three/addons/utils/BufferGeometryUtils.js",
      "three/addons/controls/OrbitControls.js",
      "@pixiv/three-vrm",
      "animejs",
    ],
  },
});
