"""Pydantic models for the HTTP API.

Response models carry the type names the frontend uses in src/api/types.ts. Money is integer cents,
timestamps are UTC datetimes and user ids are UUIDs (sent as strings).
"""

from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import Path
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    computed_field,
    model_validator,
)

from bonnetje.ah.device import Platform
from bonnetje.config import (
    AssortmentRequests,
    CatalogueRequests,
    IntervalDays,
    MaxTargets,
    SessionDays,
    SimilarRequests,
    SyncHour,
)
from bonnetje.prices import price_per_size, price_per_unit, shelf_price_cents
from bonnetje.sizes import PriceUnit

BIGINT_MIN = -(2**63)
BIGINT_MAX = 2**63 - 1

# Ids in paths and bodies are stored as Postgres bigint; larger numbers are invalid requests.
RowId = Annotated[int, Path(ge=1, le=BIGINT_MAX)]
HqId = Annotated[int, Path(ge=BIGINT_MIN, le=BIGINT_MAX)]
TaxonomyId = Annotated[int, Field(ge=1, le=BIGINT_MAX)]

Role = Literal["owner", "member"]
GroupName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


class MeHousehold(BaseModel):
    id: UUID
    name: str
    role: Role


class Me(BaseModel):
    id: UUID
    email: str | None
    display_name: str
    username: str | None
    is_admin: bool
    has_password: bool
    has_oidc: bool
    households: list[MeHousehold]


class Summary(BaseModel):
    first_purchase_at: datetime | None
    receipt_count: int


class CategoryNode(BaseModel):
    id: int
    name: str


class LineGroup(BaseModel):
    key: str
    kind: Literal["group", "ah", "unknown"]
    name: str
    color: str | None
    rest: bool


class PricedItem(BaseModel):
    """What was bought on a receipt line, with its prices derived in bonnetje.prices.

    sales_unit_size is the product's size when the line was bought.
    """

    quantity: float
    weight_amount: float | None
    weight_unit: str | None
    unit_price_cents: int | None
    amount_cents: int
    sales_unit_size: str | None

    @computed_field
    @property
    def shelf_price_cents(self) -> int | None:
        """The regular price before bonus: per kg when weighed, else per item."""
        return shelf_price_cents(
            self.quantity,
            self.weight_amount,
            self.weight_unit,
            self.unit_price_cents,
            self.amount_cents,
        )

    @computed_field
    @property
    def price_per_size_cents(self) -> int | None:
        """The shelf price for one sales_unit_size: per item, or per "los per 500 g"."""
        return price_per_size(self.shelf_price_cents, self.weight_amount, self.sales_unit_size)

    @computed_field
    @property
    def price_per_unit_cents(self) -> int | None:
        """The shelf price per kg or per litre, when the weight or volume is known."""
        found = price_per_unit(self.shelf_price_cents, self.weight_amount, self.sales_unit_size)
        return None if found is None else found[0]

    @computed_field
    @property
    def price_unit(self) -> PriceUnit | None:
        """The unit of price_per_unit_cents: "kg" or "l"."""
        found = price_per_unit(self.shelf_price_cents, self.weight_amount, self.sales_unit_size)
        return None if found is None else found[1]


class Line(PricedItem):
    id: int
    receipt_id: int
    user_id: UUID
    purchased_at: datetime
    hq_id: int
    webshop_id: int | None
    name: str
    title: str | None
    image_url: str | None
    discount_share_cents: int
    net_cents: int
    deposit_cents: int
    discount_flag: Literal["B", "BB"] | None
    category_path: list[CategoryNode]
    group: LineGroup
    drill_path: list[CategoryNode]
    # True when category_path is an estimate: AH gives the product no category and the
    # viewer has not fixed it.
    category_estimated: bool = False
    # True when the receipt's owner excluded it from statistics.
    excluded: bool = False


TAG_MAX_LENGTH = 40
TAGS_PER_RECEIPT = 10

# No control characters: Postgres rejects a NUL in text, and the others cannot be shown.
Tag = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=TAG_MAX_LENGTH,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class Receipt(BaseModel):
    """A receipt. tags are its owner's, A to Z; excluded is set when the owner left it out of
    the statistics."""

    id: int
    user_id: UUID
    purchased_at: datetime
    store: str | None
    total_cents: int
    discount_total_cents: int
    stamps_cents: int
    line_count: int
    excluded: bool = False
    tags: list[str] = Field(default_factory=list)


class ReceiptUpdate(BaseModel):
    """Body of PATCH /api/receipts/{id}; a field that is left out stays as it is.

    tags replaces all of the receipt's tags. Inner runs of spaces become one space, and a tag
    given twice regardless of case is kept once.
    """

    excluded: bool | None = None
    tags: Annotated[list[Tag], Field(max_length=TAGS_PER_RECEIPT)] | None = None


class ReceiptMarks(BaseModel):
    """A receipt's tags and whether it is excluded from statistics."""

    excluded: bool
    tags: list[str]


class TagCount(BaseModel):
    """A tag and the number of receipts in the scope that have it."""

    tag: str
    receipts: int


class Discount(BaseModel):
    type: str
    name: str
    amount_cents: int


class ReceiptDetail(Receipt):
    lines: list[Line]
    discounts: list[Discount]


class Purchase(PricedItem):
    receipt_id: int
    user_id: UUID
    purchased_at: datetime
    net_cents: int
    bonus: bool
    # True when the receipt is excluded from statistics.
    excluded: bool


