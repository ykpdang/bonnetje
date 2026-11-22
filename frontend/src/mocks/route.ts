import { http, HttpResponse, type RequestHandler } from "msw";
import type { MockDb } from "./db";

/** Thrown inside a route to answer with the contract's error body. */
export class ApiFailure extends Error {
  constructor(
    public status: number,
    public detail: string,
    message: string,
    public extra: Record<string, unknown> = {},
    public headers: Record<string, string> = {},
  ) {
    super(message);
  }
}

export const fail = (
  status: number,
  detail: string,
  message: string,
  extra: Record<string, unknown> = {},
  headers: Record<string, string> = {},
): never => {
  throw new ApiFailure(status, detail, message, extra, headers);
};
export const notFound = () => fail(404, "not_found", "Not found");
export const invalid = (message: string) => fail(422, "invalid_request", message);

export interface Ctx {
  db: MockDb;
  viewer: string;
  request: Request;
  url: URL;
  params: Record<string, string>;
}

export type Method = "get" | "post" | "put" | "patch" | "delete";
type Result = Response | Promise<Response>;

export const json = (body: unknown, status = 200) => HttpResponse.json(body as never, { status });
export const noContent = () => new HttpResponse(null, { status: 204 });

export async function bodyOf(request: Request): Promise<Record<string, unknown>> {
  try {
    const data = await request.json();
    return data && typeof data === "object" ? (data as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/**
 * A handler that checks the CSRF header on changes and, under /api/, the session.
 *
 * An ApiFailure thrown by `fn` becomes the contract's error response.
 */
export function route(db: MockDb, method: Method, path: string, fn: (ctx: Ctx) => Result): RequestHandler {
  return http[method](path, async ({ request, params }) => {
    try {
      if (method !== "get" && request.headers.get("X-Requested-With") !== "bonnetje") {
        return json({ detail: "csrf", message: "Missing X-Requested-With header" }, 403);
      }
      if (db.viewer === null && path.startsWith("/api/")) {
        return json({ detail: "not_authenticated", message: "Not authenticated" }, 401);
      }
      const flat: Record<string, string> = {};
      for (const [k, v] of Object.entries(params)) flat[k] = Array.isArray(v) ? v[0] : (v as string);
      return await fn({ db, viewer: db.viewer ?? "", request, url: new URL(request.url), params: flat });
    } catch (e) {
      if (e instanceof ApiFailure) {
        return HttpResponse.json({ ...e.extra, detail: e.detail, message: e.message } as never, {
          status: e.status,
          headers: e.headers,
        });
      }
      throw e;
    }
  });
}

/** The users whose data a scope covers. A household the viewer is not in is a 404. */
export function scopeUsers(ctx: Ctx): string[] {
  const scope = ctx.url.searchParams.get("scope") ?? "me";
  if (scope === "me") return [ctx.viewer];
  if (scope.startsWith("household:")) {
    const h = ctx.db.households.find((x) => x.id === scope.slice("household:".length));
    if (h && h.members.some((m) => m.user_id === ctx.viewer)) return h.members.map((m) => m.user_id);
  }
  return notFound();
}
