import { afterEach, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { server } from "../../src/mocks/node";
import { ApiError, request, safeNext } from "../../src/api/client";

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("request", () => {
  it("sends csrf header on POST", async () => {
    let header: string | null = null;
    server.use(
      http.post("/api/groups", ({ request }) => {
        header = request.headers.get("X-Requested-With");
        return HttpResponse.json({ id: "g" }, { status: 201 });
      }),
    );
    await request("POST", "/api/groups", { json: { name: "a", color: "#fff" } });
    expect(header).toBe("bonnetje");
  });

  it("omits csrf header on GET", async () => {
    let header: string | null = "unset";
    server.use(
      http.get("/api/me", ({ request }) => {
        header = request.headers.get("X-Requested-With");
        return HttpResponse.json({});
      }),
    );
    await request("GET", "/api/me");
    expect(header).toBeNull();
  });

  /** Answer /api/me with 401 and the login config with `methods`; return the spy on location.assign. */
  function unauthenticated(path: string, config: Record<string, unknown> | null) {
    window.history.replaceState(null, "", path);
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({
      ...window.location,
      assign,
    } as Location);
    server.use(
      http.get("/api/me", () => HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })),
      http.get("/auth/config", () =>
        config ? HttpResponse.json(config) : HttpResponse.json({ detail: "x" }, { status: 500 }),
      ),
    );
    return assign;
  }

  it("401 sends the browser to the login page with next when local accounts are on", async () => {
    const assign = unauthenticated("/receipts?x=1", { methods: ["local", "oidc"], registration_open: false, setup_required: false });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/login?next=%2Freceipts%3Fx%3D1");
  });

  it("401 sends the browser to the server's login when only OIDC is on", async () => {
    const assign = unauthenticated("/receipts?x=1", { methods: ["oidc"], registration_open: false, setup_required: false });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/auth/login?next=%2Freceipts%3Fx%3D1");
  });

  it("401 sends the browser to setup while no user exists", async () => {
    const assign = unauthenticated("/", { methods: ["local"], registration_open: false, setup_required: true });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/setup");
  });

  it("401 falls back to the server's login when the config cannot be read", async () => {
    const assign = unauthenticated("/receipts", null);
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/auth/login?next=%2Freceipts");
  });

  it("401 on a login page or from /auth/ is only raised", async () => {
    const assign = unauthenticated("/login", { methods: ["local"], registration_open: false, setup_required: false });
    await request("GET", "/api/me").catch(() => {});
    window.history.replaceState(null, "", "/receipts");
    server.use(
      http.post("/auth/local/login", () => HttpResponse.json({ detail: "invalid_credentials" }, { status: 401 })),
    );
    const err = (await request("POST", "/auth/local/login", { json: {} }).catch((e: unknown) => e)) as ApiError;
    expect(err.detail).toBe("invalid_credentials");
    expect(assign).not.toHaveBeenCalled();
  });

  it("reads Retry-After into the error", async () => {
    server.use(
      http.post("/auth/local/login", () =>
        HttpResponse.json({ detail: "too_many_attempts" }, { status: 429, headers: { "Retry-After": "120" } }),
      ),
    );
    const err = (await request("POST", "/auth/local/login", { json: {} }).catch((e: unknown) => e)) as ApiError;
    expect(err.retryAfter).toBe(120);
  });

  it.each([
    ["/receipts?x=1", "/receipts?x=1"],
    [null, "/"],
    ["//evil.example", "/"],
    ["/\\evil.example", "/"],
    ["https://evil.example", "/"],
    ["/a\nb", "/"],
  ])("safeNext(%j) is %j", (value, expected) => {
    expect(safeNext(value)).toBe(expected);
  });

  it("error body becomes ApiError", async () => {
    server.use(
      http.post("/api/ah-account/link", () =>
        HttpResponse.json(
          { detail: "no_code_found", message: "No code" },
          { status: 422 },
        ),
      ),
    );
    const err = (await request("POST", "/api/ah-account/link", {
      json: { text: "x" },
    }).catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(422);
    expect(err.detail).toBe("no_code_found");
    expect(err.message).toBe("No code");
  });

  it("returns undefined for 204", async () => {
    server.use(
      http.delete("/api/groups/g", () => new HttpResponse(null, { status: 204 })),
    );
    await expect(request("DELETE", "/api/groups/g")).resolves.toBeUndefined();
  });

  it("encodes query params", async () => {
    let url = "";
    server.use(
      http.get("/api/lines", ({ request }) => {
        url = request.url;
        return HttpResponse.json([]);
      }),
    );
    await request("GET", "/api/lines", { params: { scope: "household:1", from: "2026-01-01" } });
    expect(new URL(url).searchParams.get("scope")).toBe("household:1");
    expect(new URL(url).searchParams.get("from")).toBe("2026-01-01");
  });
});
