import { TZDate } from "@date-fns/tz";
import type {
  AhAccount,
  Finding,
  Household,
  Line,
  Product,
  Receipt,
} from "../api/types";
import type { MockDb, MockTaxonomyNode, MockUser, StoredGroup } from "./db";
import { LOGIN_URLS, USER_A, USER_B } from "./fixtures";
import { priced } from "./prices";
import { resolveLine } from "./resolve";

const TIME_ZONE = "Europe/Amsterdam";
const DEFAULT_TODAY = "2026-11-21";
const MONTHS_BACK = 15;
export const STORES = ["AH Centrum, Amsterdam", "AH Oost, Amsterdam", "AH Jordaan, Amsterdam", "AH XL, Zaandam"];
/** Receipt lines without a known product: hq id and receipt text. */
export const UNKNOWN_ITEMS: [number, string][] = [
  [800001, "DIV ARTIKEL"],
  [800002, "ZEGEL"],
  [800003, "AH BONUSBOX"],
  [800004, "ACTIE ARTIKEL"],
];

/** Leaf category: name, product titles, flags (w: priced per kg, d: has deposit). */
type Leaf = [string, string[], string?];
type Sub = [string, Leaf[]];
type Top = [string, Sub[]];

const CATALOG: Top[] = [
  ["Groente, aardappelen", [
    ["Aardappelen", [["Kruimige aardappelen", ["AH Kruimige aardappelen 2,5 kg", "AH Bakaardappelen 1 kg", "AH Nieuwe aardappelen 1 kg"]]]],
    ["Groenten", [
      ["Tomaten", ["AH Trostomaten", "AH Cherrytomaten 250 g", "AH Roma tomaten"], "w"],
      ["Paprika, courgette", ["AH Paprika rood", "AH Courgette", "AH Aubergine"], "w"],
      ["Sla, komkommer", ["AH Komkommer", "AH IJsbergsla", "AH Rucola 75 g", "AH Spinazie 300 g"]],
    ]],
  ]],
  ["Fruit, verse sappen", [
    ["Fruit", [
      ["Bananen, appels", ["AH Bananen", "AH Elstar appels", "AH Conference peren"], "w"],
      ["Citrus", ["AH Mandarijnen", "AH Sinaasappels 2 kg", "AH Citroenen"]],
      ["Bessen", ["AH Blauwe bessen 125 g", "AH Aardbeien 400 g", "AH Druiven 500 g", "AH Frambozen 125 g"]],
    ]],
  ]],
  ["Vlees", [
    ["Kip", [["Kipfilet", ["AH Kipfilet", "AH Kippendijen", "AH Kip drumsticks", "AH Kipshoarma"], "w"]]],
    ["Rund, varken", [
      ["Gehakt", ["AH Rundergehakt", "AH Half om half gehakt", "AH Varkensgehakt"], "w"],
      ["Worst, spek", ["AH Rookworst 250 g", "AH Spekblokjes 200 g", "AH Braadworst"]],
    ]],
  ]],
  ["Vis", [
    ["Vis", [
      ["Zalm", ["AH Zalmfilet", "AH Gerookte zalm 100 g"]],
      ["Witvis", ["AH Kabeljauwfilet", "AH Pangasiusfilet", "AH Garnalen 200 g", "AH Tonijn blik"]],
    ]],
  ]],
  ["Vegetarisch, vegan en plantaardig", [
    ["Vleesvervangers", [
      ["Burgers, gehakt", ["AH Vegaburger", "AH Vegetarisch gehakt", "AH Kipstukjes vegetarisch"]],
      ["Tofu, tempeh", ["AH Tofu naturel", "AH Tempeh", "AH Falafel"]],
    ]],
  ]],
  ["Kaas, vleeswaren", [
    ["Kaas", [
      ["Jong, belegen", ["AH Jonge kaas plakken", "AH Jong belegen kaas", "AH Belegen kaas stuk"], "w"],
      ["Oud, smeerkaas", ["AH Oude kaas", "AH Brie", "AH Smeerkaas naturel 150 g"]],
    ]],
    ["Vleeswaren", [
      ["Beleg", ["AH Achterham 100 g", "AH Rookvlees 80 g", "AH Kipfilet beleg 100 g"]],
    ]],
  ]],
  ["Zuivel, eieren", [
    ["Melk", [
      ["Halfvolle melk", ["AH Halfvolle melk 1 l", "AH Halfvolle melk 2 l"]],
      ["Volle en plantaardige melk", ["AH Volle melk 1 l", "AH Havermelk 1 l", "AH Sojamelk 1 l"]],
    ]],
    ["Yoghurt, kwark", [
      ["Yoghurt", ["AH Griekse yoghurt 500 g", "AH Magere kwark 500 g", "AH Yoghurt naturel 1 l", "AH Skyr 450 g"]],
    ]],
    ["Eieren, boter", [
      ["Eieren", ["AH Scharreleieren 10 stuks", "AH Vrije uitloop eieren 6 stuks"]],
      ["Boter", ["AH Roomboter 250 g", "AH Margarine 250 g"]],
    ]],
  ]],
  ["Brood, gebak", [
    ["Brood", [
      ["Volkoren, wit", ["AH Volkoren brood", "AH Witbrood heel", "AH Waldkorn brood", "AH Bruin brood"]],
      ["Broodjes", ["AH Pistolets 6 stuks", "AH Croissants 4 stuks"]],
    ]],
    ["Gebak", [["Koek, gebak", ["AH Appelflap", "AH Roomboter koeken"]]]],
  ]],
  ["Ontbijtgranen, beleg, koek", [
    ["Ontbijt", [
      ["Cruesli, muesli", ["AH Havermout 500 g", "AH Cruesli noten 375 g", "AH Cornflakes 500 g"]],
      ["Beleg", ["AH Pindakaas 350 g", "AH Hagelslag melk 400 g", "AH Jam aardbei 450 g"]],
    ]],
    ["Koek", [["Biscuit", ["AH Biscuits", "AH Stroopwafels 10 stuks", "AH Speculaas"]]]],
  ]],
  ["Chips, noten, snoep", [
    ["Chips en noten", [
      ["Chips", ["Lays chips naturel 225 g", "Lays paprika 225 g", "AH Tortilla chips 200 g", "Doritos nacho 185 g"]],
      ["Noten", ["AH Borrelnoten 250 g", "AH Cashewnoten 200 g"]],
    ]],
    ["Snoep", [["Chocolade", ["AH Chocolade melk 200 g", "Tony's Chocolonely melk", "AH Drop zoet 300 g"]]]],
  ]],
  ["Frisdrank, sappen, water", [
    ["Frisdrank", [
      ["Cola", ["Coca-Cola fles 1,5 l", "Coca-Cola Zero fles 1,5 l", "AH Cola 1,5 l", "Fanta sinas fles 1,5 l"], "d"],
      ["Sap en water", ["AH Sinaasappelsap 1 l", "Spa Reine fles 1,5 l", "AH Appelsap 1 l"], "d"],
    ]],
  ]],
  ["Koffie, thee", [
    ["Koffie", [
      ["Bonen en pads", ["Douwe Egberts koffiebonen 500 g", "Senseo pads 36 stuks", "AH Gemalen koffie 250 g"]],
      ["Thee", ["AH Groene thee 20 zakjes", "Pickwick Earl Grey 20 zakjes", "Lipton thee 20 zakjes"]],
    ]],
  ]],
  ["Bier, wijn, aperitieven", [
    ["Bier", [["Pils", ["Heineken pilsener krat", "Grolsch blik 4 stuks", "Hertog Jan 6 flesjes"], "d"]]],
    ["Wijn", [["Rode en witte wijn", ["AH Merlot 0,75 l", "AH Chardonnay 0,75 l", "AH Prosecco 0,75 l"]]]],
  ]],
  ["Pasta, rijst, wereldkeuken", [
    ["Pasta, rijst", [
      ["Pasta", ["AH Penne 500 g", "AH Spaghetti 500 g", "AH Fusilli 500 g", "AH Lasagnebladen 250 g"]],
      ["Rijst", ["AH Basmatirijst 1 kg", "AH Zilvervliesrijst 1 kg"]],
    ]],
    ["Wereldkeuken", [["Aziatisch", ["AH Noodles 250 g", "AH Kokosmelk 400 ml", "AH Currypasta"]]]],
  ]],
  ["Soepen, sauzen, kruiden, olie", [
    ["Soep en saus", [
      ["Soep", ["AH Tomatensoep 570 ml", "AH Erwtensoep blik", "AH Groentesoep 570 ml"]],
      ["Saus", ["AH Pastasaus tomaat 400 g", "Heinz ketchup 500 ml", "AH Mayonaise 450 ml"]],
    ]],
    ["Olie, kruiden", [["Basis", ["AH Olijfolie 500 ml", "AH Peper en zout", "AH Bouillonblokjes"]]]],
  ]],
  ["Diepvries", [
    ["Diepvries", [
      ["Pizza, snacks", ["AH Pizza margherita", "AH Frites 1 kg", "AH Kipnuggets 400 g"]],
      ["Groente, ijs", ["AH Roerbakgroente 600 g", "AH Spinazie 450 g", "AH Vanille ijs 1 l", "AH Ijsjes 6 stuks"]],
    ]],
  ]],
  ["Drogisterij", [
    ["Verzorging", [
      ["Douche en tanden", ["AH Douchegel 250 ml", "Sensodyne tandpasta", "AH Shampoo 300 ml", "AH Handzeep 300 ml"]],
      ["Papier", ["AH Toiletpapier 16 rollen", "AH Keukenpapier 4 rollen"]],
    ]],
  ]],
  ["Huishouden, dieren", [
    ["Schoonmaken", [
      ["Wassen", ["AH Wasmiddel 1,5 l", "AH Vaatwastabletten 40 stuks", "AH Afwasmiddel 500 ml"]],
      ["Schoonmaak", ["AH Allesreiniger 1 l", "AH Vuilniszakken 30 stuks", "AH Sponzen 6 stuks"]],
    ]],
    ["Dieren", [["Kat en hond", ["Whiskas kattenvoer 12 zakjes", "Pedigree hondenbrokken 3 kg"]]]],
  ]],
];

