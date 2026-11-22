export type Cents = number;

export interface Me {
  id: string;            // uuid
  email: string | null;
  display_name: string;
  username: string | null;
  is_admin: boolean;
  has_password: boolean;   // a local account, whose password can be changed
  has_oidc: boolean;
  households: { id: string; name: string; role: "owner" | "member" }[];
}

export interface CategoryNode { id: number; name: string }

export interface LineGroup {
  key: string;           // "group:<uuid>" | "ah:<taxonomy_id>" | "unknown"
  kind: "group" | "ah" | "unknown";
  name: string;          // group name or AH top-level category name; "" for unknown
  color: string | null;  // group color (hex) for kind "group", else null
  rest: boolean;         // kind "ah" only: true when part of this AH category has moved into own groups
}

/** Prices of what a receipt line bought, derived by the backend from the line and the product's size. */
export interface Priced {
  unit_price_cents: Cents | null;  // AH's price as sent: per item when quantity > 1, per kg for weighed lines, else null
  amount_cents: Cents;             // before bonus
  sales_unit_size: string | null;  // the product's size when the line was bought, e.g. "500 g", "los per 500 g"
  shelf_price_cents: Cents | null; // regular price before bonus: per kg for weighed lines, else per item
  price_per_size_cents: Cents | null; // shelf price for one sales_unit_size: per item, or per "los per 500 g" for a weighed line
  price_per_unit_cents: Cents | null; // shelf price per kg or litre, when the weight or volume is known
  price_unit: "kg" | "l" | null;   // unit of price_per_unit_cents
}

export interface Line extends Priced {
  id: number;
  receipt_id: number;
  user_id: string;                 // the member who bought it
  purchased_at: string;            // receipt time
  hq_id: number;
  webshop_id: number | null;       // null when unresolved
  name: string;                    // receipt text, e.g. "AH MELK"
  title: string | null;            // product title, null when unresolved
  image_url: string | null;
  quantity: number;                // float
  weight_amount: number | null;
  weight_unit: string | null;      // "KG"
  discount_share_cents: Cents;     // <= 0
  net_cents: Cents;                // amount_cents + discount_share_cents
  deposit_cents: Cents;            // statiegeld, 0 when none
  discount_flag: "B" | "BB" | null;
  category_path: CategoryNode[];   // AH taxonomy, top-level first; [] when unresolved
  group: LineGroup;
  drill_path: CategoryNode[];      // levels shown below the top level when drilling in
  category_estimated: boolean;     // category_path is estimated from a similar product and not fixed by the viewer
  excluded: boolean;               // the receipt's owner excluded it from statistics; only receipt pages and exports load such lines
}

export interface Receipt {
  id: number;
  user_id: string;
  purchased_at: string;
  store: string | null;            // e.g. "AH Centrum, Amsterdam"
  total_cents: Cents;
  discount_total_cents: Cents;     // <= 0
  stamps_cents: Cents;             // savings stamps (koopzegels) bought on this receipt, >= 0
  line_count: number;
  excluded: boolean;               // the owner left it out of the statistics
  tags: string[];                  // the owner's tags, A to Z
}

/** A receipt's tags and whether it is excluded, as PATCH /api/receipts/{id} returns them. */
export interface ReceiptMarks { excluded: boolean; tags: string[] }

/** A tag and how many receipts in the scope have it. */
export interface TagCount { tag: string; receipts: number }

export interface ReceiptDetail extends Receipt {
  lines: Line[];
  discounts: { type: string; name: string; amount_cents: Cents }[];
}

export interface Purchase extends Priced { // one purchase of a product
  receipt_id: number;
  user_id: string;
  purchased_at: string;
  quantity: number;
  weight_amount: number | null;
  weight_unit: string | null;
  net_cents: Cents;
  bonus: boolean;                    // discount_flag != null; a receipt-wide discount share alone is no bonus
  excluded: boolean;                 // the receipt is excluded from statistics; the product page still lists it
}

