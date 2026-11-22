import type { RequestHandler } from "msw";
import type {
  AccountLink,
  AdminHealth,
  AdminUser,
  Me,
  Notifications,
  NotificationSettings,
  NotificationTarget,
} from "../api/types";
import type { MockAccount, MockAccounts, MockDb, MockTarget } from "./db";
import { bodyOf, fail, invalid, json, noContent, notFound, route, type Ctx, type Method } from "./route";

/** The password of the first user's local account. */
export const MOCK_PASSWORD = "correct horse battery";
/** The token that allows creating the first admin. */
export const SETUP_TOKEN = "setup-token";
/** Failed logins in a row after which logins are locked. */
const LOCK_AFTER = 5;
const LOCK_SECONDS = 300;
const MIN_PASSWORD = 12;
const MAX_PASSWORD = 256;
const COMMON_PASSWORDS = ["password1234", "123456789012", "qwertyuiopas"];
const USERNAME = /^[A-Za-z0-9._-]{1,64}$/;
const EMAIL = /^[^@\s]+@[^@\s]+$/;
const PASSWORD_LINK_DAYS = 3;
const ALLOWED_SCHEMES = ["ntfy", "ntfys", "tgram", "discord", "mailto", "mailtos", "slack", "gotify", "gotifys", "pover", "matrix", "matrixs", "json", "jsons"];
const PRIVATE_HOST = /^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/;
const DEFAULT_SETTINGS: NotificationSettings = {
  notify_relink: true,
  notify_sync_failing: true,
  weekly_enabled: false,
  monthly_enabled: true,
  weekly_weekday: 0,
  summary_hour: 9,
};

/**
 * The account state of a mock database, built on first use: the first user is
 * an admin with a local password, everyone else logs in through OIDC only.
 */
export function accountsOf(db: MockDb): MockAccounts {
  if (!db.accounts) {
    const byUser: Record<string, MockAccount> = {};
    db.users.forEach((u, i) => {
      byUser[u.id] = {
        username: i === 0 ? u.display_name.toLowerCase() : null,
        password: i === 0 ? MOCK_PASSWORD : null,
        oidc: i !== 0,
        is_admin: i === 0,
        disabled: false,
        created_at: `2026-0${i + 1}-01T10:00:00Z`,
        last_login_at: i === 0 ? db.now : null,
        last_job:
          i === 0
            ? { state: "done", error: null, at: db.now }
            : { state: "failed", error: "AH answered 503", at: "2026-11-20T07:00:00Z" },
      };
    });
    db.accounts = {
      methods: ["local", "oidc"],
      registrationOpen: false,
      setupToken: SETUP_TOKEN,
      byUser,
      tokens: [],
      failures: 0,
      notificationsEnabled: true,
      maxTargets: 5,
      notifications: {},
    };
  }
  return db.accounts;
}

/** The account of a user, created as an OIDC-only one for users added later. */
function accountOf(db: MockDb, id: string): MockAccount {
  const accounts = accountsOf(db);
  accounts.byUser[id] ??= {
    username: null,
    password: null,
    oidc: true,
    is_admin: false,
    disabled: false,
    created_at: db.now,
    last_login_at: null,
    last_job: null,
  };
  return accounts.byUser[id];
}

/** The fields of GET /api/me besides the households. */
export function meOf(db: MockDb, id: string): Omit<Me, "households"> {
  const user = db.users.find((u) => u.id === id)!;
  const account = accountOf(db, id);
  return {
    id,
    email: user.email,
    display_name: user.display_name || account.username || "",
    username: account.username,
    is_admin: account.is_admin,
    has_password: account.password !== null,
    has_oidc: account.oidc,
  };
}

const later = (now: string, days: number) =>
  new Date(new Date(now).getTime() + days * 86_400_000).toISOString().replace(".000Z", "Z");

/** Refuse a new password that breaks a rule, naming the rule as the backend does. */
function checkPassword(password: unknown, names: (string | null | undefined)[]) {
  if (typeof password !== "string") return invalid("password: Field required");
  if (password.length < MIN_PASSWORD) fail(422, "password_too_short", `Use at least ${MIN_PASSWORD} characters`);
  if (password.length > MAX_PASSWORD) fail(422, "password_too_long", `Use at most ${MAX_PASSWORD} characters`);
  if (COMMON_PASSWORDS.includes(password.toLowerCase())) fail(422, "password_too_common", "This password is too common");
  const lower = password.toLowerCase();
  if (names.some((n) => n && n.trim().toLowerCase() === lower)) {
    fail(422, "password_matches_name", "The password may not be your username, email or name");
  }
}