// ---- seeded randomness ----

/** A small seeded PRNG. :return: a function giving floats in [0, 1). */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export type Rng = () => number;
export const int = (rng: Rng, min: number, max: number) => min + Math.floor(rng() * (max - min + 1));
export const pick = <T>(rng: Rng, items: T[]): T => items[Math.floor(rng() * items.length)];

export function shuffle<T>(rng: Rng, items: T[]): T[] {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

export function uuid(rng: Rng): string {
  const hex = (n: number) => Array.from({ length: n }, () => int(rng, 0, 15).toString(16)).join("");
  return `${hex(8)}-${hex(4)}-4${hex(3)}-${(8 + int(rng, 0, 3)).toString(16)}${hex(3)}-${hex(12)}`;
}

// ---- dates ----

export const utcDay = (day: string) => {
  const [y, m, d] = day.split("-").map(Number);
  return Date.UTC(y, m - 1, d);
};
const dayString = (ms: number) => new Date(ms).toISOString().slice(0, 10);
export const addDays = (day: string, n: number) => dayString(utcDay(day) + n * 86_400_000);
/** Days from one day to a later one. */
export const daysBetween = (from: string, to: string) => (utcDay(to) - utcDay(from)) / 86_400_000;
/** 0 = Monday. */
export const weekday = (day: string) => (new Date(utcDay(day)).getUTCDay() + 6) % 7;

function startDay(today: string): string {
  const [y, m, d] = today.split("-").map(Number);
  const first = new Date(Date.UTC(y, m - 1 - MONTHS_BACK, d));
  return addDays(dayString(first.getTime()), -weekday(dayString(first.getTime())));
}

/** An Amsterdam day and time as a UTC timestamp. */
export function toUtcIso(day: string, hour: number, minute: number): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(+new TZDate(y, m - 1, d, hour, minute, TIME_ZONE)).toISOString().replace(".000Z", "Z");
}