export interface Product {
  webshop_id: number;
  hq_id: number | null;            // null for a product no receipt line points at
  title: string;
  brand: string | null;
  sales_unit_size: string | null;  // the current size
  image_url: string | null;
  category_path: CategoryNode[];
  category_estimated: boolean;     // category_path is estimated from a similar product
  estimated_from: string | null;   // the title of that product, when estimated
}

export interface Group { id: string; name: string; color: string; taxonomy_ids: number[] }

export interface TaxonomyNode { id: number; name: string; parent_id: number | null; group_id: string | null }

export interface Override { hq_id: number; group_id: string | null; taxonomy_id: number | null }

/** The phone type an AH account is linked as. */
export type Platform = "ios" | "android";

export interface AhAccount {
  status: "not_linked" | "ok" | "needs_relink";
  platform: Platform | null;       // the phone type the account is linked as; null when not linked
  last_sync_at: string | null;
  last_sync_error: string | null;
  last_sync_warning: string | null;  // optional AH fields missing; a notice, not an error
  sync: { state: "idle" | "queued" | "running"; done: number; total: number | null };
  login_urls: Record<Platform, string>;  // the AH browser login URL per phone type
}

export interface Household {
  id: string;
  name: string;
  members: { user_id: string; display_name: string; role: "owner" | "member"; joined_at: string }[];
}

export interface Invite { url: string; expires_at: string }

/** What an invite link joins, before it is used. */
export interface InvitePreview { household_name: string; inviter_name: string }

export type PriceBasis = "item" | "kg" | "l";

export type Finding =
  // The period's total against the median of earlier periods. drivers is empty when the extra is spread out;
  // last_year_cents is the same month last year, set only when the total is about the same.
  | { kind: "spend_up"; total_cents: Cents; usual_cents: Cents; drivers: { group: LineGroup; extra_cents: Cents }[]; last_year_cents: Cents | null }
  // tag is a tag of the receipt behind most of the extra, if it has one.
  | { kind: "category_spike"; group: LineGroup; current_cents: Cents; usual_cents: Cents; top_product: { webshop_id: number; title: string; cents: Cents } | null; tag?: string | null }
  // Shelf prices per unit; the sizes are set only when the pack changed, now_pack_cents is then the price of one pack.
  | { kind: "price_rise"; webshop_id: number; title: string; unit: PriceBasis; before_cents: Cents; now_cents: Cents; months_high: number; yearly_extra_cents: Cents; before_size: string | null; now_size: string | null; now_pack_cents: Cents | null }
  // Shelf prices per unit; monthly_change_cents is negative when the new product is cheaper.
  | { kind: "switched"; from_webshop_id: number; from_title: string; to_webshop_id: number; to_title: string; unit: PriceBasis; from_cents: Cents; to_cents: Cents; monthly_change_cents: Cents }
  | { kind: "staple_lapsed"; webshop_id: number; title: string; usual_days: number; last_bought: string } // last_bought: YYYY-MM-DD
  | { kind: "new_regular"; webshop_id: number; title: string; times: number; weeks_window: number; spent_cents: Cents };

export interface Summary { first_purchase_at: string | null; receipt_count: number }

/**
 * A product with its purchases. facts, today and personal_offer are null when AH's stored data has none;
 * store is null when the viewer chose no store or it is not known whether their store carries the product.
 */
export interface ProductDetail {
  product: Product;
  purchases: Purchase[];
  facts: ProductFacts | null;
  today: TodayPrice | null;
  personal_offer: PersonalOffer | null;
  store?: StoreStatus | null;
}

/** An AH store and its address, as AH lists it. */
export interface StoreInfo {
  id: number;
  name: string | null;
  street: string | null;
  house_number: string | null;
  house_number_extra: string | null;
  postal_code: string | null;
  city: string | null;
}

