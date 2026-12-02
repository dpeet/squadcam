import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// Dev: proxy /api to the FastAPI backend so the SPA and API share an origin.
// Build: emits ./dist, which the backend serves directly (StaticFiles, html=true).
//
// SQUADCAM_API_PROXY overrides the target so HMR (`npm run dev`) can point at a dev
// backend on an alt port instead of prod :8000 — see scripts/dev-harness.sh.
// Default stays :8000 for a plain `npm run dev` against a locally-run backend.
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const apiTarget = process.env.SQUADCAM_API_PROXY ?? "http://localhost:8000";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repoRoot, "SQUADCAM_");
  const allowedHosts = (env.SQUADCAM_DEV_ALLOWED_HOSTS ?? "")
    .split(",")
    .map((host) => host.trim())
    .filter(Boolean);

  return {
    plugins: [react()],
    server: {
      port: 5180, // non-default on purpose — Vite's 5173 is well-known/often taken
      strictPort: true, // fail loudly if 5180 is busy rather than silently hopping ports
      // Vite blocks unknown Host headers (DNS-rebinding guard); SQUADCAM_DEV_ALLOWED_HOSTS
      // (comma-separated, e.g. ".example.ts.net") allows extra MagicDNS/LAN hostnames
      // when the harness is bound to 0.0.0.0. Leading dot matches a domain and all its
      // subdomains.
      ...(allowedHosts.length > 0 ? { allowedHosts } : {}),
      proxy: {
        "/api": apiTarget,
      },
    },
    build: {
      outDir: "dist",
    },
  };
});
