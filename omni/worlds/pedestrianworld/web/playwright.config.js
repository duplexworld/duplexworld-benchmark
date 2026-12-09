import { defineConfig } from "@playwright/test";

// Software WebGL (SwiftShader): slower, but its screenshots are reliable. Headless Chromium on
// the VM's GPU renders fine yet returns blank screenshots, so the GPU is used only for timing.
export const SOFT_ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"];
export const GPU_ARGS = ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"];

// Seam 1: the running page, driven by headless Chromium through its test mode.
// Each git worktree sets its own WORLD_PORT so parallel agents never test each other's server.
const PORT = process.env.WORLD_PORT || "8953";

export default defineConfig({
  testDir: "tests/seam1",
  timeout: 60_000,
  // software WebGL under two workers stalls the GPU process for several seconds shortly after
  // load (with any set of layers), so polls on live changes get more than the default 5 s
  expect: { timeout: 15_000 },
  workers: 2,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    viewport: { width: 1280, height: 720 },
    launchOptions: { args: SOFT_ARGS },
  },
  webServer: {
    command: "npm run dev",
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: true,
    timeout: 60_000,
  },
});