/** Whether the viewer's store carries a product, and when AH said so. */
export interface StoreStatus { in_store: boolean; checked_at: string; store: StoreInfo }

/** The store the user chose; available is false when the instance has "my store" switched off. */
export interface MyStore { available: boolean; store: StoreInfo | null }

/** One row of the product list. webshop_id is null for receipt lines whose product is not known; hq_id then names them. */
export interface ProductRow {
  webshop_id: number | null;
  hq_id: number | null;
  title: string | null;            // null when webshop_id is null
  name: string;                    // the newest receipt text
  brand: string | null;
  sales_unit_size: string | null;  // the current size
  image_url: string | null;
  spent_cents: Cents;              // net, in the filtered days, on receipts that count in the statistics
  times_bought: number;            // receipts that count it is on, in the filtered days
  excluded_times: number;          // receipts excluded from statistics it is on, in the filtered days; not in the two above
  last_bought_at: string;          // in the filtered days
  shelf_price_cents: Cents | null; // regular price at the newest purchase (any day): per kg when weighed, else per item
  weighed: boolean;
  category_estimated: boolean;     // counts with an estimated category the viewer has not fixed
}

export interface ProductList { items: ProductRow[]; total: number }

export type ProductSort = "spent" | "times" | "last" | "name";

/** A product of AH's range; times_bought is 0 when the scope never bought it. */
export interface CatalogueRow {
  webshop_id: number;
  title: string;
  brand: string | null;
  sales_unit_size: string | null;
  image_url: string | null;
  shelf_cents: Cents | null;
  unit_price_cents: Cents | null;
  unit_price_unit: "kg" | "l" | null;
  times_bought: number;
}

export interface CatalogueList { items: CatalogueRow[]; total: number }

export type CatalogueSort = "name" | "price";

/** Filters of GET /api/catalogue/products. */
export interface CatalogueQuery {
  q?: string;
  taxonomy_id?: number;
  sort?: CatalogueSort;
  limit?: number;
  offset?: number;
  /** "true" lists only products the viewer's store carries. */
  in_store?: "true";
}

/** Filters of GET /api/products; group is a category list key such as "group:<uuid>", "ah:<id>" or "unknown". */
export interface ProductQuery {
  q?: string;
  taxonomy_id?: number;
  group?: string;
  from?: string;
  to?: string;
  sort?: ProductSort;
  limit?: number;
  offset?: number;
  /** "true" lists only products the viewer's store carries. */
  in_store?: "true";
}

export type ReceiptSort = "date" | "total" | "items" | "store";

/** Filters of GET /api/receipts besides scope and days. Totals are in cents. */
export interface ReceiptQuery {
  sort?: ReceiptSort;
  order?: "asc" | "desc";
  min_total?: Cents;
  max_total?: Cents;
  min_items?: number;
  max_items?: number;
  store?: string[];
  tag?: string[];                  // receipts with any of these tags
  excluded?: "include" | "only";   // also, or only, the receipts excluded from statistics; none when unset
}

export type Period = "week" | "month" | "year";

export type Role = "owner" | "member";

// ---- budgets, personal inflation, deposits and the year review ----

/** A scope's monthly budgets. A category key is "ah:<top-level taxonomy id>" or "group:<uuid>" (personal budgets only). */
export interface Budgets {
  can_edit: boolean;               // always for "me"; only household owners for a household
  total_cents: Cents | null;
  categories: { key: string; name: string | null; amount_cents: Cents }[];  // name null when the category is gone
}

/** Body of PUT /api/budgets; replaces all of the scope's budgets. */
export interface BudgetsUpdate {
  total_cents: Cents | null;
  categories: { key: string; amount_cents: Cents }[];
}

