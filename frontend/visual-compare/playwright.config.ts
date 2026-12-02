import { defineConfig } from "@playwright/test";

// Screenshot capture for scripts/ui-compare.sh, kept outside e2e/ so `npm run e2e`
// never runs it. reducedMotion plus the spec's no-transition style keep frames stable.
export default defineConfig({
  testDir: ".",
  workers: 1,
  timeout: 90_000,
  reporter: [["list"]],
  outputDir: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/.results` : "test-results",
  use: { reducedMotion: "reduce" },
});
