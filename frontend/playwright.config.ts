import { defineConfig, devices } from "@playwright/test";

// Click-through tests run against the dev harness (scripts/dev-harness.sh): Vite
// on :5180 proxying a native backend on :8001 over a fresh copy of the prod DB,
// with SQUADCAM_DEV_USER standing in for Caddy's identity header. Tests are read-only
// against that copy, so they assert structure (any clip, its own title) rather
// than specific rows. Guidance for agents writing tests: docs/reference/e2e-testing.md.
const baseURL = process.env.SQUADCAM_E2E_BASE_URL ?? "http://localhost:5180";

export default defineConfig({
  testDir: "e2e",
  // Serial because every test shares one backend and DB copy, and parallel
  // workers against shared state is the classic agent-suite flake.
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // Reuse the running harness; when it is down, fail fast with the fix instead
  // of starting a second stack, because the harness owns the DB copy and ports.
  webServer: {
    command: "echo 'Dev harness is not running: start scripts/dev-harness.sh from the repo root.' && exit 1",
    url: baseURL,
    reuseExistingServer: true,
  },
});
