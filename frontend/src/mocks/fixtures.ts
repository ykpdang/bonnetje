import type {
  CategoryNode,
  CategorySuggestion,
  Finding,
  Line,
  LineGroup,
  Product,
  Receipt,
  Summary,
} from "../api/types";
import type { MockDb, MockTaxonomyNode, StoredGroup } from "./db";
import { priced } from "./prices";

/** Hand-written spending data with round numbers, so tests can assert exact totals. */

export const USER_A = "11111111-1111-1111-1111-111111111111";
export const USER_B = "22222222-2222-2222-2222-222222222222";

export const HOUSEHOLD_ID = "33333333-3333-3333-3333-333333333333";

export const LOGIN_URLS = {
  ios: "https://login.ah.nl/secure/oauth/authorize?client_id=appie-ios&redirect_uri=appie://login-exit&response_type=code",
  android: "https://login.ah.nl/secure/oauth/authorize?client_id=appie-android&redirect_uri=appie://login-exit&response_type=code&theme=LIGHT",
};

const cat = (id: number, name: string): CategoryNode => ({ id, name });

export const taxonomy: MockTaxonomyNode[] = [
  { id: 1101, name: "Zuivel, eieren", parent_id: null },
  { id: 11, name: "Melk", parent_id: 1101 },
  { id: 111, name: "Halfvolle melk", parent_id: 11 },
  { id: 12, name: "Kaas", parent_id: 1101 },
  { id: 121, name: "Jonge kaas", parent_id: 12 },
  { id: 6401, name: "Groente, aardappelen", parent_id: null },
  { id: 64, name: "Fruit", parent_id: 6401 },
  { id: 65, name: "Groenten", parent_id: 6401 },
  { id: 1301, name: "Brood, gebak", parent_id: null },
  { id: 13, name: "Brood", parent_id: 1301 },
  { id: 2101, name: "Frisdrank, sappen, water", parent_id: null },
  { id: 21, name: "Frisdrank", parent_id: 2101 },
  { id: 2201, name: "Chips, noten, snoep", parent_id: null },
  { id: 22, name: "Snacks", parent_id: 2201 },
];

function product(webshop: number, title: string, path: CategoryNode[], size: string | null = null): Product {
  return {
    webshop_id: webshop,
    hq_id: 900000 + webshop,
    title,
    brand: title.split(" ")[0],
    sales_unit_size: size,
    image_url: null,
    category_path: path,
    category_estimated: false,
    estimated_from: null,
  };
}

const P_MILK = [cat(1101, "Zuivel, eieren"), cat(11, "Melk"), cat(111, "Halfvolle melk")];
const P_CHEESE = [cat(1101, "Zuivel, eieren"), cat(12, "Kaas"), cat(121, "Jonge kaas")];
const P_FRUIT = [cat(6401, "Groente, aardappelen"), cat(64, "Fruit")];
const P_BREAD = [cat(1301, "Brood, gebak"), cat(13, "Brood")];
const P_COLA = [cat(2101, "Frisdrank, sappen, water"), cat(21, "Frisdrank")];
const P_CHIPS = [cat(2201, "Chips, noten, snoep"), cat(22, "Snacks")];

export const products: Product[] = [
  product(1001, "AH Halfvolle melk", P_MILK, "1 l"),
  product(1002, "AH Jonge kaas", P_CHEESE, "500 g"),
  product(2001, "AH Bananen", P_FRUIT),
  product(2002, "AH Avocado", P_FRUIT),
  product(3001, "AH Volkoren brood", P_BREAD),
  product(4001, "Lays chips", P_CHIPS),
  product(4002, "Coca-Cola fles", P_COLA),
];

const pathByWebshop = new Map(products.map((p) => [p.webshop_id, p.category_path]));
const sizeByWebshop = new Map(products.map((p) => [p.webshop_id, p.sales_unit_size]));

/** Own groups of USER_A. "veg" holds a Groente node, so Groente, aardappelen is a rest bucket. */
export const groups: StoredGroup[] = [
  { id: "dairy", name: "Zuivel", color: "#2563eb", taxonomy_ids: [11, 12], user_id: USER_A },
  { id: "drinks", name: "Borrel", color: "#d97706", taxonomy_ids: [21, 22], user_id: USER_A },
  { id: "veg", name: "Groenten", color: "#16a34a", taxonomy_ids: [65], user_id: USER_A },
];

