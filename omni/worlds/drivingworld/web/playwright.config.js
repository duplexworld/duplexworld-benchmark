// Copied from NYC World, commit 9030633 (tag N10-review-fixes), web/playwright.config.js; adapted: the page is the
// built copy served by our own static server of experiments/world/city3d/ (CALIFORNIAWORLD_C04_URL, a port in 5350
// to 5359, bound to 127.0.0.1), not a dev server, and one worker (software WebGL is heavy).
import { defineConfig } from "@playwright/test";
import { readFileSync } from "node:fs";

// Software WebGL (SwiftShader): slower, but its screenshots are reliable, and the VM's GPU is not ours to use.
export const SOFT_ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"];

// the built page's URL for the tests and the review shots: config/world.yaml city3d.test_url, or its variable
const yaml = readFileSync(new URL("../config/world.yaml", import.meta.url), "utf8");
export const TEST_URL = process.env.CALIFORNIAWORLD_C04_URL || yaml.match(/test_url:\s*\{url:\s*"([^"]+)"/)?.[1];

export default defineConfig({
  testDir: "tests",
  testIgnore: ["seam2/**"], // C06: node:test files, run by node --test (npm run test:seam2)
  timeout: 240_000,
  expect: { timeout: 30_000 },
  workers: 1,
  use: {
    baseURL: TEST_URL,
    viewport: { width: 1280, height: 720 },
    launchOptions: { args: SOFT_ARGS },
  },
});