/** A month's spending against its budgets, with a projection to the month's end. */
export interface BudgetPace {
  month_start: string;             // YYYY-MM-DD
  month_end: string;
  as_of: string | null;            // last day counted; null when the month has not started
  spent_cents: Cents;              // receipt totals
  projected_cents: Cents | null;   // null when too early to tell or not started
  method: "curve" | "linear" | "complete" | null;  // curve: the scope's usual month; linear: too little history
  share: number | null;            // part of a month's spending usually done by as_of
  budget_cents: Cents | null;
  categories: { key: string; name: string | null; budget_cents: Cents; spent_cents: Cents; projected_cents: Cents | null }[];
}

/** A product in the inflation basket; prices are shelf prices per unit, change 0.1 is +10%. */
export interface InflationProduct {
  webshop_id: number;
  title: string;
  unit: PriceBasis;
  before_cents: Cents;
  now_cents: Cents;
  change: number;
  weight: number;                  // share of the basket's spend in the base window
  contribution: number;            // weight * change
}

/** A fixed basket of regular products priced now against the same days a year earlier. Null from the API when the basket is too small. */
export interface Inflation {
  change: number;                  // 0.062 is 6.2% more
  current_from: string;
  current_to: string;
  base_from: string;
  base_to: string;
  products: number;
  coverage: number;                // the basket's share of the base window's spending
  contributors: InflationProduct[];
}

/** Deposits paid and returned in a range. Returns are known from tracked_since (receipts that list payments) on. */
export interface Deposits {
  paid_cents: Cents;
  returned_cents: Cents;
  balance_cents: Cents | null;     // paid minus returned from tracked_since up to the range's end; null when untracked
  tracked_since: string | null;    // YYYY-MM-DD
}

export interface YearProduct { webshop_id: number | null; hq_id: number; title: string; spent_cents: Cents; times_bought: number }

export interface YearPriceRise {
  webshop_id: number;
  title: string;
  unit: PriceBasis;
  before_cents: Cents;
  now_cents: Cents;
  change: number;
  first_bought: string;
  last_bought: string;
}

export interface YearTotals { total_cents: Cents; receipt_count: number; average_receipt_cents: Cents | null; bonus_cents: Cents }

export interface YearReview extends YearTotals {
  year: number;
  stamps_cents: Cents;
  deposit_paid_cents: Cents;
  deposit_returned_cents: Cents | null;  // null when no receipt of the year lists payments
  months: Cents[];                 // 12 receipt totals, January first
  weekdays: number[];              // 7 receipt counts, Monday first
  hours: number[];                 // 24 receipt counts, Amsterdam time
  top_by_spend: YearProduct[];
  top_by_count: YearProduct[];
  categories: { group: LineGroup; cents: Cents }[];
  price_rises: YearPriceRise[];
  previous: YearTotals | null;     // null without receipts in the year before
}

// ---- shopping habits ----

/** A kind of product in a habit: an AH subcategory, or a product without one. webshop_id and title are its most bought product. */
export interface HabitItem { key: string; name: string; webshop_id: number | null; title: string }

/** A staple bought one at a time on many separate trips. */
export interface HabitStaple extends HabitItem {
  trips: number;
  units: number;
  single_share: number;            // part of its trips with exactly one unit
  days_apart: number | null;       // median days between the days it was bought
  big_shop_trips: number;
  small_trips: number;             // trips that were small or a follow-up after a big shop
}

export interface HabitFollowUpItem extends HabitItem { trips: number }

/** How often a big shop is followed by another trip within follow_up_hours, and what is bought then. */
export interface HabitFollowUps {
  big_shops: number;
  followed: number;
  share: number;
  other_share: number | null;      // the same share after trips that are not big shops
  average_cents: Cents | null;
  items: HabitFollowUpItem[];      // non-perishables not in the big shop before
}

export interface HabitWeeks {
  start: string;
  end: string;
  trips_per_week: number;
  days_per_week: number;
  spend_per_week_cents: Cents;
}

export interface HabitRhythm {
  big_shops: number;
  big_shop_weekday: number | null; // 0 Monday … 6 Sunday; null when no day stands out
  big_shop_day_count: number;
  now: HabitWeeks;
  year_before: HabitWeeks | null;
}