export const GROUP_DAIRY: LineGroup = {
  key: "group:dairy",
  kind: "group",
  name: "Zuivel",
  color: "#2563eb",
  rest: false,
};
export const GROUP_DRINKS: LineGroup = {
  key: "group:drinks",
  kind: "group",
  name: "Borrel",
  color: "#d97706",
  rest: false,
};
/** Part of this AH category moved into own groups, so it is a "rest" bucket. */
export const AH_VEGETABLES: LineGroup = {
  key: "ah:6401",
  kind: "ah",
  name: "Groente, aardappelen",
  color: null,
  rest: true,
};
export const AH_BREAD: LineGroup = {
  key: "ah:1301",
  kind: "ah",
  name: "Brood, gebak",
  color: null,
  rest: false,
};
export const UNKNOWN: LineGroup = { key: "unknown", kind: "unknown", name: "", color: null, rest: false };

interface LineSpec {
  receipt: number;
  user: string;
  at: string;
  name: string;
  group: LineGroup;
  amount: number;
  discount?: number;
  deposit?: number;
  flag?: "B" | "BB";
  quantity?: number;
  webshop?: number | null;
  drill?: CategoryNode[];
}

let nextLineId = 1;

function line(s: LineSpec): Line {
  const discount = s.discount ?? 0;
  const resolved = s.webshop !== null && s.webshop !== undefined;
  return {
    id: nextLineId++,
    receipt_id: s.receipt,
    user_id: s.user,
    purchased_at: s.at,
    hq_id: 900000 + (s.webshop ?? 0),
    webshop_id: s.webshop ?? null,
    name: s.name,
    title: resolved ? s.name : null,
    image_url: null,
    quantity: s.quantity ?? 1,
    weight_amount: null,
    weight_unit: null,
    ...priced({
      quantity: s.quantity ?? 1,
      weight_amount: null,
      weight_unit: null,
      unit_price_cents: null,
      amount_cents: s.amount,
      sales_unit_size: resolved ? (sizeByWebshop.get(s.webshop!) ?? null) : null,
    }),
    discount_share_cents: discount,
    net_cents: s.amount + discount,
    deposit_cents: s.deposit ?? 0,
    discount_flag: s.flag ?? null,
    category_path: resolved ? (pathByWebshop.get(s.webshop!) ?? []) : [],
    group: s.group,
    drill_path: s.drill ?? [],
    category_estimated: false,
    excluded: false,
  };
}

const MILK = { name: "AH Halfvolle melk", group: GROUP_DAIRY, webshop: 1001, drill: [cat(11, "Melk"), cat(111, "Halfvolle melk")] };
const CHEESE = { name: "AH Jonge kaas", group: GROUP_DAIRY, webshop: 1002, drill: [cat(12, "Kaas"), cat(121, "Jonge kaas")] };
const BANANAS = { name: "AH Bananen", group: AH_VEGETABLES, webshop: 2001, drill: [cat(64, "Fruit")] };
const AVOCADO = { name: "AH Avocado", group: AH_VEGETABLES, webshop: 2002, drill: [cat(64, "Fruit")] };
const BREAD = { name: "AH Volkoren brood", group: AH_BREAD, webshop: 3001, drill: [cat(13, "Brood")] };
const COLA = { name: "Coca-Cola fles", group: GROUP_DRINKS, webshop: 4002, drill: [cat(21, "Frisdrank")] };
const CHIPS = { name: "Lays chips", group: GROUP_DRINKS, webshop: 4001, drill: [cat(22, "Snacks")] };
const MISC = { name: "DIV ARTIKEL", group: UNKNOWN, webshop: null, drill: [] as CategoryNode[] };

const R1 = { receipt: 1, user: USER_A, at: "2026-10-05T10:00:00Z" };
const R2 = { receipt: 2, user: USER_B, at: "2026-10-19T16:00:00Z" };
const R3 = { receipt: 3, user: USER_A, at: "2026-11-03T10:00:00Z" };
const R4 = { receipt: 4, user: USER_B, at: "2026-11-10T16:00:00Z" };
const R5 = { receipt: 5, user: USER_A, at: "2026-11-17T10:00:00Z" };
const R6 = { receipt: 6, user: USER_A, at: "2025-11-12T10:00:00Z" };

