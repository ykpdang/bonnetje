// @vitest-environment node
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Plugin, PluginOption, ResolvedConfig, UserConfig } from "vite";
import { configFor } from "../vite.config";

/** The names of a config's plugins, nested lists included. */
function pluginNames(config: UserConfig): string[] {
  const flat = (options: PluginOption[]): Plugin[] =>
    options.flatMap((o) => (Array.isArray(o) ? flat(o) : o && typeof o === "object" && "name" in o ? [o] : []));
  return flat(config.plugins ?? []).map((p) => p.name);
}

/** Run a plugin's build hooks as a build into `outDir` under `root` would. */
async function runBuildHooks(plugin: Plugin, root: string, outDir: string) {
  const call = (hook: unknown, ...args: unknown[]) =>
    (typeof hook === "function" ? hook : (hook as { handler: (...a: unknown[]) => unknown }).handler).call({}, ...args);
  await call(plugin.configResolved, { root, build: { outDir } } as ResolvedConfig);
  await call(plugin.closeBundle);
}

describe("vite config", () => {
  it("the normal build keeps the offline app and drops the mock worker, at the root", () => {
    const config = configFor("production");
    const names = pluginNames(config);
    expect(names.some((n) => n.startsWith("vite-plugin-pwa"))).toBe(true);
    expect(names).toContain("drop-mock-worker");
    expect(names).not.toContain("demo-not-found-page");
    expect(config.base ?? "/").toBe("/");
    expect(config.build?.outDir ?? "dist").toBe("dist");
    expect(config.define?.["import.meta.env.VITE_DEMO"]).toBeUndefined();
  });

  it("the demo build runs under /bonnetje/ with the mock worker and without the offline app", () => {
    const config = configFor("demo");
    const names = pluginNames(config);
    expect(names.some((n) => n.startsWith("vite-plugin-pwa"))).toBe(false);
    expect(names).not.toContain("drop-mock-worker");
    expect(names).toContain("demo-not-found-page");
    expect(config.base).toBe("/bonnetje/");
    expect(config.build?.outDir).toBe("dist-demo");
    expect(config.define?.["import.meta.env.VITE_DEMO"]).toBe(JSON.stringify("1"));
  });

  it("the demo build copies index.html to 404.html, which GitHub Pages serves for deep links", async () => {
    const root = await mkdtemp(join(tmpdir(), "bonnetje-demo-"));
    try {
      await writeFile(join(root, "index.html"), "<p>app</p>");
      const plugin = (configFor("demo").plugins ?? []).find(
        (p): p is Plugin => !!p && typeof p === "object" && "name" in p && p.name === "demo-not-found-page",
      )!;
      await runBuildHooks(plugin, root, ".");
      expect(await readFile(join(root, "404.html"), "utf8")).toBe("<p>app</p>");
    } finally {
      await rm(root, { recursive: true, force: true });
    }
  });
});