interface NewAccountBody {
  username: string;
  email: string | null;
  display_name: string | null;
  password: string;
}

/** Check the fields of a new account as the backend's schema does. */
function newAccountOf(body: Record<string, unknown>, needsPassword = true): NewAccountBody {
  const username = body.username;
  if (typeof username !== "string" || !USERNAME.test(username)) invalid("username: String should match pattern");
  const email = typeof body.email === "string" && body.email.trim() ? body.email.trim() : null;
  if (email !== null && !EMAIL.test(email)) invalid("email: String should match pattern");
  const name = typeof body.display_name === "string" && body.display_name.trim() ? body.display_name.trim() : null;
  if (needsPassword && typeof body.password !== "string") invalid("password: Field required");
  return { username: username as string, email, display_name: name, password: body.password as string };
}

function nameTaken(db: MockDb, account: NewAccountBody): boolean {
  const accounts = accountsOf(db);
  return db.users.some(
    (u) =>
      accounts.byUser[u.id]?.username?.toLowerCase() === account.username.toLowerCase() ||
      (account.email !== null && accounts.byUser[u.id]?.username !== null && u.email?.toLowerCase() === account.email.toLowerCase()),
  );
}

/** Add a local user and return their id. */
function addUser(db: MockDb, account: NewAccountBody, admin: boolean, password: string | null): string {
  const id = crypto.randomUUID();
  db.users.push({ id, email: account.email, display_name: account.display_name ?? account.username });
  accountsOf(db).byUser[id] = {
    username: account.username,
    password,
    oidc: false,
    is_admin: admin,
    disabled: false,
    created_at: db.now,
    last_login_at: null,
    last_job: null,
  };
  db.ahAccounts[id] = {
    status: "not_linked",
    platform: null,
    last_sync_at: null,
    last_sync_error: null,
    last_sync_warning: null,
    sync: { state: "idle", done: 0, total: null },
    login_urls: Object.values(db.ahAccounts)[0]?.login_urls ?? { ios: "", android: "" },
  };
  return id;
}

/** Log a user in: the session cookie of the mock is its viewer. */
function logIn(db: MockDb, id: string) {
  db.viewer = id;
  accountOf(db, id).last_login_at = db.now;
  return json({ status: "ok" });
}

function newLink(ctx: Ctx, kind: "invite" | "reset", userId: string | null, days: number): AccountLink {
  const token = crypto.randomUUID().replace(/-/g, "");
  const expires_at = later(ctx.db.now, days);
  accountsOf(ctx.db).tokens.push({ token, kind, user_id: userId, expires_at, used: false });
  const page = kind === "invite" ? "register" : "reset-password";
  return { url: `${ctx.url.origin}/${page}/${token}`, expires_at };
}

function liveToken(db: MockDb, token: unknown, kind?: "invite" | "reset") {
  const found = accountsOf(db).tokens.find((t) => t.token === token);
  if (!found || found.used || found.expires_at < db.now || (kind && found.kind !== kind)) {
    return fail(410, "token_invalid", "This link is invalid, used or expired");
  }
  return found;
}

function requireLocal(db: MockDb) {
  if (!accountsOf(db).methods.includes("local")) notFound();
}

/** Answer 403 unless the viewer is an admin. */
export function requireAdmin(ctx: Ctx) {
  if (!accountOf(ctx.db, ctx.viewer).is_admin) fail(403, "admin_required", "Only admins can do this");
}

function adminLocal(ctx: Ctx) {
  if (!accountsOf(ctx.db).methods.includes("local")) fail(409, "local_disabled", "Local accounts are turned off");
}