export const lines: Line[] = [
  // Receipt 1, October. Total 1290.
  line({ ...R1, ...MILK, amount: 129 }),
  line({ ...R1, ...CHEESE, amount: 599, discount: -100, flag: "B" }),
  line({ ...R1, ...BANANAS, amount: 249 }),
  line({ ...R1, ...BREAD, amount: 189 }),
  line({ ...R1, ...COLA, amount: 199, deposit: 25 }),
  // Receipt 2, October. Total 1207.
  line({ ...R2, ...MILK, amount: 258, quantity: 2 }),
  line({ ...R2, ...AVOCADO, amount: 398, discount: -98, flag: "BB" }),
  line({ ...R2, ...MISC, amount: 350 }),
  line({ ...R2, ...CHIPS, amount: 299 }),
  // Receipt 3, November. Total 1539.
  line({ ...R3, ...MILK, amount: 129 }),
  line({ ...R3, ...CHEESE, amount: 599, discount: -100, flag: "B" }),
  line({ ...R3, ...BANANAS, amount: 249 }),
  line({ ...R3, ...BREAD, amount: 189 }),
  line({ ...R3, ...COLA, amount: 199, deposit: 25 }),
  line({ ...R3, ...CHIPS, amount: 299, discount: -50, flag: "B" }),
  // Receipt 4, November. Lines add up to 1097, stamps are 50, the receipt total is 1152.
  line({ ...R4, ...MILK, amount: 258, quantity: 2 }),
  line({ ...R4, ...AVOCADO, amount: 398, discount: -98, flag: "BB" }),
  line({ ...R4, ...MISC, amount: 350 }),
  line({ ...R4, ...BREAD, amount: 189 }),
  // Receipt 5, November. Total 1201.
  line({ ...R5, ...MILK, amount: 129 }),
  line({ ...R5, ...CHEESE, amount: 599 }),
  line({ ...R5, ...BANANAS, amount: 249 }),
  line({ ...R5, ...COLA, amount: 199, deposit: 25 }),
  // Receipt 6, November last year. Total 567.
  line({ ...R6, ...MILK, amount: 129 }),
  line({ ...R6, ...BREAD, amount: 189 }),
  line({ ...R6, ...BANANAS, amount: 249 }),
];

function receipt(
  r: typeof R1,
  store: string,
  total: number,
  discount: number,
  count: number,
  stamps = 0,
): Receipt {
  return {
    id: r.receipt,
    user_id: r.user,
    purchased_at: r.at,
    store,
    total_cents: total,
    discount_total_cents: discount,
    stamps_cents: stamps,
    line_count: count,
    excluded: false,
    tags: [],
  };
}

export const receipts: Receipt[] = [
  receipt(R1, "AH Centrum, Amsterdam", 1290, -100, 5),
  receipt(R2, "AH Oost, Amsterdam", 1207, -98, 4),
  receipt(R3, "AH Centrum, Amsterdam", 1539, -150, 6),
  receipt(R4, "AH Oost, Amsterdam", 1152, -98, 4, 50),
  receipt(R5, "AH Centrum, Amsterdam", 1201, 0, 4),
  receipt(R6, "AH Centrum, Amsterdam", 567, 0, 3),
];

export const summary: Summary = { first_purchase_at: R6.at, receipt_count: receipts.length };

/** A fixed list with one finding of each kind. */
export const anomalies: Finding[] = [
  {
    kind: "spend_up",
    total_cents: 84480,
    usual_cents: 49077,
    drivers: [{ group: GROUP_DAIRY, extra_cents: 5745 }],
    last_year_cents: null,
  },
  {
    kind: "category_spike",
    group: GROUP_DAIRY,
    current_cents: 4000,
    usual_cents: 2200,
    top_product: { webshop_id: 1002, title: "AH Jonge kaas", cents: 1198 },
  },
  {
    kind: "price_rise",
    webshop_id: 1002,
    title: "AH Jonge kaas",
    unit: "kg",
    before_cents: 998,
    now_cents: 1198,
    months_high: 12,
    yearly_extra_cents: 2400,
    before_size: null,
    now_size: null,
    now_pack_cents: null,
  },
  {
    kind: "switched",
    from_webshop_id: 9001,
    from_title: "Arla Halfvolle melk",
    to_webshop_id: 1001,
    to_title: "AH Halfvolle melk",
    unit: "l",
    from_cents: 159,
    to_cents: 135,
    monthly_change_cents: -108,
  },
  { kind: "staple_lapsed", webshop_id: 3001, title: "AH Volkoren brood", usual_days: 20, last_bought: "2026-07-26" },
  { kind: "new_regular", webshop_id: 4001, title: "Lays chips", times: 4, weeks_window: 8, spent_cents: 1280 },
];

// ---- Product facts and category suggestions ----

/** AH's facts and today's prices for the milk; the other products have none. */
export const productExtras: NonNullable<MockDb["productExtras"]> = {
  1001: {
    facts: {
      nutri_score: "A",
      nutrition_basis: "100 ml",
      nutrients: [
        { code: "ENER-", name: "Energie", value: "195 kJ (46 kcal)" },
        { code: "FAT", name: "Vet", value: "1.5 g" },
        { code: "FASAT", name: "waarvan verzadigd", value: "1 g" },
        { code: "CHOAVL", name: "Koolhydraten", value: "4.7 g" },
        { code: "SUGAR-", name: "waarvan suikers", value: "4.7 g" },
        { code: "PRO-", name: "Eiwitten", value: "3.5 g" },
        { code: "SALTEQ", name: "Zout", value: "0.1 g" },
      ],
      ingredients: "Halfvolle MELK.",
      allergens_contains: ["Melk"],
      allergens_may_contain: [],
      flags: ["vegetarian", "gluten_free"],
      net_contents: [{ amount: 1000, unit: "ml" }],
      storage: ["Gekoeld bewaren, max. 7°C."],
      origin: ["Nederland"],
      gtin: "08710400000000",
      availability: null,
      availability_label: null,
    },
    today: {
      fetched_at: "2026-11-20T06:00:00Z",
      was_cents: 129,
      now_cents: 129,
      unit_price_cents: 129,
      unit_price_unit: "l",
      offer: null,
    },
    personal_offer: null,
  },
};

