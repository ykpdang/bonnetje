import type { RequestHandler } from "msw";
import type { AppSetting, AppSettingName, AppSettings } from "../api/types";
import { accountsOf, requireAdmin } from "./accounts";
import type { MockDb } from "./db";
import { bodyOf, fail, invalid, json, route } from "./route";

/** What the mock keeps of the app settings. */
export interface MockAppSettings {
  /** The values an admin saved. */
  saved: Partial<Record<AppSettingName, number | boolean>>;
  /** The values the server environment sets; those settings are locked. */
  env: Partial<Record<AppSettingName, number | boolean>>;
}

interface Definition {
  name: AppSettingName;
  default: number | boolean;
  min: number | null;
  max: number | null;
}

const number = (name: AppSettingName, value: number, min: number, max: number | null): Definition => ({
  name,
  default: value,
  min,
  max,
});
const flag = (name: AppSettingName, value: boolean): Definition => ({ name, default: value, min: null, max: null });

/** The settings in the backend's order, with their defaults and ranges. */
const DEFINITIONS: Definition[] = [
  number("sync_hour", 6, 0, 23),
  flag("notifications_enabled", true),
  flag("notifications_allow_private", false),
  number("notifications_max_targets", 10, 0, null),
  flag("catalogue_enabled", true),
  number("catalogue_interval_days", 7, 1, null),
  number("catalogue_requests_per_day", 400, 1, 1000),
  number("similar_requests_per_day", 30, 1, 500),
  number("assortment_requests_per_day", 300, 0, 2000),
  number("session_days", 30, 1, 365),
  flag("auth_local", true),
];

/** The app settings of a mock database, created empty on first use. */
export function appSettingsOf(db: MockDb): MockAppSettings {
  db.appSettings ??= { saved: {}, env: {} };
  return db.appSettings;
}

/** The value of a setting in force: the environment's, else the saved one, else the default. */
function valueOf(db: MockDb, def: Definition): number | boolean {
  const { env, saved } = appSettingsOf(db);
  return env[def.name] ?? saved[def.name] ?? def.default;
}

function viewOf(db: MockDb): AppSettings {
  const { env, saved } = appSettingsOf(db);
  return {
    settings: DEFINITIONS.map(
      (def): AppSetting => ({
        ...def,
        env: `BONNETJE_${def.name.toUpperCase()}`,
        value: valueOf(db, def),
        saved: saved[def.name] ?? null,
        locked: def.name in env,
      }),
    ),
  };
}

/** Check a sent value against the definition as the backend's strict schema does. */
function checkValue(def: Definition, value: unknown): number | boolean {
  if (typeof def.default === "boolean") {
    if (typeof value !== "boolean") invalid(`${def.name}: Input should be a valid boolean`);
    return value as boolean;
  }
  if (typeof value !== "number" || !Number.isInteger(value)) invalid(`${def.name}: Input should be a valid integer`);
  const n = value as number;
  if ((def.min !== null && n < def.min) || (def.max !== null && n > def.max)) invalid(`${def.name}: out of range`);
  return n;
}

/** Make the other mocked pages follow the settings in force. */
function applyToMocks(db: MockDb) {
  const value = (name: AppSettingName) => valueOf(db, DEFINITIONS.find((d) => d.name === name)!);
  const accounts = accountsOf(db);
  accounts.notificationsEnabled = value("notifications_enabled") as boolean;
  accounts.maxTargets = value("notifications_max_targets") as number;
  db.storesAvailable = value("catalogue_enabled") === true && (value("assortment_requests_per_day") as number) > 0;
  const others = accounts.methods.filter((m) => m !== "local");
  accounts.methods = value("auth_local") === true ? ["local", ...others] : others;
}

/**
 * Handlers for the app settings on the Admin page.
 *
 * :return: the handlers, over the app settings of `db`.
 */
export function appSettingHandlers(db: MockDb): RequestHandler[] {
  return [
    route(db, "get", "/api/admin/app-settings", (ctx) => {
      requireAdmin(ctx);
      return json(viewOf(ctx.db));
    }),

    route(db, "patch", "/api/admin/app-settings", async (ctx) => {
      requireAdmin(ctx);
      const body = await bodyOf(ctx.request);
      const stored = appSettingsOf(ctx.db);
      const changes = new Map<AppSettingName, number | boolean | null>();
      for (const [key, value] of Object.entries(body)) {
        const def = DEFINITIONS.find((d) => d.name === key);
        if (!def) invalid(`${key}: Extra inputs are not permitted`);
        changes.set(def!.name, value === null ? null : checkValue(def!, value));
      }
      const locked = DEFINITIONS.filter((d) => changes.has(d.name) && d.name in stored.env);
      if (locked.length) {
        const names = locked.map((d) => `BONNETJE_${d.name.toUpperCase()}`).join(", ");
        fail(409, "setting_locked", `Set by the environment variable ${names}`);
      }
      if (changes.get("auth_local") === false) {
        const accounts = accountsOf(ctx.db);
        if (!accounts.methods.includes("oidc")) {
          fail(409, "local_needs_oidc", "Local accounts can only be turned off when OIDC is set up");
        }
        if (!accounts.byUser[ctx.viewer]?.oidc) {
          fail(409, "admin_needs_oidc", "Log in through OIDC with your own account to do this");
        }
      }
      for (const [name, value] of changes) {
        if (value === null) delete stored.saved[name];
        else (stored.saved as Record<string, number | boolean>)[name] = value;
      }
      applyToMocks(ctx.db);
      return json(viewOf(ctx.db));
    }),
  ];
}
