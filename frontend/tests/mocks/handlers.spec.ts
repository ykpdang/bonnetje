import { describe, expect, it } from "vitest";
import type { Line } from "../../src/api/types";
import { fixtures, HOUSEHOLD_ID, USER_A, USER_B } from "../../src/mocks/fixtures";
import { generateDataset } from "../../src/mocks/generate";

const CSRF = { "X-Requested-With": "bonnetje" };

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  expect(res.status).toBe(200);
  return (await res.json()) as T;
}

function send(method: string, path: string, body?: unknown, headers: Record<string, string> = CSRF) {
  return fetch(path, {
    method,
    headers: { ...headers, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

// The page tests run against this mock, so these pin the rules they rely on.
describe("lines", () => {
  it("returns only the viewer's lines within inclusive Amsterdam dates", async () => {
    const lines = await get<Line[]>("/api/lines?scope=me&from=2026-10-05&to=2026-11-03");
    expect(new Set(lines.map((l) => l.receipt_id))).toEqual(new Set([1, 3]));
    expect(lines.every((l) => l.user_id === USER_A)).toBe(true);
    const day = await get<Line[]>("/api/lines?scope=me&from=2026-11-03&to=2026-11-03");
    expect(new Set(day.map((l) => l.receipt_id))).toEqual(new Set([3]));
  });

  it("returns both members' lines for a household scope", async () => {
    const lines = await get<Line[]>(`/api/lines?scope=household:${HOUSEHOLD_ID}&from=2026-10-01&to=2026-10-31`);
    expect(new Set(lines.map((l) => l.user_id))).toEqual(new Set([USER_A, USER_B]));
  });

  it("gives 404 for an unknown household", async () => {
    const res = await fetch("/api/lines?scope=household:nope&from=2026-10-01&to=2026-10-31");
    expect(res.status).toBe(404);
    expect((await res.json()).detail).toBe("not_found");
  });
});

describe("csrf and auth", () => {
  it("rejects a non-GET request without the header", async () => {
    const res = await send("POST", "/api/groups", { name: "x", color: "#000000" }, {});
    expect(res.status).toBe(403);
    expect(await res.json()).toMatchObject({ detail: "csrf" });
  });

  it("answers 401 when logged out", async () => {
    const db = structuredClone(fixtures);
    db.viewer = null;
    const { server } = await import("../../src/mocks/node");
    const { handlers } = await import("../../src/mocks/handlers");
    server.use(...handlers(db));
    const res = await fetch("/api/me");
    expect(res.status).toBe(401);
    expect((await res.json()).detail).toBe("not_authenticated");
  });
});

describe("export and households", () => {
  it("exports csv with the contract columns", async () => {
    const res = await fetch("/api/export.csv?scope=me&from=2026-10-05&to=2026-10-05");
    expect(res.headers.get("content-type")).toContain("text/csv");
    const rows = (await res.text()).trim().split("\r\n");
    expect(rows[0]).toBe(
      "date,receipt_id,member,receipt_text,product,category_path,group,quantity,weight,unit_price,amount,discount_share,net_amount,excluded",
    );
    expect(rows).toHaveLength(6);
    expect(rows[2]).toBe(
      '2026-10-05,1,,AH Jonge kaas,AH Jonge kaas,"Zuivel, eieren > Kaas > Jonge kaas",Zuivel,1,,,5.99,-1.00,4.99,no',
    );
  });

  it("creates, renames and deletes a household", async () => {
    const res = await send("POST", "/api/households", { name: "Work" });
    expect(res.status).toBe(201);
    const h = await res.json();
    expect(h.members[0]).toMatchObject({ user_id: USER_A, role: "owner" });
    const renamed = await send("PATCH", `/api/households/${h.id}`, { name: "Office" });
    expect((await renamed.json()).name).toBe("Office");
    expect((await send("DELETE", `/api/households/${h.id}`)).status).toBe(204);
    expect((await fetch(`/api/households/${h.id}`)).status).toBe(404);
  });

  it("creates an invite, previews it and accepts it once", async () => {
    const created = await send("POST", `/api/households/${HOUSEHOLD_ID}/invites`);
    expect(created.status).toBe(201);
    const invite = await created.json();
    expect(invite.url).toMatch(/\/invite\/[\w-]+$/);
    const token = invite.url.split("/").pop();
    const preview = await get<{ household_name: string; inviter_name: string }>(`/api/invites/${token}`);
    expect(preview.household_name).toBeTruthy();
    expect(preview.inviter_name).toBeTruthy();
    expect((await send("POST", `/api/invites/${token}/accept`)).status).toBe(422);
    const accepted = await send("POST", `/api/invites/${token}/accept`, { confirm: true });
    expect(accepted.status).toBe(200);
    const again = await send("POST", `/api/invites/${token}/accept`, { confirm: true });
    expect(again.status).toBe(410);
    expect((await again.json()).detail).toBe("invite_invalid");
    expect((await fetch(`/api/invites/${token}`)).status).toBe(410);
    expect((await send("POST", "/api/invites/bogus/accept", { confirm: true })).status).toBe(410);
    expect((await fetch("/api/invites/bogus")).status).toBe(404);
  });
});

describe("generateDataset", () => {
  it("is deterministic", () => {
    expect(generateDataset(1)).toEqual(generateDataset(1));
    expect(generateDataset(1)).not.toEqual(generateDataset(2));
  });
});