export interface HabitSmallTrips {
  trips: number;
  share_of_trips: number;
  per_week: number;
  spent_cents: Cents;
  share_of_spend: number;
  average_cents: Cents | null;
  treat_share: number | null;      // share of their categorised spend on snacks, drinks and treats
}

/** A scope's shopping habits over the year up to window_to. A trip is receipts less than an hour apart. */
export interface Habits {
  window_from: string;
  window_to: string;
  trips: number;
  /** The least total of a big shop, from the scope's own trips; null with too few trips. */
  big_shop_cents: Cents | null;
  /** The total a small trip stays below; null with too few trips. */
  small_trip_cents: Cents | null;
  follow_up_hours: number;
  staples: HabitStaple[];
  follow_ups: HabitFollowUps | null;
  rhythm: HabitRhythm | null;
  small_trips: HabitSmallTrips | null;
}

// ---- the user's own overview ----

export interface OverviewWidgetSetting { id: string; visible: boolean }

/** The widgets of the user's overview in order. GET answers null when the user saved none. */
export interface OverviewLayout { version: 1; widgets: OverviewWidgetSetting[] }

// ---- Product facts, today's price and estimated categories ----

/** One nutrition row in AH's order. code is AH's GS1 code ("ENER-", "FAT", ...); name is AH's Dutch name. */
export interface Nutrient { code: string | null; name: string; value: string }

export type ProductFlag = "organic" | "vegan" | "vegetarian" | "gluten_free" | "lactose_free" | "local" | "frozen";

/** What AH tells about a product. An empty list or null means AH gave none. */
export interface ProductFacts {
  nutri_score: string | null;          // "A".."E"
  nutrition_basis: string | null;      // e.g. "100 g"
  nutrients: Nutrient[];
  ingredients: string | null;
  allergens_contains: string[];
  allergens_may_contain: string[];
  flags: ProductFlag[];
  net_contents: { amount: number; unit: string }[]; // unit "g" | "kg" | "ml" | "cl" | "l" | "piece" | AH's word
  storage: string[];
  origin: string[];
  gtin: string | null;                 // EAN
  availability: "delisted" | "store_only" | "other" | null;
  availability_label: string | null;   // AH's label, for "other"
}

/** Prices for everyone at AH's latest fetch. */
export interface TodayPrice {
  fetched_at: string;
  was_cents: Cents | null;             // regular shelf price
  now_cents: Cents | null;             // with an offer for everyone
  unit_price_cents: Cents | null;      // regular price per unit_price_unit
  unit_price_unit: "kg" | "l" | null;
  offer: string | null;                // e.g. "25% korting"
}

/** The viewer's own offer (Bonus Premium), seen in the last week. */
export interface PersonalOffer { observed_at: string; now_cents: Cents | null; description: string | null }

/** A suggested category for a receipt product AH cannot resolve; title is the AH product it came from. */
export interface CategorySuggestion { hq_id: number; path: CategoryNode[]; title: string; score: number }

// ---- data quality ----

/** A receipt or product from AH that could not be read; it is kept and read again after an update. */
export interface UnparsedItem {
  id: number;
  kind: "receipt" | "product";
  ah_id: string;
  purchased_at: string | null;     // the receipt's time as AH lists it; null for a product or when unknown
  format: string | null;           // such as "receipt.gql.2"
  field: string | null;            // where in AH's answer reading stopped
  error: string | null;
  found_at: string;                // when a sync stored it
}

/** A bought product with no category and no fix of the viewer. */
export interface UncategorizedProduct {
  hq_id: number;
  webshop_id: number | null;
  name: string;                    // a receipt text of it
  title: string | null;            // AH's name, when known
  reason: "unresolved" | "no_category"; // AH cannot say which product it is, or gives it no category
  spent_cents: Cents;              // over every line the viewer sees
  last_bought_at: string;
  suggestion: { path: CategoryNode[]; title: string } | null; // a category AH's search found, a choice only
}

