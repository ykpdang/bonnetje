import { request } from "./client";
import type {
  AccountLink,
  AdminHealth,
  AdminUser,
  AdminUserCreate,
  AdminUserCreated,
  AuthConfig,
  BasketNow,
  CatalogueStatus,
  CheaperList,
  HealthierList,
  HiddenSuggestion,
  InstanceSettings,
  AppSettings,
  AppSettingsUpdate,
  NewAccount,
  Notifications,
  NotificationSettings,
  NotificationTarget,
  TokenInfo,
  AhAccount,
  BudgetPace,
  Budgets,
  BudgetsUpdate,
  Deposits,
  Savings,
  StapleOffers,
  CategorySuggestion,
  DataQuality,
  Finding,
  Habits,
  Inflation,
  OverviewLayout,
  YearReview,
  Group,
  Household,
  Invite,
  InvitePreview,
  Line,
  Me,
  MyStore,
  Override,
  Period,
  Platform,
  ProductDetail,
  ProductList,
  ProductQuery,
  CatalogueList,
  CatalogueQuery,
  Receipt,
  ReceiptDetail,
  ReceiptMarks,
  ReceiptQuery,
  Role,
  StoreInfo,
  Summary,
  TagCount,
  TaxonomyNode,
} from "./types";

const enc = encodeURIComponent;

export const getMe = () => request<Me>("GET", "/api/me");

export const getSummary = (scope: string) =>
  request<Summary>("GET", "/api/summary", { params: { scope } });

export const getLines = (scope: string, from: string, to: string) =>
  request<Line[]>("GET", "/api/lines", { params: { scope, from, to } });

/** Query parameters without the unset ones; a list repeats its key. */
function paramsOf(values: Record<string, string | number | string[] | undefined>): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) continue;
    for (const v of Array.isArray(value) ? value : [value]) params.append(key, String(v));
  }
  return params;
}

export const getReceipts = (scope: string, from: string, to: string, query: ReceiptQuery = {}) =>
  request<Receipt[]>("GET", "/api/receipts", { params: paramsOf({ scope, from, to, ...query }) });

export const getStores = (scope: string) => request<string[]>("GET", "/api/stores", { params: { scope } });

export const getProducts = (scope: string, query: ProductQuery = {}) =>
  request<ProductList>("GET", "/api/products", { params: paramsOf({ scope, ...query }) });

/** AH's whole range, with how often the scope bought each product. */
export const getCatalogueProducts = (scope: string, query: CatalogueQuery = {}) =>
  request<CatalogueList>("GET", "/api/catalogue/products", { params: paramsOf({ scope, ...query }) });

export const getReceipt = (id: number) =>
  request<ReceiptDetail>("GET", `/api/receipts/${id}`);

/** Change one of the user's own receipts; a field left out stays as it is. */
export const updateReceipt = (id: number, patch: { tags?: string[]; excluded?: boolean }) =>
  request<ReceiptMarks>("PATCH", `/api/receipts/${id}`, { json: patch });

/** The tags on the scope's receipts, most used first. */
export const getTags = (scope: string) => request<TagCount[]>("GET", "/api/tags", { params: { scope } });

export const getProduct = (webshopId: number, scope: string) =>
  request<ProductDetail>("GET", `/api/products/${webshopId}`, { params: { scope } });

export const getAnomalies = (scope: string, period: Period, date: string) =>
  request<Finding[]>("GET", "/api/anomalies", { params: { scope, period, date } });

/** The link that downloads the lines of a scope and date range as CSV. */
export const exportUrl = (scope: string, from: string, to: string) =>
  `/api/export.csv?${new URLSearchParams({ scope, from, to })}`;

export const getTaxonomy =() => request<TaxonomyNode[]>("GET", "/api/taxonomy");

export const getGroups = () => request<Group[]>("GET", "/api/groups");

export const createGroup = (name: string, color: string) =>
  request<Group>("POST", "/api/groups", { json: { name, color } });

export const updateGroup = (id: string, patch: { name?: string; color?: string }) =>
  request<Group>("PATCH", `/api/groups/${enc(id)}`, { json: patch });

export const deleteGroup = (id: string) =>
  request<void>("DELETE", `/api/groups/${enc(id)}`);

export const addGroupMember = (id: string, taxonomyId: number) =>
  request<Group>("PUT", `/api/groups/${enc(id)}/members/${taxonomyId}`);

export const removeGroupMember = (id: string, taxonomyId: number) =>
  request<Group>("DELETE", `/api/groups/${enc(id)}/members/${taxonomyId}`);

export const getOverrides = () => request<Override[]>("GET", "/api/overrides");

export const getCategorySuggestions = () =>
  request<CategorySuggestion[]>("GET", "/api/category-suggestions");

export const putOverride = (
  hqId: number,
  target: { group_id: string } | { taxonomy_id: number },
) => request<Override>("PUT", `/api/overrides/${hqId}`, { json: target });