function adminUser(db: MockDb, id: string): AdminUser {
  const user = db.users.find((u) => u.id === id) ?? notFound();
  const account = accountOf(db, id);
  const ah = db.ahAccounts[id];
  return {
    id,
    name: user.display_name || account.username || "",
    username: account.username,
    email: user.email,
    created_at: account.created_at,
    last_login_at: account.last_login_at,
    is_admin: account.is_admin,
    disabled: account.disabled,
    auth_methods: [...(account.password !== null ? (["local"] as const) : []), ...(account.oidc ? (["oidc"] as const) : [])],
    ah_status: !ah || ah.status === "not_linked" ? null : ah.status,
    ah_last_sync_at: ah?.last_sync_at ?? null,
    ah_last_sync_error: ah?.last_sync_error ?? null,
    last_job_state: account.last_job?.state ?? null,
    last_job_error: account.last_job?.error ?? null,
    last_job_at: account.last_job?.at ?? null,
  };
}

function removeUser(db: MockDb, id: string) {
  db.users = db.users.filter((u) => u.id !== id);
  delete accountsOf(db).byUser[id];
  for (const h of db.households) h.members = h.members.filter((m) => m.user_id !== id);
  db.households = db.households.filter((h) => h.members.length > 0);
}

// ---- notifications ----

function notificationsOf(db: MockDb, id: string) {
  const all = accountsOf(db).notifications;
  all[id] ??= { targets: [], settings: { ...DEFAULT_SETTINGS } };
  return all[id];
}

const publicTarget = ({ url: _url, pendingPolls: _polls, ...target }: MockTarget): NotificationTarget => target;

/** The view of GET /api/notifications. A pending test is sent after a poll or two. */
function notificationsView(db: MockDb, id: string, poll: boolean): Notifications {
  const mine = notificationsOf(db, id);
  if (poll) {
    for (const t of mine.targets) {
      if (!t.test_pending) continue;
      if (t.pendingPolls > 0) {
        t.pendingPolls -= 1;
        continue;
      }
      t.test_pending = false;
      t.tested_at = db.now;
      t.test_ok = !t.url.includes("fail");
    }
  }
  return {
    enabled: accountsOf(db).notificationsEnabled,
    targets: mine.targets.map(publicTarget),
    settings: { ...mine.settings },
  };
}