/** The unknown "DIV ARTIKEL" (hq id 900000) has a suggested category. */
export const suggestions: CategorySuggestion[] = [
  { hq_id: 900000, path: [cat(2201, "Chips, noten, snoep"), cat(22, "Snacks")], title: "AH Borrelnootjes", score: 0.6 },
];

/** The whole fixture dataset. USER_A is logged in and shares a household with USER_B. */
export const fixtures: MockDb = {
  now: "2026-11-21T12:00:00Z",
  viewer: USER_A,
  users: [
    { id: USER_A, email: "anna@example.com", display_name: "Anna" },
    { id: USER_B, email: "ben@example.com", display_name: "Ben" },
  ],
  taxonomy,
  products,
  receipts,
  lines,
  groups,
  overrides: [],
  ahAccounts: {
    [USER_A]: {
      status: "ok",
      platform: "ios",
      last_sync_at: "2026-11-21T08:00:00Z",
      last_sync_error: null,
      last_sync_warning: null,
      sync: { state: "idle", done: 0, total: null },
      login_urls: LOGIN_URLS,
    },
    [USER_B]: {
      status: "not_linked",
      platform: null,
      last_sync_at: null,
      last_sync_error: null,
      last_sync_warning: null,
      sync: { state: "idle", done: 0, total: null },
      login_urls: LOGIN_URLS,
    },
  },
  households: [
    {
      id: HOUSEHOLD_ID,
      name: "Thuis",
      members: [
        { user_id: USER_A, display_name: "Anna", role: "owner", joined_at: "2026-09-01T10:00:00Z" },
        { user_id: USER_B, display_name: "Ben", role: "member", joined_at: "2026-09-02T10:00:00Z" },
      ],
    },
  ],
  invites: [],
  anomalies,
  budgets: {
    [`me:${USER_A}`]: { total_cents: 4000, categories: [{ key: "group:dairy", amount_cents: 1500 }] },
    [`household:${HOUSEHOLD_ID}`]: { total_cents: 5000, categories: [] },
  },
  inflation: {
    change: 0.062,
    current_from: "2026-08-22",
    current_to: "2026-11-21",
    base_from: "2025-08-22",
    base_to: "2025-11-21",
    products: 14,
    coverage: 0.48,
    contributors: [
      { webshop_id: 1002, title: "AH Jonge kaas", unit: "kg", before_cents: 998, now_cents: 1198, change: 0.2, weight: 0.2, contribution: 0.04 },
      { webshop_id: 1001, title: "AH Halfvolle melk", unit: "l", before_cents: 125, now_cents: 129, change: 0.032, weight: 0.15, contribution: 0.0048 },
    ],
  },
  depositReturns: [{ user_id: USER_A, at: "2026-11-17T10:00:00Z", cents: 50 }],
  depositTrackedSince: "2026-10-01",
  productExtras,
  suggestions,
  // November: Anna got 60 Premium off receipt 5, Ben redeemed 100 of Mijn AH Miles on receipt 4.
  extraDiscounts: [
    { user_id: USER_A, at: R5.at, kind: "premium", amount_cents: -60 },
    { user_id: USER_B, at: R4.at, kind: "receipt", amount_cents: -100 },
  ],
  // Anna's last sync could not read one receipt, and her receipt 1 is 10 cents off; Ben has one of each too.
  unparsed: [
    {
      user_id: USER_A,
      id: 1,
      kind: "receipt",
      ah_id: "AH-RECEIPT-7",
      purchased_at: "2026-11-20T17:30:00Z",
      format: "receipt.gql.2",
      field: "posReceiptDetails.total",
      error: "total missing",
      found_at: "2026-11-21T08:00:00Z",
    },
    {
      user_id: USER_B,
      id: 2,
      kind: "receipt",
      ah_id: "AH-RECEIPT-8",
      purchased_at: null,
      format: "receipt.gql.2",
      field: null,
      error: "receipt detail missing",
      found_at: "2026-11-21T08:00:00Z",
    },
  ],
  unreconciled: [
    { user_id: USER_A, id: R1.receipt, purchased_at: R1.at, store: "AH Centrum, Amsterdam", total_cents: 1290, diff_cents: 10 },
    { user_id: USER_B, id: R2.receipt, purchased_at: R2.at, store: "AH Oost, Amsterdam", total_cents: 1207, diff_cents: -5 },
  ],
};