class Product(BaseModel):
    """hq_id is None for a product no receipt line can point at."""

    webshop_id: int
    hq_id: int | None
    title: str
    brand: str | None
    sales_unit_size: str | None
    image_url: str | None
    category_path: list[CategoryNode]
    # True when category_path is estimated from estimated_from, a similar product's title.
    category_estimated: bool = False
    estimated_from: str | None = None


class StoreInfo(BaseModel):
    """An AH store and its address, as AH lists it."""

    id: int
    name: str | None
    street: str | None
    house_number: str | None
    house_number_extra: str | None
    postal_code: str | None
    city: str | None


class StoreStatus(BaseModel):
    """Whether the viewer's store carries a product, and when AH said so."""

    in_store: bool
    checked_at: datetime
    store: StoreInfo


class MyStore(BaseModel):
    """The store the user chose, if any.

    available is false when the instance has "my store" switched off; nothing is then shown
    about stores.
    """

    available: bool
    store: StoreInfo | None


class StoreChoice(BaseModel):
    store_id: Annotated[int, Field(ge=1, le=BIGINT_MAX)]


class ProductDetail(BaseModel):
    """A product with its purchases, which are empty for a product the scope never bought.

    facts, today and personal_offer are None when AH's stored data has none. store is None
    when the viewer chose no store or it is not known whether their store carries the product.
    """

    product: Product
    purchases: list[Purchase]
    facts: "ProductFacts | None" = None
    today: "TodayPrice | None" = None
    personal_offer: "PersonalOffer | None" = None
    store: StoreStatus | None = None


class ProductRow(BaseModel):
    """A product on the scope's receipts, with what was spent on it.

    webshop_id is None for receipt lines whose product is not known; hq_id then names
    them. name is the newest receipt text. shelf_price_cents is the regular price at the
    newest purchase: per kg when weighed, else per item.
    """

    webshop_id: int | None
    hq_id: int | None
    title: str | None
    name: str
    brand: str | None
    sales_unit_size: str | None
    image_url: str | None
    spent_cents: int
    times_bought: int
    # On how many receipts excluded from statistics it is; they are not in spent_cents
    # and times_bought.
    excluded_times: int
    last_bought_at: datetime
    shelf_price_cents: int | None
    weighed: bool
    # True when the product counts with an estimated category the viewer has not fixed.
    category_estimated: bool = False


class ProductList(BaseModel):
    items: list[ProductRow]
    total: int


class CatalogueRow(BaseModel):
    """A product of AH's range, with how often the scope bought it.

    The prices are the regular ones: shelf_cents for one sales unit and unit_price_cents per
    unit_price_unit ("kg" or "l"). times_bought counts the scope's receipts it is on, 0 when
    the scope never bought it.
    """

    webshop_id: int
    title: str
    brand: str | None
    sales_unit_size: str | None
    image_url: str | None
    shelf_cents: int | None
    unit_price_cents: int | None
    unit_price_unit: Literal["kg", "l"] | None
    times_bought: int


class CatalogueList(BaseModel):
    items: list[CatalogueRow]
    total: int


class Group(BaseModel):
    id: UUID
    name: str
    color: str
    taxonomy_ids: list[int]


class GroupCreate(BaseModel):
    name: GroupName
    color: Color


class GroupUpdate(BaseModel):
    name: GroupName | None = None
    color: Color | None = None


class TaxonomyNode(BaseModel):
    id: int
    name: str
    parent_id: int | None
    group_id: UUID | None


class Override(BaseModel):
    hq_id: int
    group_id: UUID | None
    taxonomy_id: int | None


class OverrideSet(BaseModel):
    """Body of PUT /api/overrides/{hq_id}: exactly one of group_id and taxonomy_id."""

    group_id: UUID | None = None
    taxonomy_id: TaxonomyId | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.group_id is None) == (self.taxonomy_id is None):
            raise ValueError("give exactly one of group_id and taxonomy_id")
        return self


class SyncStatus(BaseModel):
    state: Literal["idle", "queued", "running"]
    done: int
    total: int | None


class LoginUrls(BaseModel):
    """The AH login URL for each phone type; a code only works for the type it was made for."""

    ios: str
    android: str


class AhAccount(BaseModel):
    status: Literal["not_linked", "ok", "needs_relink"]
    # The phone type the account was linked as; null when no account is linked.
    platform: Platform | None
    last_sync_at: datetime | None
    last_sync_error: str | None
    last_sync_warning: str | None
    sync: SyncStatus
    login_urls: LoginUrls


class AhLink(BaseModel):
    """Body of POST /api/ah-account/link.

    text holds the login code and platform is the phone type whose login URL the user opened.
    """

    text: str
    platform: Platform = "ios"


class HouseholdMember(BaseModel):
    user_id: UUID
    display_name: str
    role: Role
    joined_at: datetime


class Household(BaseModel):
    id: UUID
    name: str
    members: list[HouseholdMember]


class HouseholdCreate(BaseModel):
    name: GroupName


class HouseholdUpdate(BaseModel):
    name: GroupName


class MemberUpdate(BaseModel):
    role: Role


class Invite(BaseModel):
    url: str
    expires_at: datetime


class InvitePreview(BaseModel):
    """What an invite link joins, shown before the user agrees to join."""

    household_name: str
    inviter_name: str