export const deleteOverride = (hqId: number) =>
  request<void>("DELETE", `/api/overrides/${hqId}`);

export const getDataQuality = () => request<DataQuality>("GET", "/api/data-quality");

export const getAhAccount = () => request<AhAccount>("GET", "/api/ah-account");

export const linkAhAccount = (text: string, platform: Platform) =>
  request<AhAccount>("POST", "/api/ah-account/link", { json: { text, platform } });

export const unlinkAhAccount = () => request<void>("DELETE", "/api/ah-account");

export const syncNow = () => request<AhAccount>("POST", "/api/sync");

export const createHousehold = (name: string) =>
  request<Household>("POST", "/api/households", { json: { name } });

export const getHousehold = (id: string) =>
  request<Household>("GET", `/api/households/${enc(id)}`);

export const renameHousehold = (id: string, name: string) =>
  request<Household>("PATCH", `/api/households/${enc(id)}`, { json: { name } });

export const deleteHousehold = (id: string) =>
  request<void>("DELETE", `/api/households/${enc(id)}`);

export const createInvite = (id: string) =>
  request<Invite>("POST", `/api/households/${enc(id)}/invites`);

export const previewInvite = (token: string) =>
  request<InvitePreview>("GET", `/api/invites/${enc(token)}`);

export const acceptInvite = (token: string) =>
  request<Household>("POST", `/api/invites/${enc(token)}/accept`, { json: { confirm: true } });

export const setMemberRole = (id: string, userId: string, role: Role) =>
  request<Household>("PATCH", `/api/households/${enc(id)}/members/${enc(userId)}`, {
    json: { role },
  });

export const removeMember = (id: string, userId: string) =>
  request<void>("DELETE", `/api/households/${enc(id)}/members/${enc(userId)}`);

export const logout = () => request<{ redirect: string }>("POST", "/auth/logout");

// ---- budgets, personal inflation, deposits and the year review ----

export const getBudgets = (scope: string) => request<Budgets>("GET", "/api/budgets", { params: { scope } });

export const putBudgets = (scope: string, body: BudgetsUpdate) =>
  request<Budgets>("PUT", "/api/budgets", { params: { scope }, json: body });

/** The pace of the month holding `date`. */
export const getBudgetPace = (scope: string, date: string) =>
  request<BudgetPace>("GET", "/api/budgets/pace", { params: { scope, date } });

export const getInflation = (scope: string, period: "month" | "year", date: string) =>
  request<Inflation | null>("GET", "/api/inflation", { params: { scope, period, date } });

export const getDeposits = (scope: string, from: string, to: string) =>
  request<Deposits>("GET", "/api/deposits", { params: { scope, from, to } });

export const getYearReview = (scope: string, year: number) =>
  request<YearReview>("GET", "/api/year-review", { params: { scope, year: String(year) } });

/** The shopping habits over the year up to `date` (today when later). */
export const getHabits = (scope: string, date: string) =>
  request<Habits>("GET", "/api/habits", { params: { scope, date } });

// ---- the user's own overview ----

export const getOverviewLayout = () => request<OverviewLayout | null>("GET", "/api/overview-layout");

export const putOverviewLayout = (layout: OverviewLayout) =>
  request<OverviewLayout>("PUT", "/api/overview-layout", { json: layout });

/** Forget the saved layout, so the default applies again. */
export const deleteOverviewLayout = () => request<void>("DELETE", "/api/overview-layout");

// ---- login and local accounts ----

export const getAuthConfig = () => request<AuthConfig>("GET", "/auth/config");

export const localLogin = (identifier: string, password: string) =>
  request<{ status: "ok" }>("POST", "/auth/local/login", { json: { identifier, password } });

export const setupLocal = (token: string, account: NewAccount) =>
  request<{ status: "ok" }>("POST", "/auth/setup", { json: { token, ...account } });

export const setupOidc = (token: string) =>
  request<{ redirect: string }>("POST", "/auth/setup/oidc", { json: { token } });

export const register = (account: NewAccount, invite?: string) =>
  request<{ status: "ok" }>("POST", "/auth/register", { json: invite ? { invite, ...account } : account });

export const checkToken = (token: string) => request<TokenInfo>("POST", "/auth/token/check", { json: { token } });

export const resetPassword = (token: string, password: string) =>
  request<{ status: "ok" }>("POST", "/auth/password-reset", { json: { token, password } });

export const changePassword = (current_password: string, new_password: string) =>
  request<{ status: "ok" }>("POST", "/api/me/password", { json: { current_password, new_password } });

// ---- admin ----

export const getAdminUsers = () => request<AdminUser[]>("GET", "/api/admin/users");

export const createAdminUser = (body: AdminUserCreate) =>
  request<AdminUserCreated>("POST", "/api/admin/users", { json: body });

export const updateAdminUser = (id: string, patch: { disabled?: boolean; is_admin?: boolean }) =>
  request<AdminUser>("PATCH", `/api/admin/users/${enc(id)}`, { json: patch });

