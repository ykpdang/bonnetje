/// <reference types="vitest/config" />
import { copyFile, rm } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { resolve } from "node:path";
import { defineConfig, type Plugin, type UserConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";
import { VitePWA, type VitePWAOptions } from "vite-plugin-pwa";

/**
 * The manifest cannot read CSS variables, so these mirror
 * --color-accent and --color-surface (light mode) in src/theme/tokens.css.
 */
const THEME_COLOR = "#c2410c";
const BACKGROUND_COLOR = "#f6f6f4";

/** The mock worker is for `VITE_MOCK=1 npm run dev` and the demo only, and must not ship with the app. */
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

/** The demo is published on GitHub Pages under this path. */
const DEMO_BASE = "/bonnetje/";

/**
 * A plugin that runs after the build has written its files.
 *
 * :param name: The plugin's name.
 * :param action: Gets the absolute output directory.
 */
function afterBuild(name: string, action: (outDir: string) => Promise<void>): Plugin {
  let outDir = "dist";
  return {
    name,
    apply: "build",
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    async closeBundle() {
      await action(outDir);
    },
  };
}

const dropMockWorker = () => afterBuild("drop-mock-worker", (outDir) => rm(resolve(outDir, MOCK_WORKER), { force: true }));

/** GitHub Pages answers an unknown path with 404.html, so a deep link or a reload starts the app too. */
const demoNotFoundPage = () =>
  afterBuild("demo-not-found-page", (outDir) => copyFile(resolve(outDir, "index.html"), resolve(outDir, "404.html")));

/**
 * The config for a mode.
 *
 * The demo mode builds a site that runs without a server on made-up data, for GitHub Pages: under DEMO_BASE,
 * with the mock worker, and without the offline app, whose worker would get in the way of the mock worker.
 * Every other mode builds the app as the server serves it.
 *
 * :param mode: Vite's mode, such as "production", "development", "test" or "demo".
 * :return: the config.
 */
export function configFor(mode: string): UserConfig {
  const demo = mode === "demo";
  return {
    base: demo ? DEMO_BASE : "/",
    define: demo ? { "import.meta.env.VITE_DEMO": JSON.stringify("1") } : {},
    plugins: [vue(), tailwindcss(), ...(demo ? [demoNotFoundPage()] : [VitePWA(pwaOptions), dropMockWorker()])],
    build: { outDir: demo ? "dist-demo" : "dist" },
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
  };
}

export default defineConfig(({ mode }) => configFor(mode));