class InviteAccept(BaseModel):
    """Body of POST /api/invites/{token}/accept.

    confirm must be true, so only a request made on purpose joins a household.
    """

    confirm: Literal[True]


PriceBasis = Literal["item", "kg", "l"]


class SpendDriver(BaseModel):
    """A top-level group that accounts for part of a period's extra spend."""

    group: LineGroup
    extra_cents: int


class SpendUp(BaseModel):
    """The period's total is well above a usual period.

    usual_cents is the median total of the history periods. drivers is empty when the extra
    is spread over many groups. last_year_cents is the same month last year, set only when
    the total is about the same as it.
    """

    kind: Literal["spend_up"] = "spend_up"
    total_cents: int
    usual_cents: int
    drivers: list[SpendDriver]
    last_year_cents: int | None


class TopProduct(BaseModel):
    webshop_id: int
    title: str
    cents: int


class CategorySpike(BaseModel):
    """A top-level group costs far more this month than usual.

    top_product is the product that accounts for a large share of the extra, if any. tag is
    a tag of the receipt that accounts for most of the extra, if any.
    """

    kind: Literal["category_spike"] = "category_spike"
    group: LineGroup
    current_cents: int
    usual_cents: int
    top_product: TopProduct | None
    tag: str | None = None


class PriceRise(BaseModel):
    """A product's shelf price reached its highest level in months_high months.

    The prices are per unit: per item, kg or litre. before_size and now_size are the pack
    sizes before and now, set only when they differ; now_pack_cents is then the shelf
    price of one pack now.
    """

    kind: Literal["price_rise"] = "price_rise"
    webshop_id: int
    title: str
    unit: PriceBasis
    before_cents: int
    now_cents: int
    months_high: int
    yearly_extra_cents: int
    before_size: str | None
    now_size: str | None
    now_pack_cents: int | None


class Switched(BaseModel):
    """A staple stopped and another product in the same AH category took its place.

    The prices are per unit. monthly_change_cents is negative when the new product is
    cheaper.
    """

    kind: Literal["switched"] = "switched"
    from_webshop_id: int
    from_title: str
    to_webshop_id: int
    to_title: str
    unit: PriceBasis
    from_cents: int
    to_cents: int
    monthly_change_cents: int


class StapleLapsed(BaseModel):
    """A staple, usually bought every usual_days days, was not bought since last_bought."""

    kind: Literal["staple_lapsed"] = "staple_lapsed"
    webshop_id: int
    title: str
    usual_days: int
    last_bought: date


class NewRegular(BaseModel):
    """A product bought times times in weeks_window weeks, after a long time without it."""

    kind: Literal["new_regular"] = "new_regular"
    webshop_id: int
    title: str
    times: int
    weeks_window: int
    spent_cents: int


Finding = Annotated[
    SpendUp | CategorySpike | PriceRise | Switched | StapleLapsed | NewRegular,
    Field(discriminator="kind"),
]


class LogoutResult(BaseModel):
    redirect: str


# ---- login methods, local accounts and admin ----

LoginMethod = Literal["local", "oidc", "dev"]
# Letters, digits, dot, underscore and dash; never "@", so it cannot be read as an email.
Username = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,64}$")]
Email = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
# The password rules are checked by the route, so it can name the rule that failed.
Password = Annotated[str, StringConstraints(max_length=1024)]
SecretToken = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class AuthConfig(BaseModel):
    """What the login page can offer."""

    methods: list[LoginMethod]
    registration_open: bool
    setup_required: bool
    oidc_name: str | None = None


class LocalLogin(BaseModel):
    identifier: Annotated[str, StringConstraints(min_length=1, max_length=254)]
    password: Password


class LoginResult(BaseModel):
    status: Literal["ok"]


class Redirect(BaseModel):
    redirect: str


class NewAccount(BaseModel):
    username: Username
    email: Email | None = None
    display_name: DisplayName | None = None
    password: Password


class Setup(NewAccount):
    token: SecretToken


class OidcSetup(BaseModel):
    token: SecretToken


class Register(NewAccount):
    invite: SecretToken | None = None


class TokenCheck(BaseModel):
    token: SecretToken


class TokenInfo(BaseModel):
    kind: Literal["invite", "reset"]
    expires_at: datetime


class PasswordReset(BaseModel):
    token: SecretToken
    password: Password


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


class AdminUser(BaseModel):
    """Account metadata an admin sees. It never includes receipts or amounts."""

    id: UUID
    name: str
    username: str | None
    email: str | None
    created_at: datetime
    last_login_at: datetime | None
    is_admin: bool
    disabled: bool
    auth_methods: list[Literal["local", "oidc"]]
    ah_status: Literal["ok", "needs_relink"] | None
    ah_last_sync_at: datetime | None
    ah_last_sync_error: str | None
    last_job_state: Literal["queued", "running", "done", "failed"] | None
    last_job_error: str | None
    last_job_at: datetime | None


class AdminUserCreate(BaseModel):
    username: Username
    email: Email | None = None
    display_name: DisplayName | None = None
    is_admin: bool = False


class AdminUserUpdate(BaseModel):
    disabled: bool | None = None
    is_admin: bool | None = None


class AdminLinkOidc(BaseModel):
    oidc_user_id: UUID
    # The local account's username and the OIDC account's email, typed by the admin.
    confirm_username: Annotated[str, StringConstraints(min_length=1, max_length=254)]
    confirm_email: Annotated[str, StringConstraints(min_length=1, max_length=254)]