/** Delete a user; confirm must be their name as the user list shows it. */
export const deleteAdminUser = (id: string, confirm: string) =>
  request<void>("DELETE", `/api/admin/users/${enc(id)}`, { params: { confirm } });

export const createPasswordLink = (id: string) =>
  request<AccountLink>("POST", `/api/admin/users/${enc(id)}/password-reset`);

/**
 * Merge an unused OIDC-only account into a local one.
 *
 * :param confirm: the local username and the OIDC account's email, as the admin typed them.
 */
export const linkOidcUser = (id: string, oidcUserId: string, confirm: { username: string; email: string }) =>
  request<AdminUser>("POST", `/api/admin/users/${enc(id)}/link-oidc`, {
    json: { oidc_user_id: oidcUserId, confirm_username: confirm.username, confirm_email: confirm.email },
  });

export const createAccountInvite = (days: number) =>
  request<AccountLink>("POST", "/api/admin/invites", { json: { days } });

export const getInstanceSettings = () => request<InstanceSettings>("GET", "/api/admin/settings");

export const updateInstanceSettings = (body: InstanceSettings) =>
  request<InstanceSettings>("PATCH", "/api/admin/settings", { json: body });

export const getAppSettings = () => request<AppSettings>("GET", "/api/admin/app-settings");

export const updateAppSettings = (body: AppSettingsUpdate) =>
  request<AppSettings>("PATCH", "/api/admin/app-settings", { json: body });

export const getAdminHealth = () => request<AdminHealth>("GET", "/api/admin/health");

// ---- notifications and the user's own data ----

export const getNotifications = () => request<Notifications>("GET", "/api/notifications");

export const putNotificationSettings = (body: NotificationSettings) =>
  request<Notifications>("PUT", "/api/notifications/settings", { json: body });

export const addNotificationTarget = (url: string) =>
  request<NotificationTarget>("POST", "/api/notifications/targets", { json: { url } });

export const deleteNotificationTarget = (id: string) =>
  request<void>("DELETE", `/api/notifications/targets/${enc(id)}`);

export const testNotificationTarget = (id: string) =>
  request<NotificationTarget>("POST", `/api/notifications/targets/${enc(id)}/test`);

/** The link that downloads all of the user's own data as a ZIP. */
// ---- my store ----

export const getMyStore = () => request<MyStore>("GET", "/api/store");

/** The AH stores near a postal code or place, nearest first. */
export const searchStores = (q: string) => request<StoreInfo[]>("GET", "/api/store/search", { params: { q } });

export const chooseStore = (storeId: number) =>
  request<MyStore>("PUT", "/api/store", { json: { store_id: storeId } });

export const clearStore = () => request<void>("DELETE", "/api/store");

export const ACCOUNT_EXPORT_URL = "/api/account/export";

export const deleteAccount = (confirm: string) => request<void>("DELETE", "/api/account", { json: { confirm } });

// ---- alternatives, the basket at today's prices and the catalogue ----

export const getCheaper = (scope: string, offset = 0, limit = 20) =>
  request<CheaperList>("GET", "/api/alternatives/cheaper", {
    params: { scope, offset: String(offset), limit: String(limit) },
  });

/** tolerance is how much dearer an alternative may be, as a share of the price. */
export const getHealthier = (scope: string, tolerance: number, offset = 0, limit = 20) =>
  request<HealthierList>("GET", "/api/alternatives/healthier", {
    params: { scope, tolerance: String(tolerance), offset: String(offset), limit: String(limit) },
  });

/** The suggestions the user hid, for the user only, most recently hidden first. */
export const getHiddenSuggestions = () => request<HiddenSuggestion[]>("GET", "/api/alternatives/hidden");

/** Stop suggesting alternative for product; hiding it again changes nothing. */
export const hideSuggestion = (product: number, alternative: number) =>
  request<void>("PUT", `/api/alternatives/hidden/${product}/${alternative}`);

/** Suggest a hidden alternative again. */
export const showSuggestion = (product: number, alternative: number) =>
  request<void>("DELETE", `/api/alternatives/hidden/${product}/${alternative}`);

export const getBasketNow = (scope: string, period: "month" | "year", date: string, offset = 0, limit = 20) =>
  request<BasketNow>("GET", "/api/basket-now", {
    params: { scope, period, date, offset: String(offset), limit: String(limit) },
  });

export const getCatalogue = () => request<CatalogueStatus>("GET", "/api/catalogue");

// ---- bonus savings and offers on staples ----

export const getSavings = (scope: string, from: string, to: string) =>
  request<Savings>("GET", "/api/savings", { params: { scope, from, to } });

export const getOffers = (scope: string, offset = 0, limit = 20) =>
  request<StapleOffers>("GET", "/api/offers", {
    params: { scope, offset: String(offset), limit: String(limit) },
  });
