import { checkUser, ME_PATH, recall, remember } from "./storedAnswers";

/** Error raised for any non-2xx API response. */
export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    message: string,
    /** Extra fields of the error body, such as the keys the API refused. */
    public body: Record<string, unknown> = {},
    /** Seconds from the Retry-After header, or null without one. */
    public retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface RequestOptions {
  /** Query parameters; URLSearchParams can repeat a key. */
  params?: Record<string, string> | URLSearchParams;
  json?: unknown;
  form?: FormData;
}

/** Pages that work without a session; a 401 there never sends the browser away. */
export const PUBLIC_PATHS = ["/login", "/setup", "/register", "/reset-password"];

/** Whether a path is one of the pages that work without a session. */
export function isPublicPath(path: string): boolean {
  return PUBLIC_PATHS.some((p) => path === p || path.startsWith(`${p}/`));
}

/**
 * Keep a path to return to after login only when it stays on this site.
 *
 * :return: the path, or "/" for anything a browser could read as another host.
 */
export function safeNext(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return "/";
  if ([...value].some((c) => c.charCodeAt(0) < 0x20 || c.charCodeAt(0) === 0x7f)) return "/";
  return value;
}

/**
 * Where to log in, returning to `next` afterwards.
 *
 * The app's own login page when the server has local accounts or still needs its
 * first admin; else the server's /auth/login, which goes to the login provider
 * (or logs in at once in dev mode).
 *
 * :return: the address to send the browser to.
 */
export async function loginTarget(next: string): Promise<string> {
  const query = `next=${encodeURIComponent(next)}`;
  try {
    const res = await fetch("/auth/config", { credentials: "same-origin" });
    if (res.ok) {
      const config = (await res.json()) as { methods?: string[]; setup_required?: boolean };
      if (config.setup_required) return "/setup";
      if (config.methods?.includes("local")) return `/login?${query}`;
    }
  } catch {
    // Without the config, the server's login is the safe choice.
  }
  return `/auth/login?${query}`;
}

/** Send the browser to log in, unless it is on a page that works without a session. */
async function goToLogin() {
  const { pathname, search } = window.location;
  if (isPublicPath(pathname)) return;
  window.location.assign(await loginTarget(pathname + search));
}

/** Whether a response carries JSON. */
function isJson(res: Response): boolean {
  return /^application\/json\b/i.test(res.headers.get("Content-Type") ?? "");
}

/**
 * Send an API request.
 *
 * Non-GET requests carry the CSRF header. A 401 from the API sends the browser
 * to log in, returning to the current path afterwards. A 401 from /auth/ (a
 * wrong password) is only raised.
 *
 * The JSON answers of GET requests to /api/ are stored on the device. When such
 * a request cannot reach the server, the stored answer of the same address is
 * returned instead, if there is one.
 *
 * :return: the parsed JSON body, or undefined for an empty response.
 * :raises ApiError: for any non-2xx status.
 * :raises TypeError: when the server cannot be reached and nothing is stored.
 */
export function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
  const answer = send<T>(method, path, opts);
  if (method === "GET" && path === ME_PATH) checkUser(answer);
  return answer;
}

async function send<T>(method: string, path: string, opts: RequestOptions): Promise<T> {
  let url = path;
  if (opts.params) {
    url += "?" + new URLSearchParams(opts.params).toString();
  }
  const storable = method === "GET" && path.startsWith("/api/");
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-Requested-With"] = "bonnetje";
  let body: BodyInit | undefined;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.json);
  } else if (opts.form) {
    body = opts.form;
  }

  let res: Response;
  try {
    res = await fetch(url, { method, headers, body, credentials: "same-origin" });
  } catch (error) {
    const stored = storable ? await recall(url) : undefined;
    if (stored) return stored.body as T;
    throw error;
  }

  if (res.status === 401 && !path.startsWith("/auth/")) {
    await goToLogin();
  }
  if (!res.ok) {
    let detail = "unknown";
    let message = res.statusText;
    let body: Record<string, unknown> = {};
    try {
      const data = await res.json();
      body = data;
      detail = data.detail ?? detail;
      message = data.message ?? message;
    } catch {
      // Body is not JSON; keep the defaults.
    }
    const wait = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, detail, message, body, Number.isFinite(wait) && wait > 0 ? wait : null);
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (storable && text && isJson(res)) remember(url, data);
  return data as T;
}