class Link(BaseModel):
    """A single-use link and when it stops working."""

    url: str
    expires_at: datetime


class AdminUserCreated(BaseModel):
    user: AdminUser
    password_link: Link


class InviteCreate(BaseModel):
    days: Annotated[int, Field(ge=1, le=30)] = 7


class InstanceSettings(BaseModel):
    registration_open: bool


class InstanceSettingsUpdate(BaseModel):
    registration_open: bool


class AppSetting(BaseModel):
    """One setting that can be saved on the Admin page.

    value is the value in force: the env variable's when locked, else the saved value, else
    the default. min and max are None where there is no limit.
    """

    name: str
    env: str
    value: bool | int
    saved: bool | int | None
    default: bool | int
    locked: bool
    min: int | None
    max: int | None


class AppSettings(BaseModel):
    settings: list[AppSetting]


class AppSettingsUpdate(BaseModel):
    """Values to save; None clears a saved value, a left-out field stays as it is."""

    model_config = ConfigDict(extra="forbid")

    sync_hour: Annotated[SyncHour, Strict()] | None = None
    notifications_enabled: Annotated[bool, Strict()] | None = None
    notifications_allow_private: Annotated[bool, Strict()] | None = None
    notifications_max_targets: Annotated[MaxTargets, Strict()] | None = None
    catalogue_enabled: Annotated[bool, Strict()] | None = None
    catalogue_interval_days: Annotated[IntervalDays, Strict()] | None = None
    catalogue_requests_per_day: Annotated[CatalogueRequests, Strict()] | None = None
    similar_requests_per_day: Annotated[SimilarRequests, Strict()] | None = None
    assortment_requests_per_day: Annotated[AssortmentRequests, Strict()] | None = None
    session_days: Annotated[SessionDays, Strict()] | None = None
    auth_local: Annotated[bool, Strict()] | None = None


class FormatHealth(BaseModel):
    kind: Literal["receipt", "product"]
    ah_format: str | None
    open: int
    last_seen: datetime
    last_error: str | None


class SyncError(BaseModel):
    user_id: UUID
    at: datetime | None
    error: str | None


class SyncHealth(BaseModel):
    linked_accounts: int
    needs_relink: int
    queued: int
    running: int
    failed_last_week: int
    recent_errors: list[SyncError]


class AdminHealth(BaseModel):
    formats: list[FormatHealth]
    sync: SyncHealth


# ---- budgets, personal inflation, deposits and the year review ----

BUDGET_MAX_CENTS = 10**10
BudgetCents = Annotated[int, Field(ge=1, le=BUDGET_MAX_CENTS)]
# "ah:<taxonomy id>" for an AH top-level category, or "group:<uuid>" for an own group.
BudgetKey = Annotated[
    str,
    StringConstraints(
        pattern=r"^(ah:[0-9]{1,18}|group:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
        r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
    ),
]


class BudgetCategory(BaseModel):
    """A monthly budget for one top-level category or group.

    name is the AH category or group name; None when it no longer exists.
    """

    key: str
    name: str | None
    amount_cents: int


class Budgets(BaseModel):
    """A scope's monthly budgets: a total and per-category limits.

    can_edit says whether the caller may change them: always for "me", only owners for a
    household.
    """

    can_edit: bool
    total_cents: int | None
    categories: list[BudgetCategory]


def normalize_budget_key(key: str) -> str:
    """Return the one spelling of a budget key: "ah:<id>" without leading zeros, or "group:<uuid>".

    :param key: A key that matches BudgetKey.
    :return: The key as it is stored.
    """
    kind, _, value = key.partition(":")
    if kind.lower() == "ah":
        return f"ah:{int(value)}"
    return f"group:{UUID(value)}"


class BudgetCategoryUpdate(BaseModel):
    key: BudgetKey
    amount_cents: BudgetCents


class BudgetsUpdate(BaseModel):
    """Body of PUT /api/budgets: replaces all of a scope's budgets."""

    total_cents: BudgetCents | None = None
    categories: list[BudgetCategoryUpdate] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _distinct_keys(self) -> Self:
        keys = [normalize_budget_key(category.key) for category in self.categories]
        if len(set(keys)) != len(keys):
            raise ValueError("each category may have only one budget")
        return self


class CategoryPace(BaseModel):
    key: str
    name: str | None
    budget_cents: int
    spent_cents: int
    projected_cents: int | None


class BudgetPace(BaseModel):
    """A month's spending against its budget, and where it is heading.

    as_of is the last day counted: today for the current month, the month's end for a past
    month and None for a month that has not started. spent_cents is the receipt totals, as
    the overview counts them. projected_cents is the projection to the month's end, None when
    it is too early to tell; method says how it was made: "curve" from the scope's usual
    spending over a month, "linear" when there is too little history for that, "complete"
    for a finished month. share is the part of a month's spending usually done by as_of.
    """

    month_start: date
    month_end: date
    as_of: date | None
    spent_cents: int
    projected_cents: int | None
    method: Literal["curve", "linear", "complete"] | None
    share: float | None
    budget_cents: int | None
    categories: list[CategoryPace]


class InflationProduct(BaseModel):
    """A product in the basket, with its typical shelf price in both windows.

    The prices are per unit (item, kg or litre). weight is its share of the basket's spend
    in the base window, and contribution what it adds to the basket's change.
    """

    webshop_id: int
    title: str
    unit: PriceBasis
    before_cents: int
    now_cents: int
    change: float
    weight: float
    contribution: float


