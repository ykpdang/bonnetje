import { createApp } from "vue";
import App from "./App.vue";
import { router } from "./router";
import { i18n } from "./i18n";
import "@fontsource-variable/figtree";
import "./theme/main.css";

async function start() {
  // The literal check lets the normal build leave the demo and its data out.
  if (import.meta.env.VITE_DEMO === "1") {
    const { startDemo } = await import("./demo/start");
    await startDemo();
  } else if (import.meta.env.DEV && import.meta.env.VITE_MOCK === "1") {
    try {
      const { worker } = await import("./mocks/browser");
      await worker.start({ onUnhandledFrame: "bypass" });
    } catch (e) {
      console.error("Mock worker failed to start", e);
    }
  }
  createApp(App).use(router).use(i18n).mount("#app");
}

/** Show a plain message in place of the app when startup fails. */
function showStartupError(e: unknown) {
  console.error("App failed to start", e);
  const root = document.getElementById("app");
  if (root && !root.hasChildNodes()) {
    const p = document.createElement("p");
    p.className = "p-lg";
    p.textContent = i18n.global.t("startupError");
    root.append(p);
  }
}

// A page restored from the back-forward cache shows data from when it was left, perhaps
// before a logout. Load it again, so it asks the server, which may send it to log in.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) window.location.reload();
});

start().catch(showStartupError);