// ---- catalog ----

interface Priced extends Product {
  hq_id: number;
  price: number;
  weighed: boolean;
  deposit: number;
  leaf: number;
}

interface Built {
  taxonomy: MockTaxonomyNode[];
  products: Priced[];
  kaasNode: number;
  snackNodes: number[];
}

function buildCatalog(rng: Rng): Built {
  const taxonomy: MockTaxonomyNode[] = [];
  const products: Priced[] = [];
  let nodeId = 100;
  let n = 0;
  let kaasNode = 0;
  const snackNodes: number[] = [];
  for (const [topName, subs] of CATALOG) {
    const top = { id: nodeId++, name: topName, parent_id: null };
    taxonomy.push(top);
    for (const [subName, leaves] of subs) {
      const sub = { id: nodeId++, name: subName, parent_id: top.id };
      taxonomy.push(sub);
      if (subName === "Kaas") kaasNode = sub.id;
      for (const [leafName, titles, flags = ""] of leaves) {
        const leaf = { id: nodeId++, name: leafName, parent_id: sub.id };
        taxonomy.push(leaf);
        if (leafName === "Chips" || leafName === "Chocolade") snackNodes.push(leaf.id);
        const path = [top, sub, leaf].map(({ id, name }) => ({ id, name }));
        for (const title of titles) {
          n++;
          const weighed = flags.includes("w");
          const size = title.match(/(\d+(?:,\d+)?\s?(?:kg|g|l|ml|stuks|rollen|zakjes|flesjes))$/i);
          products.push({
            webshop_id: 100000 + n,
            hq_id: 500000 + n,
            title,
            brand: title.split(" ")[0],
            sales_unit_size: size ? size[1] : null,
            image_url: null,
            category_path: path,
            category_estimated: false,
            estimated_from: null,
            price: weighed ? int(rng, 600, 2400) : int(rng, 59, 699),
            weighed,
            deposit: flags.includes("d") ? 25 : 0,
            leaf: leaf.id,
          });
        }
      }
    }
  }
  return { taxonomy, products, kaasNode, snackNodes };
}