/** A bought product whose category is taken from a similar product and not fixed. */
export interface EstimatedProduct {
  hq_id: number;
  webshop_id: number;
  name: string;
  title: string;
  path: CategoryNode[];            // the estimated category, top level first
  source_title: string | null;     // the product it was taken from
  score: number | null;            // how alike the titles are, 0..1
  spent_cents: Cents;
  last_bought_at: string;
}

/** A receipt whose lines and discounts do not add up to its total. */
export interface UnreconciledReceipt {
  id: number;
  purchased_at: string;
  store: string | null;
  total_cents: Cents;
  diff_cents: Cents;               // the total minus the lines and discounts
}

/**
 * What may be wrong or missing in the viewer's data. The product lists also
 * cover co-members' receipts, as the viewer's fixes apply to those; the rest is
 * the viewer's own.
 */
export interface DataQuality {
  unparsed: UnparsedItem[];        // newest first
  uncategorized: UncategorizedProduct[]; // biggest spend first
  estimated: EstimatedProduct[];   // biggest spend first
  unreconciled: UnreconciledReceipt[]; // newest first
  sync_warnings: string[];         // notes of the last sync: optional fields AH left out, steps that stopped
  last_sync_at: string | null;
}

// ---- login, accounts and admin ----

export type LoginMethod = "local" | "oidc" | "dev";

/** What the login page can offer. */
export interface AuthConfig {
  methods: LoginMethod[];          // ["dev"] alone in dev mode
  registration_open: boolean;      // anyone may create a local account without an invite
  setup_required: boolean;         // no user exists yet; the first admin is created at /setup
  oidc_name?: string | null;       // the OIDC provider's name for the login button
}

/** A new local account, as setup and registration take it. Empty optional fields are left out. */
export interface NewAccount {
  username: string;                // letters, digits, ".", "_" and "-", at most 64
  email?: string;
  display_name?: string;
  password: string;
}

/** An invite or password link that still works. */
export interface TokenInfo { kind: "invite" | "reset"; expires_at: string }

/** A single-use link and when it stops working. */
export interface AccountLink { url: string; expires_at: string }

/** Account metadata an admin sees; never receipts or amounts. */
export interface AdminUser {
  id: string;
  name: string;
  username: string | null;
  email: string | null;
  created_at: string;
  last_login_at: string | null;
  is_admin: boolean;
  disabled: boolean;
  auth_methods: ("local" | "oidc")[];
  ah_status: "ok" | "needs_relink" | null;   // null when no AH account is linked
  ah_last_sync_at: string | null;
  ah_last_sync_error: string | null;
  last_job_state: "queued" | "running" | "done" | "failed" | null;
  last_job_error: string | null;
  last_job_at: string | null;
}

export interface AdminUserCreate { username: string; email?: string; display_name?: string; is_admin: boolean }

export interface AdminUserCreated { user: AdminUser; password_link: AccountLink }

export interface InstanceSettings { registration_open: boolean }

export type AppSettingName =
  | "sync_hour"
  | "notifications_enabled"
  | "notifications_allow_private"
  | "notifications_max_targets"
  | "catalogue_enabled"
  | "catalogue_interval_days"
  | "catalogue_requests_per_day"
  | "similar_requests_per_day"
  | "assortment_requests_per_day"
  | "session_days"
  | "auth_local";

/** A setting an admin can save: the value in force, what is saved, the default, and its range. */
export interface AppSetting {
  name: AppSettingName;
  /** The environment variable that sets it. */
  env: string;
  value: number | boolean;
  saved: number | boolean | null;
  default: number | boolean;
  /** True when the environment variable is set, so the value cannot be changed here. */
  locked: boolean;
  min: number | null;
  max: number | null;
}

export interface AppSettings { settings: AppSetting[] }

