import type { MockAppSettings } from "./appSettings";
import type {
  CatalogueRow,
  HiddenSuggestion,
  CatalogueStatus,
  LoginMethod,
  NotificationSettings,
  NotificationTarget,
  AhAccount,
  BudgetsUpdate,
  CategorySuggestion,
  DiscountKind,
  Finding,
  Group,
  Habits,
  Household,
  Inflation,
  Line,
  Override,
  OverviewLayout,
  Product,
  ProductDetail,
  Receipt,
  StapleOffer,
  StoreInfo,
  UnparsedItem,
  UnreconciledReceipt,
} from "../api/types";

export interface MockUser {
  id: string;
  email: string | null;
  display_name: string;
}

/** A flat AH category node; the parent chain gives its path. */
export interface MockTaxonomyNode {
  id: number;
  name: string;
  parent_id: number | null;
}

/** A group with the user that owns it. Groups are per user. */
export interface StoredGroup extends Group {
  user_id: string;
}

/** An override with the user that owns it. Overrides are per user. */
export interface StoredOverride extends Override {
  user_id: string;
}

export interface StoredInvite {
  token: string;
  household_id: string;
  /** The user who made the link. */
  created_by: string;
  expires_at: string;
  used: boolean;
}

/**
 * All state of the in-memory API.
 *
 * The `group` and `drill_path` of stored lines are not used. They are
 * recomputed for the viewer on every read.
 */
export interface MockDb {
  /** The fixed "now" of the mock, as an ISO timestamp. */
  now: string;
  /** The logged-in user, or null for an unauthenticated session. */
  viewer: string | null;
  users: MockUser[];
  taxonomy: MockTaxonomyNode[];
  products: Product[];
  receipts: Receipt[];
  lines: Line[];
  groups: StoredGroup[];
  overrides: StoredOverride[];
  ahAccounts: Record<string, AhAccount>;
  households: Household[];
  invites: StoredInvite[];
  anomalies: Finding[];
  // ---- budgets, personal inflation and deposits ----
  /** Budgets per owner: "me:<user id>" for a personal budget, or "household:<id>". */
  budgets: Record<string, BudgetsUpdate>;
  /** The answer of GET /api/inflation for every scope and period. */
  inflation: Inflation | null;
  /** Deposit vouchers handed in at the till (EMBALLAGE payments). */
  depositReturns: { user_id: string; at: string; cents: number }[];
  /** The first day returns are known, or null when no receipt lists payments. */
  depositTrackedSince: string | null;
  /** The answer of GET /api/habits for every scope, with the window set from the day asked; DEFAULT_HABITS when missing. */
  habits?: Habits;
  // ---- the user's own overview ----
  /** Each user's saved overview layout, by user id; a missing user saved none. */
  overviewLayouts?: Record<string, OverviewLayout>;
  // ---- product facts and category suggestions ----
  /** What the product page shows besides purchases, by webshop id; missing means none. */
  productExtras?: Record<number, Pick<ProductDetail, "facts" | "today" | "personal_offer">>;
  /** Suggested categories of receipt products AH cannot resolve. */
  suggestions?: CategorySuggestion[];
  // ---- accounts, notifications and the catalogue ----
  /** Login methods, accounts and links; built from `users` on first use when missing. */
  accounts?: MockAccounts;
  /** The settings an admin saves, and the ones the server environment sets; none of either when missing. */
  appSettings?: MockAppSettings;
  /** The answer of GET /api/catalogue; a filled catalogue when missing. */
  catalogue?: CatalogueStatus;
  /** AH's range as GET /api/catalogue/products lists it, in addition to the products on receipts. */
  catalogueProducts?: (CatalogueRow & { taxonomy_id: number | null })[];
  /** The alternative suggestions users hid, with the titles shown when they hid them. */
  hiddenAlternatives?: (HiddenSuggestion & { user_id: string })[];
  // ---- my store ----
  /** False when the instance has "my store" switched off; on when missing. */
  storesAvailable?: boolean;
  /** The stores AH's store search knows; DEFAULT_STORES when missing. */
  stores?: StoreInfo[];
  /** The store each user chose, by user id. */
  myStores?: Record<string, number>;
  /** Whether a store carries a product, by store id and webshop id; made up from the ids when missing. */
  assortment?: Record<number, Record<number, boolean>>;
  // ---- bonus savings and offers on staples ----
  /** Discounts not on a flagged line, such as Premium or Mijn AH Miles; amount_cents is negative. */
  extraDiscounts?: { user_id: string; at: string; kind: DiscountKind; amount_cents: number }[];
  /** The current offers, by webshop id; DEFAULT_OFFERS when missing. */
  offers?: Record<number, MockOffer>;
  // ---- data quality ----
  /** Receipts and products a sync could not read, with the user whose sync stored them. */
  unparsed?: (UnparsedItem & { user_id: string })[];
  /** Receipts whose lines do not add up to the total, with their owner. */
  unreconciled?: (UnreconciledReceipt & { user_id: string })[];
}

/** An offer the mock shows on a regular product. */
export type MockOffer = Pick<StapleOffer, "kind" | "label" | "offer_title" | "mechanism" | "share" | "now_cents">;

/** How a user logs in, and what an admin sees about them. */
export interface MockAccount {
  username: string | null;
  /** The plain password; null for an account without one. */
  password: string | null;
  oidc: boolean;
  /** Whether the OIDC provider verified the email; verified when left out. */
  email_verified?: boolean;
  is_admin: boolean;
  disabled: boolean;
  created_at: string;
  last_login_at: string | null;
  last_job: { state: "queued" | "running" | "done" | "failed"; error: string | null; at: string } | null;
}

/** A stored notification target; the URL never leaves the mock. */
export interface MockTarget extends NotificationTarget {
  url: string;
  /** GET requests still answered with the test pending. */
  pendingPolls: number;
}

export interface MockAccounts {
  methods: LoginMethod[];
  registrationOpen: boolean;
  setupToken: string;
  byUser: Record<string, MockAccount>;
  tokens: { token: string; kind: "invite" | "reset"; user_id: string | null; expires_at: string; used: boolean }[];
  /** Failed logins in a row; the mock locks logins after a few. */
  failures: number;
  notificationsEnabled: boolean;
  maxTargets: number;
  notifications: Record<string, { targets: MockTarget[]; settings: NotificationSettings }>;
}

/** The ids of the receipts their owners excluded from statistics. */
function excludedIds(db: MockDb): Set<number> {
  return new Set(db.receipts.filter((r) => r.excluded).map((r) => r.id));
}

/**
 * The receipts the statistics count, as the backend's loaders give them.
 *
 * :return: the receipts that are not excluded.
 */
export function countedReceipts(db: MockDb): Receipt[] {
  return db.receipts.filter((r) => !r.excluded);
}

/**
 * The lines the statistics count: those of receipts that are not excluded.
 *
 * :return: the lines.
 */
export function countedLines(db: MockDb): Line[] {
  const excluded = excludedIds(db);
  return excluded.size === 0 ? db.lines : db.lines.filter((l) => !excluded.has(l.receipt_id));
}

/**
 * Copy a dataset so handler mutations never leak back into the source.
 *
 * :return: a deep copy of `source`.
 */
export function makeDb(source: MockDb): MockDb {
  return structuredClone(source);
}