// ---- dataset ----

/**
 * Generate a deterministic spending history for two users.
 *
 * Covers about 15 months before `today`, with a planted Kaas spike in the
 * month of `today`. The same `seed` and `today` always give the same data.
 *
 * :param seed: seeds the random generator.
 * :param today: the Amsterdam day the history ends on (`YYYY-MM-DD`).
 * :return: a complete database, logged in as the first user.
 */
export function generateDataset(seed: number, today: string = DEFAULT_TODAY): MockDb {
  const rng = mulberry32(seed);
  const catalog = buildCatalog(rng);
  const { products } = catalog;
  const popular = products.map((_, i) => i);

  const priceJumpProduct = products[3];
  const jumpDay = addDays(today, -50);
  const stoppedProduct = products[9];
  const stopDay = addDays(today, -70);
  const newRegularProduct = products[products.length - 12];
  const newRegularFrom = addDays(today, -56);
  const kaasProducts = products.filter((p) => p.category_path[1].id === catalog.kaasNode);

  const priceOn = (p: Priced, day: string) => (p === priceJumpProduct && day >= jumpDay ? Math.round(p.price * 1.25) : p.price);

  const receipts: Receipt[] = [];
  const lines: Line[] = [];
  let lineId = 1;

  function makeLine(receiptId: number, userId: string, at: string, day: string, p: Priced | null, extra: number): Line {
    const base = {
      id: lineId++,
      receipt_id: receiptId,
      user_id: userId,
      purchased_at: at,
      group: { key: "unknown", kind: "unknown" as const, name: "", color: null, rest: false },
      drill_path: [],
      category_estimated: false,
      excluded: false,
    };
    if (!p) {
      const [hq, name] = pick(rng, UNKNOWN_ITEMS);
      const amount = int(rng, 99, 999);
      return {
        ...base, hq_id: hq, webshop_id: null, name, title: null, image_url: null, quantity: 1,
        weight_amount: null, weight_unit: null,
        ...priced({ quantity: 1, weight_amount: null, weight_unit: null, unit_price_cents: null, amount_cents: amount, sales_unit_size: null }),
        discount_share_cents: 0, net_cents: amount, deposit_cents: 0, discount_flag: null, category_path: [],
      };
    }
    const price = priceOn(p, day);
    const weight = p.weighed ? Math.round((extra > 0 ? 1 + rng() * 0.5 : 0.2 + rng() * 1.3) * 1000) / 1000 : null;
    const quantity = p.weighed ? 1 : extra > 0 ? extra : rng() < 0.15 ? int(rng, 2, 3) : 1;
    const amount = weight !== null ? Math.round(price * weight) : price * quantity;
    let flag: "B" | "BB" | null = null;
    let discount = 0;
    const roll = rng();
    if (roll < 0.14) {
      flag = "B";
      discount = -Math.max(1, Math.round(amount * (0.1 + rng() * 0.2)));
    } else if (roll < 0.2 && quantity >= 2) {
      flag = "BB";
      discount = -Math.round(price / 2) * Math.floor(quantity / 2);
    }
    return {
      ...base,
      hq_id: p.hq_id,
      webshop_id: p.webshop_id,
      name: p.title.toUpperCase().slice(0, 24),
      title: p.title,
      image_url: null,
      quantity,
      weight_amount: weight,
      weight_unit: weight !== null ? "KG" : null,
      ...priced({
        quantity,
        weight_amount: weight,
        weight_unit: weight !== null ? "KG" : null,
        // AH sends a price only for weighed lines and lines of more than one item.
        unit_price_cents: weight !== null || quantity > 1 ? price : null,
        amount_cents: amount,
        sales_unit_size: p.sales_unit_size,
      }),
      discount_share_cents: discount,
      net_cents: amount + discount,
      deposit_cents: p.deposit * quantity,
      discount_flag: flag,
      category_path: p.category_path,
    };
  }

  const monthPrefix = today.slice(0, 7);
  let weekStart = startDay(today);
  while (weekStart <= today) {
    const count = int(rng, 2, 4);
    const days = shuffle(rng, [0, 1, 2, 3, 4, 5, 6]).slice(0, count).sort();
    for (const offset of days) {
      const day = addDays(weekStart, offset);
      if (day > today) continue;
      const userId = rng() < 0.6 ? USER_A : USER_B;
      const at = toUtcIso(day, int(rng, 8, 20), int(rng, 0, 59));
      const receiptId = receipts.length + 1;
      const chosen = new Set<number>();
      const size = int(rng, 8, 40);
      while (chosen.size < size) {
        const p = products[popular[Math.floor(rng() ** 2 * popular.length)]];
        if (p === stoppedProduct && day >= stopDay) continue;
        if (p === newRegularProduct && day < newRegularFrom) continue;
        chosen.add(p.webshop_id);
      }
      if (day >= newRegularFrom && rng() < 0.6) chosen.add(newRegularProduct.webshop_id);
      const receiptLines: Line[] = [...chosen].map((id) =>
        makeLine(receiptId, userId, at, day, products.find((p) => p.webshop_id === id)!, 0),
      );
      if (rng() < 0.12) receiptLines.push(makeLine(receiptId, userId, at, day, null, 0));
      if (day.startsWith(monthPrefix)) {
        for (let i = 0; i < 2; i++) receiptLines.push(makeLine(receiptId, userId, at, day, pick(rng, kaasProducts), 3));
      }
      lines.push(...receiptLines);
      const discount = receiptLines.reduce((s, l) => s + l.discount_share_cents, 0);
      receipts.push({
        id: receiptId,
        user_id: userId,
        purchased_at: at,
        store: pick(rng, STORES),
        total_cents: receiptLines.reduce((s, l) => s + l.net_cents + l.deposit_cents, 0),
        discount_total_cents: discount,
        stamps_cents: 0,
        line_count: receiptLines.length,
        excluded: false,
        tags: [],
      });
    }
    weekStart = addDays(weekStart, 7);
  }

  const users: MockUser[] = [
    { id: USER_A, email: "anna@example.com", display_name: "Anna" },
    { id: USER_B, email: "ben@example.com", display_name: "Ben" },
  ];
  const groups: StoredGroup[] = [
    { id: uuid(rng), name: "Kaas", color: "#d97706", taxonomy_ids: [catalog.kaasNode], user_id: USER_A },
    { id: uuid(rng), name: "Snacks", color: "#2563eb", taxonomy_ids: catalog.snackNodes, user_id: USER_A },
  ];
  const now = `${today}T12:00:00Z`;
  const households: Household[] = [
    {
      id: uuid(rng),
      name: "Thuis",
      members: [
        { user_id: USER_A, display_name: "Anna", role: "owner", joined_at: "2025-09-01T10:00:00Z" },
        { user_id: USER_B, display_name: "Ben", role: "member", joined_at: "2025-09-02T10:00:00Z" },
      ],
    },
  ];
  const ahAccounts: Record<string, AhAccount> = {
    [USER_A]: {
      status: "ok", platform: "ios", last_sync_at: now, last_sync_error: null, last_sync_warning: null,
      sync: { state: "idle", done: 0, total: null }, login_urls: LOGIN_URLS,
    },
    [USER_B]: {
      status: "not_linked", platform: null, last_sync_at: null, last_sync_error: null, last_sync_warning: null,
      sync: { state: "idle", done: 0, total: null }, login_urls: LOGIN_URLS,
    },
  };

  const db: MockDb = {
    now,
    viewer: USER_A,
    users,
    taxonomy: catalog.taxonomy,
    products: products.map(({ price: _p, weighed: _w, deposit: _d, leaf: _l, ...p }) => p),
    receipts,
    lines,
    groups,
    overrides: [],
    ahAccounts,
    households,
    invites: [],
    anomalies: [],
    budgets: {},
    inflation: null,
    depositReturns: [],
    depositTrackedSince: null,
  };
  db.anomalies = buildAnomalies(db, groups[0], {
    today,
    price: priceJumpProduct,
    stopped: stoppedProduct,
    stopDay,
    regular: newRegularProduct,
    substitute: { from: products[10], to: products[11] },
  });
  return db;
}