/** A value saves a setting, null clears it back to the default, a missing name stays as it is. */
export type AppSettingsUpdate = Partial<Record<AppSettingName, number | boolean | null>>;

/** Unparsed AH data per kind and format, and how the syncs are doing. */
export interface AdminHealth {
  formats: { kind: "receipt" | "product"; ah_format: string | null; open: number; last_seen: string; last_error: string | null }[];
  sync: {
    linked_accounts: number;
    needs_relink: number;
    queued: number;
    running: number;
    failed_last_week: number;
    recent_errors: { user_id: string; at: string | null; error: string | null }[];
  };
}

// ---- notifications ----

/** weekly_weekday is 0 for Monday to 6 for Sunday; summary_hour 0 to 23, Amsterdam time. */
export interface NotificationSettings {
  notify_relink: boolean;
  notify_sync_failing: boolean;
  weekly_enabled: boolean;
  monthly_enabled: boolean;
  weekly_weekday: number;
  summary_hour: number;
}

/** An Apprise URL of the user, shown by its kind (the scheme, like "ntfy") only. */
export interface NotificationTarget {
  id: string;
  kind: string;
  created_at: string;
  test_pending: boolean;           // a test was asked for and not sent yet
  tested_at: string | null;
  test_ok: boolean | null;
}

/** enabled is false when the server sends no notifications at all. */
export interface Notifications {
  enabled: boolean;
  targets: NotificationTarget[];
  settings: NotificationSettings;
}

// ---- alternatives, the basket at today's prices and the catalogue ----

/** A product with its latest regular prices, the same for everyone. */
export interface OfferedProduct {
  webshop_id: number;
  title: string;
  brand: string | null;
  sales_unit_size: string | null;
  image_url: string | null;
  nutri_score: string | null;      // "A".."E"
  shelf_cents: Cents | null;       // one sales unit
  unit_price_cents: Cents | null;  // per unit_price_unit
  unit_price_unit: "kg" | "l" | null;
  price_seen_at: string;
}

/** price_cents is on the item's basis; known when someone in the scope bought it before. */
/** in_store tells whether the viewer's store carries the alternative; null or missing when not known. */
export interface CheaperAlternative {
  product: OfferedProduct;
  known: boolean;
  price_cents: Cents;
  yearly_saving_cents: Cents;
  in_store?: boolean | null;
}

/**
 * A product bought regularly; price_cents and yearly_amount are per basis (kg, l or item).
 * alternatives are the same kind of product; others are the best of the rest of the
 * category, which others_total counts in full.
 */
export interface CheaperItem {
  product: OfferedProduct;
  basis: PriceBasis;
  price_cents: Cents;
  yearly_amount: number;
  yearly_spend_cents: Cents;
  category: string | null;
  alternatives: CheaperAlternative[];
  others: CheaperAlternative[];
  others_total: number;
  /** The same-kind matches wait for AH's similar products, which are not read yet. */
  similar_pending?: boolean;
}

/** yearly_saving_cents adds up the best same-kind saving of every item. */
export interface CheaperList { items: CheaperItem[]; total: number; yearly_saving_cents: Cents; window_from: string; window_to: string }

/** price_change is against the item's price minus 1 (negative when cheaper). */
/** in_store is as in CheaperAlternative. */
export interface HealthierAlternative {
  product: OfferedProduct;
  known: boolean;
  price_cents: Cents;
  price_change: number;
  grades_better: number;
  in_store?: boolean | null;
}

/** alternatives, others, others_total and category are as in CheaperItem. */
export interface HealthierItem {
  product: OfferedProduct;
  basis: PriceBasis;
  price_cents: Cents;
  yearly_spend_cents: Cents;
  category: string | null;
  alternatives: HealthierAlternative[];
  others: HealthierAlternative[];
  others_total: number;
  similar_pending?: boolean;
}

export interface HealthierList { items: HealthierItem[]; total: number; tolerance: number; window_from: string; window_to: string }

