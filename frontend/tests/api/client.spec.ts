import { afterEach, describe, expect, it, vi } from "vitest";
import { http, HttpResponse } from "msw";
import { server } from "../../src/mocks/node";
import { ApiError, request, safeNext } from "../../src/api/client";
import { forgetStoredAnswers, storedSince } from "../../src/api/storedAnswers";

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

  it("401 keeps the base path on the way to log in and back", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    const assign = unauthenticated("/bonnetje/receipts", { methods: ["local"], registration_open: false, setup_required: false });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/bonnetje/login?next=%2Fbonnetje%2Freceipts");
  });

  it("401 sends the browser to setup under the base path", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    const assign = unauthenticated("/bonnetje/", { methods: ["local"], registration_open: false, setup_required: true });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).toHaveBeenCalledWith("/bonnetje/setup");
  });

  it("401 on a login page under the base path is only raised", async () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    const assign = unauthenticated("/bonnetje/login", { methods: ["local"], registration_open: false, setup_required: false });
    await request("GET", "/api/me").catch(() => {});
    expect(assign).not.toHaveBeenCalled();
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

  it("safeNext falls back to the start page under the base path", () => {
    vi.stubEnv("BASE_URL", "/bonnetje/");
    expect(safeNext("//evil.example")).toBe("/bonnetje/");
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

describe("request without a connection", () => {
  const me = (id: string) => () => HttpResponse.json({ id, display_name: id });
  const noConnection = () => HttpResponse.error();

  it("answers a GET with the last stored answer of the same user and address", async () => {
    server.use(
      http.get("/api/me", me("a")),
      http.get("/api/lines", ({ request }) => HttpResponse.json([new URL(request.url).searchParams.get("from")])),
    );
    await request("GET", "/api/me");
    await request("GET", "/api/lines", { params: { from: "2026-01-01" } });
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/lines", { params: { from: "2026-01-01" } })).resolves.toEqual(["2026-01-01"]);
    await expect(request("GET", "/api/me")).resolves.toEqual({ id: "a", display_name: "a" });
  });

  it("never stores an answer in the demo", async () => {
    vi.stubEnv("VITE_DEMO", "1");
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([1])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines");
    vi.stubEnv("VITE_DEMO", undefined);
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/lines")).rejects.toThrow(TypeError);
    expect(storedSince.value).toBeNull();
  });

  it("never answers with a stored answer in the demo", async () => {
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([1])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines");
    vi.stubEnv("VITE_DEMO", "1");
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/lines")).rejects.toThrow(TypeError);
    await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
    expect(storedSince.value).toBeNull();
  });

  it("fails as before when nothing is stored for the address", async () => {
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines", { params: { from: "2026-01-01" } });
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/lines", { params: { from: "2026-02-01" } })).rejects.toThrow(TypeError);
  });

  it("never stores or replays a change", async () => {
    server.use(http.get("/api/me", me("a")), http.patch("/api/groups/g", () => HttpResponse.json({ id: "g" })));
    await request("GET", "/api/me");
    await request("PATCH", "/api/groups/g", { json: { name: "x" } });
    server.use(http.all("/api/*", noConnection));
    await expect(request("PATCH", "/api/groups/g", { json: { name: "x" } })).rejects.toThrow(TypeError);
    await expect(request("GET", "/api/groups/g")).rejects.toThrow(TypeError);
  });

  it("never stores answers that are not JSON", async () => {
    server.use(
      http.get("/api/me", me("a")),
      http.get("/api/export.csv", () => new HttpResponse("a,b", { headers: { "Content-Type": "text/csv" } })),
    );
    await request("GET", "/api/me");
    await request("GET", "/api/export.csv").catch(() => undefined);
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/export.csv")).rejects.toThrow(TypeError);
  });

  it("never replaces a 401 with a stored answer", async () => {
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([1])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines");
    window.history.replaceState(null, "", "/receipts");
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    server.use(
      http.get("/api/lines", () => HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })),
      http.get("/auth/config", () => HttpResponse.json({ methods: ["local"], setup_required: false })),
    );
    const err = (await request("GET", "/api/lines").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(401);
    expect(assign).toHaveBeenCalledWith("/login?next=%2Freceipts");
  });

  it("deletes everything stored on a 401, before going to log in", async () => {
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([1])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines");
    window.history.replaceState(null, "", "/receipts");
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign: vi.fn() } as Location);
    server.use(
      http.get("/api/lines", () => HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })),
      http.get("/auth/config", () => HttpResponse.json({ methods: ["local"], setup_required: false })),
    );
    await request("GET", "/api/lines").catch(() => undefined);
    server.use(http.get("/api/*", noConnection));
    await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
  });

  describe("on a slow network", () => {
    /** Answer GET /api/lines only once the returned function is called. */
    function slowLines(body: string[]) {
      let answer = () => {};
      const gate = new Promise<void>((resolve) => (answer = resolve));
      server.use(
        http.get("/api/lines", async () => {
          await gate;
          return HttpResponse.json(body);
        }),
      );
      return answer;
    }

    /** Track whether a promise has settled, and with what. */
    function watch<T>(promise: Promise<T>) {
      const state: { done: boolean; value?: T; error?: unknown } = { done: false };
      promise.then(
        (value) => Object.assign(state, { done: true, value }),
        (error: unknown) => Object.assign(state, { done: true, error }),
      );
      return state;
    }

    it("uses the stored answer after 5 seconds without an answer", async () => {
      server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json(["stored"])));
      await request("GET", "/api/me");
      await request("GET", "/api/lines");
      const answer = slowLines(["fresh"]);
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
      const lines = watch(request("GET", "/api/lines"));
      await vi.advanceTimersByTimeAsync(4900);
      expect(lines.done).toBe(false);
      await vi.advanceTimersByTimeAsync(100);
      await vi.waitFor(() => expect(lines.done).toBe(true));
      expect(lines.value).toEqual(["stored"]);
      expect(storedSince.value).not.toBeNull();
      answer();
    });

    it("uses a fresh answer that arrives within 5 seconds", async () => {
      server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json(["stored"])));
      await request("GET", "/api/me");
      await request("GET", "/api/lines");
      const answer = slowLines(["fresh"]);
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
      const lines = watch(request("GET", "/api/lines"));
      await vi.advanceTimersByTimeAsync(4000);
      answer();
      await vi.waitFor(() => expect(lines.done).toBe(true));
      await vi.advanceTimersByTimeAsync(5000);
      expect(lines.value).toEqual(["fresh"]);
      expect(storedSince.value).toBeNull();
    });

    it("waits for the network as long as it takes when nothing is stored", async () => {
      server.use(http.get("/api/me", me("a")));
      await request("GET", "/api/me");
      const answer = slowLines(["fresh"]);
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
      const lines = watch(request("GET", "/api/lines"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(lines.done).toBe(false);
      answer();
      await vi.waitFor(() => expect(lines.done).toBe(true));
      expect(lines.value).toEqual(["fresh"]);
    });
  });

  it("deletes everything stored when /api/me names another user, before any stored answer is used", async () => {
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json(["of a"])));
    await request("GET", "/api/me");
    await request("GET", "/api/lines");
    // User b's /api/me answers after the request for lines has failed.
    let answerMe = () => {};
    const meHeld = new Promise<void>((resolve) => (answerMe = resolve));
    server.use(
      http.get("/api/me", async () => {
        await meHeld;
        return HttpResponse.json({ id: "b", display_name: "b" });
      }),
      http.get("/api/lines", noConnection),
    );
    const meOfB = request("GET", "/api/me");
    const lines = request("GET", "/api/lines").then(
      (body) => ({ body }),
      (error: unknown) => ({ error }),
    );
    await new Promise((resolve) => setTimeout(resolve, 20));
    answerMe();
    await expect(meOfB).resolves.toEqual({ id: "b", display_name: "b" });
    expect(await lines).toEqual({ error: expect.any(TypeError) });
    server.use(http.get("/api/me", noConnection));
    await expect(request("GET", "/api/me")).resolves.toEqual({ id: "b", display_name: "b" });
  });

  it("forgets everything stored on request", async () => {
    server.use(http.get("/api/me", me("a")));
    await request("GET", "/api/me");
    await forgetStoredAnswers();
    server.use(http.get("/api/me", noConnection));
    await expect(request("GET", "/api/me")).rejects.toThrow(TypeError);
  });

  it("tells when the oldest stored answer in use arrived, until a fresh answer arrives", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-11-23T10:00:00Z"));
    server.use(http.get("/api/me", me("a")), http.get("/api/lines", () => HttpResponse.json([])));
    await request("GET", "/api/me");
    vi.setSystemTime(new Date("2026-11-23T11:00:00Z"));
    await request("GET", "/api/lines");
    expect(storedSince.value).toBeNull();
    server.use(http.get("/api/*", noConnection));
    await request("GET", "/api/lines");
    expect(storedSince.value).toBe(Date.parse("2026-11-23T11:00:00Z"));
    await request("GET", "/api/me");
    expect(storedSince.value).toBe(Date.parse("2026-11-23T10:00:00Z"));
    server.use(http.get("/api/lines", () => HttpResponse.json([])));
    await request("GET", "/api/lines");
    expect(storedSince.value).toBeNull();
  });
});