interface Planted {
  today: string;
  price: Priced;
  stopped: Priced;
  stopDay: string;
  regular: Priced;
  substitute: { from: Priced; to: Priced };
}

/** The middle value of a non-empty list. */
export function median(xs: number[]): number {
  const sorted = [...xs].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * A fixed list with one finding of each kind, based on what was planted.
 *
 * The month's spend and the Kaas spike come from the data; the switch is a made-up pair of
 * products.
 */
function buildAnomalies(db: MockDb, kaas: StoredGroup, p: Planted): Finding[] {
  const month = p.today.slice(0, 7);
  const kaasLines = db.lines.filter((l) => l.category_path[1]?.id === kaas.taxonomy_ids[0]);
  const group = resolveLine(db, USER_A, kaasLines[0]).group;
  const current = kaasLines.filter((l) => l.purchased_at.startsWith(month)).reduce((s, l) => s + l.net_cents, 0);
  const earlier = kaasLines.filter((l) => !l.purchased_at.startsWith(month)).reduce((s, l) => s + l.net_cents, 0);
  const usual = Math.round(earlier / MONTHS_BACK);

  const monthTotals = new Map<string, number>();
  for (const r of db.receipts) {
    const key = r.purchased_at.slice(0, 7);
    monthTotals.set(key, (monthTotals.get(key) ?? 0) + r.total_cents);
  }
  const total = monthTotals.get(month) ?? 0;
  const usualTotal = Math.round(median([...monthTotals].filter(([key]) => key !== month).map(([, cents]) => cents)));

  const unit = (x: Priced) => (x.weighed ? "kg" : "item") as "kg" | "item";
  const lastBought = addDays(p.stopDay, -1);
  return [
    {
      kind: "spend_up",
      total_cents: total,
      usual_cents: usualTotal,
      drivers: [{ group, extra_cents: current - usual }],
      last_year_cents: null,
    },
    { kind: "category_spike", group, current_cents: current, usual_cents: usual, top_product: null },
    {
      kind: "price_rise",
      webshop_id: p.price.webshop_id,
      title: p.price.title,
      unit: unit(p.price),
      before_cents: p.price.price,
      now_cents: Math.round(p.price.price * 1.25),
      months_high: 12,
      yearly_extra_cents: Math.round(p.price.price * 0.25) * 40,
      before_size: null,
      now_size: null,
      now_pack_cents: null,
    },
    {
      kind: "switched",
      from_webshop_id: p.substitute.from.webshop_id,
      from_title: p.substitute.from.title,
      to_webshop_id: p.substitute.to.webshop_id,
      to_title: p.substitute.to.title,
      unit: "item",
      from_cents: p.substitute.from.price,
      to_cents: p.substitute.to.price,
      monthly_change_cents: (p.substitute.to.price - p.substitute.from.price) * 4,
    },
    { kind: "staple_lapsed", webshop_id: p.stopped.webshop_id, title: p.stopped.title, usual_days: 7, last_bought: lastBought },
    { kind: "new_regular", webshop_id: p.regular.webshop_id, title: p.regular.title, times: 6, weeks_window: 8, spent_cents: p.regular.price * 6 },
  ];
}