class Inflation(BaseModel):
    """How much a fixed basket of the scope's regular products costs now against a year ago.

    change is the weighted change of the basket's shelf prices: 0.062 is 6.2% more.
    The current window ends at the period's end or today; the base window is the same days
    a year earlier. coverage is the basket's share of all spending in the base window.
    contributors are the products that moved the basket most.
    """

    change: float
    current_from: date
    current_to: date
    base_from: date
    base_to: date
    products: int
    coverage: float
    contributors: list[InflationProduct]


class Deposits(BaseModel):
    """Deposits (statiegeld) paid on bottles and cans, and deposits returned.

    Returns are known only from receipts that list their payments, the first of which is
    tracked_since; before that, and when tracked_since is None, returned_cents misses them.
    balance_cents is what was paid minus what was returned from tracked_since up to the
    range's end: deposit still out when positive. It is None when nothing is tracked by then.
    """

    paid_cents: int
    returned_cents: int
    balance_cents: int | None
    tracked_since: date | None


class YearProduct(BaseModel):
    """A product in the year review. webshop_id is None when the product is not known."""

    webshop_id: int | None
    hq_id: int
    title: str
    spent_cents: int
    times_bought: int


class YearCategory(BaseModel):
    group: LineGroup
    cents: int


class YearPriceRise(BaseModel):
    """A product whose shelf price per unit went up from its first to its last purchase."""

    webshop_id: int
    title: str
    unit: PriceBasis
    before_cents: int
    now_cents: int
    change: float
    first_bought: date
    last_bought: date


class YearTotals(BaseModel):
    total_cents: int
    receipt_count: int
    average_receipt_cents: int | None
    bonus_cents: int


class YearReview(BaseModel):
    """A year of a scope's spending.

    months holds the receipt totals per month, January first. weekdays counts receipts per
    weekday, Monday first, and hours per hour of the day, in Amsterdam time. bonus_cents is
    the discount received, as a positive amount. deposit_returned_cents is None when
    payments were not tracked for anyone in the scope before the year ended; when tracking
    began during the year it counts only the returns from then on. previous is the year
    before, None without receipts in it.
    """

    year: int
    total_cents: int
    receipt_count: int
    average_receipt_cents: int | None
    bonus_cents: int
    stamps_cents: int
    deposit_paid_cents: int
    deposit_returned_cents: int | None
    months: list[int]
    weekdays: list[int]
    hours: list[int]
    top_by_spend: list[YearProduct]
    top_by_count: list[YearProduct]
    categories: list[YearCategory]
    price_rises: list[YearPriceRise]
    previous: YearTotals | None


# ---- shopping habits ----


class HabitItem(BaseModel):
    """A kind of product in a habit: an AH subcategory, or one product without a category.

    name is the subcategory's name or the product's title. webshop_id and title are the
    product bought most often in it, for a link; webshop_id is None when it is not known.
    """

    key: str
    name: str
    webshop_id: int | None
    title: str


class HabitStaple(HabitItem):
    """A staple bought one at a time on many separate trips.

    single_share is the part of its trips with exactly one unit. days_apart is the median
    number of days between the days it was bought. big_shop_trips counts its trips that were
    big shops, and small_trips its trips that were small or a follow-up after a big shop.
    """

    trips: int
    units: float
    single_share: float
    days_apart: float | None
    big_shop_trips: int
    small_trips: int


class HabitFollowUpItem(HabitItem):
    """An item bought on follow-up trips that was not in the big shop before; trips counts
    those follow-ups."""

    trips: int


class HabitFollowUps(BaseModel):
    """How often a big shop is followed by another trip within follow_up_hours.

    followed counts the big shops with a follow-up: a trip that is not a big shop, within
    the hours after it. share is followed / big_shops; other_share is the same share for the
    trips that are not big shops. average_cents is the average follow-up trip. Trips that
    started too late in the window to have had their follow-up are left out. A big shop
    followed by another big shop counts as not followed.
    """

    big_shops: int
    followed: int
    share: float
    other_share: float | None
    average_cents: int | None
    items: list[HabitFollowUpItem]


class HabitWeeks(BaseModel):
    """Trips, shopping days and spend per week over some weeks of days, both included."""

    start: date
    end: date
    trips_per_week: float
    days_per_week: float
    spend_per_week_cents: int


class HabitRhythm(BaseModel):
    """The usual big-shop day and the trips per week, now and a year earlier.

    big_shop_weekday is 0 for Monday up to 6 for Sunday, None when no day stands out or
    there are too few big shops; big_shop_day_count is how many big shops fell on it.
    year_before is the same weeks a year earlier, None without receipts that far back.
    """

    big_shops: int
    big_shop_weekday: int | None
    big_shop_day_count: int
    now: HabitWeeks
    year_before: HabitWeeks | None


class HabitSmallTrips(BaseModel):
    """Trips below the small-trip amount.

    share_of_trips and share_of_spend compare with all trips. treat_share is the part of
    their spend on snacks, sweets, drinks and other treats, among lines with a category;
    None when none have one.
    """

    trips: int
    share_of_trips: float
    per_week: float
    spent_cents: int
    share_of_spend: float
    average_cents: int | None
    treat_share: float | None


