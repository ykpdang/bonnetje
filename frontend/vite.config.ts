/// <reference types="vitest/config" />
import { rm } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { resolve } from "node:path";
import { defineConfig, type Plugin } from "vite";
import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";
import { VitePWA, type VitePWAOptions } from "vite-plugin-pwa";

/**
 * The manifest cannot read CSS variables, so these mirror
 * --color-accent and --color-surface (light mode) in src/theme/tokens.css.
 */
const THEME_COLOR = "#c2410c";
const BACKGROUND_COLOR = "#f6f6f4";

/** The mock worker is for `VITE_MOCK=1 npm run dev` only and must not ship. */
const MOCK_WORKER = "mockServiceWorker.js";

export const pwaOptions: Partial<VitePWAOptions> = {
  registerType: "autoUpdate",
  includeAssets: ["favicon.ico", "apple-touch-icon-180x180.png"],
  manifest: {
    name: "Bonnetje",
    short_name: "Bonnetje",
    display: "standalone",
    start_url: "/",
    theme_color: THEME_COLOR,
    background_color: BACKGROUND_COLOR,
    icons: [
      { src: "pwa-64x64.png", sizes: "64x64", type: "image/png" },
      { src: "pwa-192x192.png", sizes: "192x192", type: "image/png" },
      { src: "pwa-512x512.png", sizes: "512x512", type: "image/png" },
      { src: "maskable-icon-512x512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  },
  // No runtimeCaching: API and auth responses are never cached.
  workbox: {
    navigateFallback: "/index.html",
    navigateFallbackDenylist: [/^\/api\//, /^\/auth\//],
    globPatterns: ["**/*.{js,css,html,svg,png,woff2}"],
    globIgnores: [`**/${MOCK_WORKER}`],
  },
};

function dropMockWorker(): Plugin {
  let outDir = "dist";
  return {
    name: "drop-mock-worker",
    apply: "build",
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    async closeBundle() {
      await rm(resolve(outDir, MOCK_WORKER), { force: true });
    },
  };
}

export default defineConfig({
  plugins: [vue(), tailwindcss(), VitePWA(pwaOptions), dropMockWorker()],
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/auth": "http://localhost:8000",
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["tests/setup.ts"],
    globals: false,
    // One jsdom per worker instead of one per file; tests/setup.ts resets shared state.
    isolate: false,
    // Each worker pays for a jsdom start-up, so more than a few only slow down.
    maxWorkers: Math.min(availableParallelism(), 6),
  },
});