/** A suggestion the user hid; a title is null when the product is no longer known. */
export interface HiddenSuggestion {
  webshop_id: number;
  title: string | null;
  alternative_webshop_id: number;
  alternative_title: string | null;
  alternative_image_url: string | null;
  hidden_at: string;
}

/** A product of a past basket at its latest shelf price; paid_cents at the shelf price then, before bonus. */
export interface BasketLine {
  webshop_id: number;
  hq_id: number;
  title: string;
  image_url: string | null;
  quantity: number;
  weight_kg: number | null;
  paid_cents: Cents;
  now_cents: Cents;
  difference_cents: Cents;
  priced_by: PriceBasis;
  price_seen_at: string;
}

export type UncoveredReason = "unknown_product" | "no_price" | "no_unit_price" | "size_changed";

export interface UncoveredLine { webshop_id: number | null; hq_id: number; title: string | null; name: string; paid_cents: Cents; reason: UncoveredReason }

/** coverage is the priced lines' share of what all lines cost then; lines are paged, most paid first. */
export interface BasketNow {
  period_from: string;
  period_to: string;
  paid_cents: Cents;
  now_cents: Cents;
  difference_cents: Cents;
  change: number | null;
  coverage: number | null;
  uncovered_paid_cents: Cents;
  lines: BasketLine[];
  lines_total: number;
  uncovered: UncoveredLine[];
}

// ---- bonus savings, and offers on staples ----

/** What a receipt discount was for: product Bonus, Bonus Box, Premium or personal, the whole receipt (such as Mijn AH Miles), or anything else. */
export type DiscountKind = "bonus" | "bonus_box" | "premium" | "receipt" | "other";

export interface SavingsKind {
  kind: DiscountKind;
  saved_cents: Cents;              // positive
  count: number;                   // how many discounts
}

/** What discounts saved on some days. `kinds` holds every kind, always in the same order. */
export interface SavingsTotals {
  period_from: string;             // YYYY-MM-DD
  period_to: string;
  saved_cents: Cents;
  spent_cents: Cents;
  kinds: SavingsKind[];
}

/** A product by its share of the Bonus and Bonus Box discounts. */
export interface SavingsProduct {
  webshop_id: number | null;
  hq_id: number;
  title: string;
  image_url: string | null;
  saved_cents: Cents;
  times: number;                   // lines that got a discount
}

export interface Savings extends SavingsTotals {
  products: SavingsProduct[];      // biggest saving first
  previous_year: SavingsTotals;    // the same days a year earlier
}

/** "bonus" is an offer for everyone; "premium" and "personal" are the viewer's own. */
export type StapleOfferKind = "bonus" | "premium" | "personal";

/** A current offer on a product the scope buys regularly. AH sends no end date. */
export interface StapleOffer {
  webshop_id: number;
  title: string;
  image_url: string | null;
  sales_unit_size: string | null;
  kind: StapleOfferKind;
  label: string | null;            // AH's offer text, such as "25% korting" or "2 voor 2.99"
  offer_title: string | null;      // the offer's name, such as "Alle Hertog Jan multipacks"
  mechanism: string | null;        // such as "PERCENTAGE" or "X_FOR_Y"
  share: number | null;            // part of the price taken off, when known
  was_cents: Cents | null;
  now_cents: Cents | null;         // multi-buy offers do not lower it
  seen_at: string;                 // ISO time AH showed the offer
  days_bought: number;             // in the last year
}

export interface StapleOffers {
  items: StapleOffer[];            // biggest first
  total: number;
  staples: number;                 // products bought regularly
}

export interface CatalogueStatus {
  enabled: boolean;
  products: number;
  gone: number;
  crawl: {
    started_at: string;
    finished_at: string | null;
    requests: number;
    products: number;
    categories_left: number;
    last_run_at: string | null;
    last_error: string | null;
    failed: { category: number; page: number; error: string }[];
  } | null;
}