class Habits(BaseModel):
    """A scope's shopping habits over the window_from to window_to days.

    A trip is one or more receipts less than an hour apart, with their totals summed. Each
    part is None when there is too little data for it. The amounts are the thresholds used,
    worked out from the scope's own trips: big_shop_cents is the least total of a big shop,
    small_trip_cents the total a small trip stays below; each is None with too few trips.
    """

    window_from: date
    window_to: date
    trips: int
    big_shop_cents: int | None
    small_trip_cents: int | None
    follow_up_hours: int
    staples: list[HabitStaple]
    follow_ups: HabitFollowUps | None
    rhythm: HabitRhythm | None
    small_trips: HabitSmallTrips | None


# ---- Product facts, today's price and estimated categories ----


class Nutrient(BaseModel):
    """One row of a nutrition table, in AH's order.

    code is AH's GS1 code ("ENER-", "FAT", "FASAT", "CHOAVL", "SUGAR-", "FIBTG", "PRO-",
    "SALTEQ", ...), name AH's Dutch name and value the amount with its unit.
    """

    code: str | None
    name: str
    value: str


class NetContent(BaseModel):
    """unit is "g", "kg", "ml", "cl", "l", "piece" or AH's own word."""

    amount: float
    unit: str


ProductFlag = Literal[
    "organic", "vegan", "vegetarian", "gluten_free", "lactose_free", "local", "frozen"
]


class ProductFacts(BaseModel):
    """What AH tells about a product. An empty list or None means AH gave none.

    nutrition_basis is what the nutrients are given for, for example "100 g". availability is
    "delisted" (no longer sold), "store_only" or "other", with AH's label in
    availability_label for "other".
    """

    nutri_score: str | None
    nutrition_basis: str | None
    nutrients: list[Nutrient]
    ingredients: str | None
    allergens_contains: list[str]
    allergens_may_contain: list[str]
    flags: list[ProductFlag]
    net_contents: list[NetContent]
    storage: list[str]
    origin: list[str]
    gtin: str | None
    availability: Literal["delisted", "store_only", "other"] | None
    availability_label: str | None


class TodayPrice(BaseModel):
    """The prices for everyone at AH's latest fetch of the product.

    was_cents is the regular shelf price, now_cents the price with an offer for everyone and
    offer that offer's text, for example "25% korting". unit_price_cents is the regular price
    per unit_price_unit.
    """

    fetched_at: datetime
    was_cents: int | None
    now_cents: int | None
    unit_price_cents: int | None
    unit_price_unit: Literal["kg", "l"] | None
    offer: str | None


class PersonalOffer(BaseModel):
    """The viewer's own offer on the product (Bonus Premium), as last seen."""

    observed_at: datetime
    now_cents: int | None
    description: str | None


class CategorySuggestion(BaseModel):
    """A suggested category for a receipt product AH cannot resolve.

    path is the category, top level first; title is the AH product it was taken from and
    score how alike that title is to the receipt text, from 0 to 1.
    """

    hq_id: int
    path: list[CategoryNode]
    title: str
    score: float


# ---- Data quality ----


class UnparsedItem(BaseModel):
    """A receipt or product from AH that could not be read; it is kept and read again later.

    purchased_at is the receipt's time as AH lists it, or None for a product or when AH sent
    none. field is where in AH's answer reading stopped, and found_at when the sync stored it.
    """

    id: int
    kind: Literal["receipt", "product"]
    ah_id: str
    purchased_at: datetime | None
    format: str | None
    field: str | None
    error: str | None
    found_at: datetime


class SuggestedCategory(BaseModel):
    """A category AH's search found for a product, offered as a choice only."""

    path: list[CategoryNode]
    title: str


class UncategorizedProduct(BaseModel):
    """A bought product that counts as unknown: it has no category and no fix.

    reason is unresolved when AH cannot say which product a receipt text is, and no_category
    when AH knows the product but gives it no category. name is a receipt text of it; title is
    AH's name, when known. spent_cents is the net spend on it over all lines the viewer sees.
    """

    hq_id: int
    webshop_id: int | None
    name: str
    title: str | None
    reason: Literal["unresolved", "no_category"]
    spent_cents: int
    last_bought_at: datetime
    suggestion: SuggestedCategory | None


class EstimatedProduct(BaseModel):
    """A bought product whose category is taken from a similar product, and not fixed.

    path is the estimated category, top level first; source_title is the product it was
    taken from and score how alike the titles are, from 0 to 1.
    """

    hq_id: int
    webshop_id: int
    name: str
    title: str
    path: list[CategoryNode]
    source_title: str | None
    score: float | None
    spent_cents: int
    last_bought_at: datetime


class UnreconciledReceipt(BaseModel):
    """A receipt whose lines and discounts do not add up to its total.

    diff_cents is the total minus the sum of the lines and discounts.
    """

    id: int
    purchased_at: datetime
    store: str | None
    total_cents: int
    diff_cents: int


class DataQuality(BaseModel):
    """What may be wrong or missing in the viewer's data.

    unparsed, unreconciled and sync_warnings are the viewer's own. uncategorized and
    estimated cover the products on the viewer's and their co-members' receipts, because the
    viewer's fixes apply to those too. sync_warnings are the notes of the last sync about
    optional fields AH left out and steps that stopped early.
    """

    unparsed: list[UnparsedItem]
    uncategorized: list[UncategorizedProduct]
    estimated: list[EstimatedProduct]
    unreconciled: list[UnreconciledReceipt]
    sync_warnings: list[str]
    last_sync_at: datetime | None