/** Refuse a URL as the backend's guard does: the scheme allowlist, then the host. */
function checkTargetUrl(url: string): string {
  const match = /^([a-z][a-z0-9+.-]*):\/\/([^/?#]*)/i.exec(url);
  if (!match || !match[2]) return fail(422, "invalid_url", "Apprise does not understand this URL");
  const scheme = match[1].toLowerCase();
  if (!ALLOWED_SCHEMES.includes(scheme)) fail(422, "scheme_not_allowed", "This kind of notification is not allowed here");
  const host = match[2].replace(/^.*@/, "").replace(/:\d+$/, "").toLowerCase();
  if (PRIVATE_HOST.test(host)) fail(422, "private_address", "The address is private");
  if (host.endsWith(".invalid")) fail(422, "unresolvable_host", "The host does not resolve");
  return scheme;
}

function settingsOf(body: Record<string, unknown>): NotificationSettings {
  const flags = ["notify_relink", "notify_sync_failing", "weekly_enabled", "monthly_enabled"] as const;
  for (const key of flags) if (typeof body[key] !== "boolean") invalid(`${key}: Input should be a valid boolean`);
  const day = body.weekly_weekday;
  const hour = body.summary_hour;
  if (!Number.isInteger(day) || (day as number) < 0 || (day as number) > 6) invalid("weekly_weekday: out of range");
  if (!Number.isInteger(hour) || (hour as number) < 0 || (hour as number) > 23) invalid("summary_hour: out of range");
  return {
    notify_relink: body.notify_relink as boolean,
    notify_sync_failing: body.notify_sync_failing as boolean,
    weekly_enabled: body.weekly_enabled as boolean,
    monthly_enabled: body.monthly_enabled as boolean,
    weekly_weekday: day as number,
    summary_hour: hour as number,
  };
}

function healthOf(db: MockDb): AdminHealth {
  const linked = db.users.filter((u) => db.ahAccounts[u.id] && db.ahAccounts[u.id].status !== "not_linked");
  const accounts = accountsOf(db);
  const failed = db.users.filter((u) => accounts.byUser[u.id]?.last_job?.state === "failed");
  return {
    formats: [
      { kind: "receipt", ah_format: "receipt_gql_2", open: 0, last_seen: "2026-11-01T08:00:00Z", last_error: null },
      { kind: "product", ah_format: null, open: 3, last_seen: "2026-11-20T08:00:00Z", last_error: "Unknown product shape: missing priceV2" },
    ],
    sync: {
      linked_accounts: linked.length,
      needs_relink: linked.filter((u) => db.ahAccounts[u.id].status === "needs_relink").length,
      queued: db.users.filter((u) => accounts.byUser[u.id]?.last_job?.state === "queued").length,
      running: db.users.filter((u) => accounts.byUser[u.id]?.last_job?.state === "running").length,
      failed_last_week: failed.length,
      recent_errors: failed.map((u) => ({
        user_id: u.id,
        at: accounts.byUser[u.id].last_job!.at,
        error: accounts.byUser[u.id].last_job!.error,
      })),
    },
  };
}

/**
 * Handlers for login, local accounts, the admin API, notifications and the
 * user's own data.
 *
 * :return: the handlers, over the account state of `db`.
 */
export function accountHandlers(db: MockDb): RequestHandler[] {
  const r = (method: Method, path: string, fn: (ctx: Ctx) => Response | Promise<Response>) => route(db, method, path, fn);

  return [
    // ---- login and local accounts ----
    r("get", "/auth/config", ({ db }) => {
      const a = accountsOf(db);
      return json({
        methods: a.methods,
        registration_open: a.methods.includes("local") && a.registrationOpen,
        setup_required: !a.methods.includes("dev") && db.users.length === 0,
        oidc_name: a.methods.includes("oidc") ? "authentik" : null,
      });
    }),

    r("post", "/auth/local/login", async ({ db, request }) => {
      requireLocal(db);
      const a = accountsOf(db);
      if (a.failures >= LOCK_AFTER) {
        fail(429, "too_many_attempts", "Too many failed logins. Try again later.", {}, { "Retry-After": String(LOCK_SECONDS) });
      }
      const body = await bodyOf(request);
      const identifier = String(body.identifier ?? "").trim().toLowerCase();
      const user = db.users.find(
        (u) => a.byUser[u.id]?.username?.toLowerCase() === identifier || (u.email?.toLowerCase() === identifier && a.byUser[u.id]?.password),
      );
      const account = user && a.byUser[user.id];
      if (!user || !account || account.disabled || account.password === null || account.password !== body.password) {
        a.failures += 1;
        return fail(401, "invalid_credentials", "Wrong username or password");
      }
      a.failures = 0;
      return logIn(db, user.id);
    }),

    r("post", "/auth/setup", async ({ db, request }) => {
      requireLocal(db);
      const body = await bodyOf(request);
      if (body.token !== accountsOf(db).setupToken) fail(403, "setup_token_invalid", "The setup token is not right");
      if (db.users.length > 0) fail(409, "setup_done", "This instance is already set up");
      const account = newAccountOf(body);
      checkPassword(account.password, [account.username, account.email, account.display_name]);
      return logIn(db, addUser(db, account, true, account.password));
    }),

    r("post", "/auth/setup/oidc", async ({ db, request }) => {
      if (!accountsOf(db).methods.includes("oidc")) notFound();
      const body = await bodyOf(request);
      if (body.token !== accountsOf(db).setupToken) fail(403, "setup_token_invalid", "The setup token is not right");
      if (db.users.length > 0) fail(409, "setup_done", "This instance is already set up");
      return json({ redirect: "/auth/login" });
    }),

    r("post", "/auth/register", async ({ db, request }) => {
      requireLocal(db);
      const body = await bodyOf(request);
      const account = newAccountOf(body);
      checkPassword(account.password, [account.username, account.email, account.display_name]);
      const invite = body.invite ? liveToken(db, body.invite, "invite") : null;
      if (!invite && !accountsOf(db).registrationOpen) fail(403, "registration_closed", "Registration needs an invite");
      if (nameTaken(db, account)) fail(409, "name_taken", "That username or email is already in use");
      if (invite) invite.used = true;
      return logIn(db, addUser(db, account, false, account.password));
    }),

    r("post", "/auth/token/check", async ({ db, request }) => {
      requireLocal(db);
      const token = liveToken(db, (await bodyOf(request)).token);
      return json({ kind: token.kind, expires_at: token.expires_at });
    }),

    r("post", "/auth/password-reset", async ({ db, request }) => {
      requireLocal(db);
      const body = await bodyOf(request);
      checkPassword(body.password, []);
      const token = liveToken(db, body.token, "reset");
      token.used = true;
      const account = accountOf(db, token.user_id!);
      account.password = body.password as string;
      if (account.disabled) fail(403, "account_disabled", "This account is disabled");
      return logIn(db, token.user_id!);
    }),

    r("post", "/api/me/password", async ({ db, viewer, request }) => {
      const a = accountsOf(db);
      const account = accountOf(db, viewer);
      if (a.failures >= LOCK_AFTER) {
        fail(429, "too_many_attempts", "Too many wrong passwords. Try again later.", {}, { "Retry-After": String(LOCK_SECONDS) });
      }
      if (account.password === null) fail(409, "no_password", "This account logs in without a password");
      const body = await bodyOf(request);
      if (body.current_password !== account.password) {
        a.failures += 1;
        fail(400, "wrong_password", "The current password is wrong");
      }
      const user = db.users.find((u) => u.id === viewer);
      checkPassword(body.new_password, [account.username, user?.email, user?.display_name]);
      a.failures = 0;
      account.password = body.new_password as string;
      return json({ status: "ok" });
    }),

    // ---- admin ----
    r("get", "/api/admin/users", (ctx) => {
      requireAdmin(ctx);
      return json(ctx.db.users.map((u) => adminUser(ctx.db, u.id)));
    }),

    r("post", "/api/admin/users", async (ctx) => {
      requireAdmin(ctx);
      adminLocal(ctx);
      const body = await bodyOf(ctx.request);
      const account = newAccountOf(body, false);
      if (nameTaken(ctx.db, account)) fail(409, "name_taken", "That username or email is already in use");
      const id = addUser(ctx.db, account, body.is_admin === true, null);
      return json({ user: adminUser(ctx.db, id), password_link: newLink(ctx, "reset", id, PASSWORD_LINK_DAYS) }, 201);
    }),

    r("patch", "/api/admin/users/:id", async (ctx) => {
      requireAdmin(ctx);
      const target = adminUser(ctx.db, ctx.params.id);
      if (target.id === ctx.viewer) fail(409, "cannot_change_self", "Admins cannot do this to themselves");
      const body = await bodyOf(ctx.request);
      const account = accountOf(ctx.db, target.id);
      if (typeof body.disabled === "boolean") account.disabled = body.disabled;
      if (typeof body.is_admin === "boolean") account.is_admin = body.is_admin;
      return json(adminUser(ctx.db, target.id));
    }),

    r("delete", "/api/admin/users/:id", (ctx) => {
      requireAdmin(ctx);
      const target = adminUser(ctx.db, ctx.params.id);
      if (ctx.url.searchParams.get("confirm") !== target.name) fail(400, "confirm_mismatch", "Type the user's name to confirm");
      if (target.id === ctx.viewer) fail(409, "cannot_change_self", "Admins cannot do this to themselves");
      removeUser(ctx.db, target.id);
      return noContent();
    }),

    r("post", "/api/admin/users/:id/password-reset", (ctx) => {
      requireAdmin(ctx);
      adminLocal(ctx);
      const target = adminUser(ctx.db, ctx.params.id);
      if (target.username === null) fail(409, "not_local", "This user has no local account");
      return json(newLink(ctx, "reset", target.id, PASSWORD_LINK_DAYS), 201);
    }),

    r("post", "/api/admin/users/:id/link-oidc", async (ctx) => {
      requireAdmin(ctx);
      const local = adminUser(ctx.db, ctx.params.id);
      const body = await bodyOf(ctx.request);
      const other = adminUser(ctx.db, String(body.oidc_user_id ?? ""));
      if (local.username === null) fail(409, "not_local", "This user has no local account");
      if (other.auth_methods.join() !== "oidc") fail(409, "not_oidc", "That user does not log in through OIDC only");
      if (other.disabled) fail(409, "oidc_user_disabled", "That OIDC account is disabled");
      if (!other.email || accountOf(ctx.db, other.id).email_verified === false) {
        fail(409, "email_unverified", "The OIDC provider has not verified that account's email");
      }
      if (!local.email || local.email.toLowerCase() !== other.email?.toLowerCase()) {
        fail(409, "email_mismatch", "The two accounts do not have the same email");
      }
      const typed = (key: string) => String(body[key] ?? "").trim().toLowerCase();
      if (typed("confirm_username") !== local.username?.toLowerCase() || typed("confirm_email") !== local.email?.toLowerCase()) {
        fail(400, "confirm_mismatch", "Type the local username and the OIDC account's email to confirm");
      }
      if (ctx.db.lines.some((l) => l.user_id === other.id)) {
        fail(409, "oidc_user_has_data", "The OIDC account already has data; only an unused account can be linked");
      }
      removeUser(ctx.db, other.id);
      accountOf(ctx.db, local.id).oidc = true;
      return json(adminUser(ctx.db, local.id));
    }),

    r("post", "/api/admin/invites", async (ctx) => {
      requireAdmin(ctx);
      const days = (await bodyOf(ctx.request)).days ?? 7;
      if (!Number.isInteger(days) || (days as number) < 1 || (days as number) > 30) invalid("days: out of range");
      adminLocal(ctx);
      return json(newLink(ctx, "invite", null, days as number), 201);
    }),

    r("get", "/api/admin/settings", (ctx) => {
      requireAdmin(ctx);
      return json({ registration_open: accountsOf(ctx.db).registrationOpen });
    }),

    r("patch", "/api/admin/settings", async (ctx) => {
      requireAdmin(ctx);
      const body = await bodyOf(ctx.request);
      if (typeof body.registration_open !== "boolean") invalid("registration_open: Input should be a valid boolean");
      accountsOf(ctx.db).registrationOpen = body.registration_open as boolean;
      return json({ registration_open: accountsOf(ctx.db).registrationOpen });
    }),

    r("get", "/api/admin/health", (ctx) => {
      requireAdmin(ctx);
      return json(healthOf(ctx.db));
    }),

    // ---- notifications ----
    r("get", "/api/notifications", ({ db, viewer }) => json(notificationsView(db, viewer, true))),

    r("put", "/api/notifications/settings", async ({ db, viewer, request }) => {
      notificationsOf(db, viewer).settings = settingsOf(await bodyOf(request));
      return json(notificationsView(db, viewer, false));
    }),

    r("post", "/api/notifications/targets", async ({ db, viewer, request }) => {
      const url = String((await bodyOf(request)).url ?? "").trim();
      if (!url) invalid("url: String should have at least 1 character");
      const kind = checkTargetUrl(url);
      const mine = notificationsOf(db, viewer);
      const limit = accountsOf(db).maxTargets;
      if (limit > 0 && !accountOf(db, viewer).is_admin && mine.targets.length >= limit) {
        fail(409, "too_many_targets", `At most ${limit} notification URLs`);
      }
      const target: MockTarget = {
        id: crypto.randomUUID(),
        kind,
        created_at: db.now,
        test_pending: false,
        tested_at: null,
        test_ok: null,
        url,
        pendingPolls: 0,
      };
      mine.targets.push(target);
      return json(publicTarget(target), 201);
    }),

    r("delete", "/api/notifications/targets/:id", ({ db, viewer, params }) => {
      const mine = notificationsOf(db, viewer);
      if (!mine.targets.some((t) => t.id === params.id)) notFound();
      mine.targets = mine.targets.filter((t) => t.id !== params.id);
      return noContent();
    }),

    r("post", "/api/notifications/targets/:id/test", ({ db, viewer, params }) => {
      if (!accountsOf(db).notificationsEnabled) fail(409, "notifications_disabled", "Notifications are switched off here");
      const target = notificationsOf(db, viewer).targets.find((t) => t.id === params.id) ?? notFound();
      target.test_pending = true;
      target.pendingPolls = 1;
      return json(publicTarget(target), 202);
    }),

    // ---- the user's own data ----
    r("get", "/api/account/export", () => {
      // An empty ZIP: just the end of central directory record.
      const zip = new Uint8Array([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
      return new Response(zip, {
        headers: {
          "Content-Type": "application/zip",
          "Content-Disposition": 'attachment; filename="bonnetje-export.zip"',
        },
      });
    }),

    r("delete", "/api/account", async ({ db, viewer, request }) => {
      const user = db.users.find((u) => u.id === viewer) ?? notFound();
      const expected = user.email || user.display_name || "delete my account";
      const confirm = String((await bodyOf(request)).confirm ?? "");
      if (confirm.trim().toLowerCase() !== expected.trim().toLowerCase()) {
        fail(422, "confirmation_mismatch", "Type your email address or name to delete your account");
      }
      removeUser(db, viewer);
      db.viewer = null;
      return noContent();
    }),
  ];
}