# ---- Alternatives from the catalogue, and the basket at today's prices ----


class OfferedProduct(BaseModel):
    """A product with its latest known regular prices, the same for everyone.

    shelf_cents is the price of one sales unit and unit_price_cents the price per
    unit_price_unit; price_seen_at is when AH last showed these prices.
    """

    webshop_id: int
    title: str
    brand: str | None
    sales_unit_size: str | None
    image_url: str | None
    nutri_score: str | None
    shelf_cents: int | None
    unit_price_cents: int | None
    unit_price_unit: Literal["kg", "l"] | None
    price_seen_at: datetime


class CheaperAlternative(BaseModel):
    """A product in the same AH category that costs clearly less on the same basis.

    price_cents is its price on the item's basis. known is true when someone in the scope
    has bought it before. yearly_saving_cents is what switching saves at the scope's amounts.
    in_store tells whether the viewer's store carries it; None when that is not known.
    """

    product: OfferedProduct
    known: bool
    price_cents: int
    yearly_saving_cents: int
    in_store: bool | None = None


class CheaperItem(BaseModel):
    """A product the scope buys regularly, with cheaper alternatives, best saving first.

    basis is what prices are compared per: "kg", "l", or "item" when neither product has a
    price per kg or litre. price_cents is this product's price on that basis and
    yearly_amount how many kg, litres or items the scope buys in a year. alternatives are the
    precise matches: the same kind of product. others are the best of the other cheaper
    products in the category, which others_total counts in full; category is its name.
    similar_pending is true while the precise matches wait for AH's similar products, which
    the worker has not read yet.
    """

    product: OfferedProduct
    basis: PriceBasis
    price_cents: int
    yearly_amount: float
    yearly_spend_cents: int
    category: str | None
    alternatives: list[CheaperAlternative]
    others: list[CheaperAlternative]
    others_total: int
    similar_pending: bool = False


class CheaperList(BaseModel):
    """total counts every item; window_from and window_to are the days the amounts come from.

    yearly_saving_cents adds up, over every item, the saving of its first precise match: the
    best one, or the best one the viewer's store carries when it does not carry the others.
    """

    items: list[CheaperItem]
    total: int
    yearly_saving_cents: int
    window_from: date
    window_to: date


class HealthierAlternative(BaseModel):
    """A product in the same AH category with a better Nutri-Score at a similar price.

    grades_better is how many grades better its Nutri-Score is; price_change is its price
    against the item's on their shared basis, minus 1 (negative when it is cheaper). in_store
    is as in CheaperAlternative.
    """

    product: OfferedProduct
    known: bool
    price_cents: int
    price_change: float
    grades_better: int
    in_store: bool | None = None


class HealthierItem(BaseModel):
    """A product the scope buys regularly, with healthier alternatives, biggest step first.

    alternatives, others, others_total, category and similar_pending are as in CheaperItem.
    """

    product: OfferedProduct
    basis: PriceBasis
    price_cents: int
    yearly_spend_cents: int
    category: str | None
    alternatives: list[HealthierAlternative]
    others: list[HealthierAlternative]
    others_total: int
    similar_pending: bool = False


class HealthierList(BaseModel):
    """tolerance is how much dearer an alternative may be, as a share of the price."""

    items: list[HealthierItem]
    total: int
    tolerance: float
    window_from: date
    window_to: date


class HiddenSuggestion(BaseModel):
    """A suggestion the user hid: alternative as an alternative for product.

    A product the app no longer knows has the title None.
    """

    webshop_id: int
    title: str | None
    alternative_webshop_id: int
    alternative_title: str | None
    alternative_image_url: str | None
    hidden_at: datetime


class BasketLine(BaseModel):
    """A product of the basket priced at its latest known shelf price.

    paid_cents is what its lines cost at the shelf price then (before bonus), now_cents what
    they cost at the latest one. quantity counts items and weight_kg the weight of weighed
    lines. priced_by is "item", or "kg" or "l" for weighed lines and for packs whose size has
    changed since.
    """

    webshop_id: int
    hq_id: int
    title: str
    image_url: str | None
    quantity: float
    weight_kg: float | None
    paid_cents: int
    now_cents: int
    difference_cents: int
    priced_by: PriceBasis
    price_seen_at: datetime


class UncoveredLine(BaseModel):
    """A product of the basket without a current price, which is not guessed.

    reason is "unknown_product" (AH does not know the receipt product), "no_price", "no_unit_price"
    (a weighed product without a price per kg) or "size_changed" (the pack changed and it has
    no price per kg or litre).
    """

    webshop_id: int | None
    hq_id: int
    title: str | None
    name: str
    paid_cents: int
    reason: Literal["unknown_product", "no_price", "no_unit_price", "size_changed"]


class BasketNow(BaseModel):
    """A past period's basket at the latest known shelf prices.

    paid_cents and now_cents add up the priced lines only; change is now against paid, minus
    1. coverage is the priced lines' share of what all lines cost then. lines are paged, most
    paid first, and lines_total counts them all; uncovered lists every unpriced product.
    """

    period_from: date
    period_to: date
    paid_cents: int
    now_cents: int
    difference_cents: int
    change: float | None
    coverage: float | None
    uncovered_paid_cents: int
    lines: list[BasketLine]
    lines_total: int
    uncovered: list[UncoveredLine]


# ---- Bonus savings, and offers on staples ----

# What a receipt discount was for; see bonnetje.insights.savings.
type DiscountKind = Literal["bonus", "bonus_box", "premium", "receipt", "other"]


class SavingsKind(BaseModel):
    """What one kind of discount saved: saved_cents is positive, count is how many discounts."""

    kind: DiscountKind
    saved_cents: int
    count: int


class SavingsTotals(BaseModel):
    """What discounts saved on some days, and what the receipts of those days cost.

    period_from and period_to are inclusive Amsterdam days. kinds holds every kind, always in
    the same order; saved_cents is their sum.
    """

    period_from: date
    period_to: date
    saved_cents: int
    spent_cents: int
    kinds: list[SavingsKind]


class SavingsProduct(BaseModel):
    """A product by its share of the Bonus and Bonus Box discounts.

    webshop_id is None when the product is not known. times counts the lines that got a share.
    """

    webshop_id: int | None
    hq_id: int
    title: str
    image_url: str | None
    saved_cents: int
    times: int


class Savings(SavingsTotals):
    """What discounts saved in a period, the products that saved most, and a year earlier.

    previous_year covers the same days a year earlier.
    """

    products: list[SavingsProduct]
    previous_year: SavingsTotals


# "bonus" is an offer for everyone; "premium" and "personal" are the viewer's own.
type StapleOfferKind = Literal["bonus", "premium", "personal"]


class StapleOffer(BaseModel):
    """A current offer on a product the scope buys regularly.

    label is AH's offer text, such as "25% korting" or "2 voor 2.99", and offer_title the
    name of the offer, such as "Alle Hertog Jan multipacks". mechanism is AH's kind of offer,
    such as "PERCENTAGE" or "X_FOR_Y". share is the part of the price it takes off, when it
    can be told. was_cents is the regular price and now_cents the price with the offer;
    multi-buy offers do not lower it. seen_at is when AH showed the offer; AH sends no end
    date. days_bought counts the days the product was bought on in the last year.
    """

    webshop_id: int
    title: str
    image_url: str | None
    sales_unit_size: str | None
    kind: StapleOfferKind
    label: str | None
    offer_title: str | None
    mechanism: str | None
    share: float | None
    was_cents: int | None
    now_cents: int | None
    seen_at: datetime
    days_bought: int


class StapleOffers(BaseModel):
    """Current offers on staples, biggest first; total counts them all, staples the staples."""

    items: list[StapleOffer]
    total: int
    staples: int


class CatalogueFailure(BaseModel):
    """A page of a category that AH refused even in smaller pieces."""

    category: int
    page: int
    error: str


class CatalogueCrawlStatus(BaseModel):
    """A crawl of AH's range: its progress, and the pages AH refused (failed)."""

    started_at: datetime
    finished_at: datetime | None
    requests: int
    products: int
    categories_left: int
    last_run_at: datetime | None
    last_error: str | None
    failed: list[CatalogueFailure]


class CatalogueStatus(BaseModel):
    """The catalogue of AH's range: products found by the last crawl, and the latest crawl."""

    enabled: bool
    products: int
    gone: int
    crawl: CatalogueCrawlStatus | None


class NotificationSettings(BaseModel):
    """Which events a user wants to hear about, and when the summaries go out.

    weekly_weekday is 0 for Monday up to 6 for Sunday; summary_hour is the hour of day, 0 to
    23, in Europe/Amsterdam. The monthly summary goes out on the 1st at summary_hour.
    """

    notify_relink: bool
    notify_sync_failing: bool
    weekly_enabled: bool
    monthly_enabled: bool
    weekly_weekday: Annotated[int, Field(ge=0, le=6)]
    summary_hour: Annotated[int, Field(ge=0, le=23)]


class NotificationTarget(BaseModel):
    """An Apprise URL of the user. Only its kind (the scheme, like ntfy) is shown.

    test_pending is true from a test request until the worker has sent it; tested_at and
    test_ok then tell how the last test went.
    """

    id: UUID
    kind: str
    created_at: datetime
    test_pending: bool
    tested_at: datetime | None
    test_ok: bool | None


class Notifications(BaseModel):
    """The user's notification targets and settings.

    enabled is false when the instance has notifications switched off, in which case nothing
    is sent.
    """

    enabled: bool
    targets: list[NotificationTarget]
    settings: NotificationSettings


class NotificationTargetCreate(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class AccountDelete(BaseModel):
    """The confirmation a user types to delete their account."""

    confirm: str


# ---- the user's own overview ----

MAX_OVERVIEW_WIDGETS = 50
WidgetId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,39}$")]


class OverviewWidget(BaseModel):
    """One widget of the overview and whether it is shown."""

    id: WidgetId
    visible: bool


class OverviewLayout(BaseModel):
    """The widgets of a user's overview, in the order they are shown.

    The app knows which widgets exist: it ignores ids it does not know and adds the widgets
    missing here, so a layout saved before a widget was added or removed still works.
    """

    version: Literal[1]
    widgets: list[OverviewWidget] = Field(max_length=MAX_OVERVIEW_WIDGETS)

    @model_validator(mode="after")
    def _distinct_ids(self) -> Self:
        ids = [widget.id for widget in self.widgets]
        if len(set(ids)) != len(ids):
            raise ValueError("each widget may appear only once")
        return self


ProductDetail.model_rebuild()
