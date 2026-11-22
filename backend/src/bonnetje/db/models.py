"""ORM models. Money is integer cents; times are timestamptz."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import DateTime

TZ = DateTime(timezone=True)
# JSON columns where Python None means SQL null, not the JSON value null.
NULLABLE_JSONB = JSONB(none_as_null=True)
NOW = func.now()
NEW_UUID = text("gen_random_uuid()")


class Base(DeclarativeBase):
    """Declarative base for all tables."""


def _user_fk() -> Mapped[UUID]:
    return mapped_column(PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), nullable=False)


class AppUser(Base):
    """A user. Local accounts have a username; OIDC users have an issuer and subject.

    username_normalized and email_normalized hold the names in the form logins compare (see
    bonnetje.login_names); usernames and local emails are unique in that form.
    email_verified is the OIDC provider's claim, or for a local account whether an admin
    entered the email.

    The app role can only read users (its own row and its household members) and changes
    them through SECURITY DEFINER functions.
    """

    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("oidc_issuer", "oidc_subject"),
        CheckConstraint(
            "(oidc_issuer is null) = (oidc_subject is null)", name="app_user_oidc_both_or_none"
        ),
        CheckConstraint(
            "username is null or (strpos(username, '@') = 0 and length(username) between 1 and 64)",
            name="app_user_username_shape",
        ),
        CheckConstraint(
            "(username is null) = (username_normalized is null)",
            name="app_user_username_normalized",
        ),
        Index("app_user_username_key", "username_normalized", unique=True),
        Index(
            "app_user_local_email_key",
            "email_normalized",
            unique=True,
            postgresql_where=text("username is not null"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID, primary_key=True, server_default=NEW_UUID)
    oidc_issuer: Mapped[str | None] = mapped_column(Text)
    oidc_subject: Mapped[str | None] = mapped_column(Text)
    username: Mapped[str | None] = mapped_column(Text)
    username_normalized: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    email_normalized: Mapped[str | None] = mapped_column(Text)
    email_verified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    display_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    disabled_at: Mapped[datetime | None] = mapped_column(TZ)
    last_login_at: Mapped[datetime | None] = mapped_column(TZ)


class UserCredential(Base):
    """The argon2id password hash of a local account. Only definer functions read it."""

    __tablename__ = "user_credential"

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    password_hash: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class AuthToken(Base):
    """A single-use link: an invite to register, or a password reset for one user.

    Only the token's sha256 is stored. Only definer functions read it.
    """

    __tablename__ = "auth_token"
    __table_args__ = (
        CheckConstraint("kind in ('invite', 'reset')", name="auth_token_kind"),
        CheckConstraint(
            "(kind = 'reset') = (user_id is not null)", name="auth_token_reset_has_user"
        ),
    )

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="set null")
    )
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    expires_at: Mapped[datetime] = mapped_column(TZ)
    used_at: Mapped[datetime | None] = mapped_column(TZ)
    used_by: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="set null")
    )


class InstanceSetting(Base):
    """The single row of instance-wide settings.

    setup_token_hash is the sha256 of the token that creates the first admin; the app role
    cannot read it.

    The columns from sync_hour to auth_local are the settings saved on the Admin page, named
    as in bonnetje.config. Null means not saved on the Admin page, so the env variable or the
    built-in default applies. Only bonnetje_admin_set_app_settings changes them.
    """

    __tablename__ = "instance_setting"
    __table_args__ = (
        CheckConstraint("id", name="instance_setting_one_row"),
        CheckConstraint("sync_hour between 0 and 23", name="instance_setting_sync_hour"),
        CheckConstraint(
            "notifications_max_targets >= 0", name="instance_setting_notifications_max_targets"
        ),
        CheckConstraint(
            "catalogue_interval_days >= 1", name="instance_setting_catalogue_interval_days"
        ),
        CheckConstraint(
            "catalogue_requests_per_day between 1 and 1000",
            name="instance_setting_catalogue_requests_per_day",
        ),
        CheckConstraint(
            "similar_requests_per_day between 1 and 500",
            name="instance_setting_similar_requests_per_day",
        ),
        CheckConstraint(
            "assortment_requests_per_day between 0 and 2000",
            name="instance_setting_assortment_requests_per_day",
        ),
        CheckConstraint("session_days between 1 and 365", name="instance_setting_session_days"),
    )

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    registration_open: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    setup_token_hash: Mapped[str | None] = mapped_column(Text)
    sync_hour: Mapped[int | None] = mapped_column(Integer)
    notifications_enabled: Mapped[bool | None] = mapped_column(Boolean)
    notifications_allow_private: Mapped[bool | None] = mapped_column(Boolean)
    notifications_max_targets: Mapped[int | None] = mapped_column(Integer)
    catalogue_enabled: Mapped[bool | None] = mapped_column(Boolean)
    catalogue_interval_days: Mapped[int | None] = mapped_column(Integer)
    catalogue_requests_per_day: Mapped[int | None] = mapped_column(Integer)
    similar_requests_per_day: Mapped[int | None] = mapped_column(Integer)
    assortment_requests_per_day: Mapped[int | None] = mapped_column(Integer)
    session_days: Mapped[int | None] = mapped_column(Integer)
    auth_local: Mapped[bool | None] = mapped_column(Boolean)


class LoginThrottle(Base):
    """Login attempts for one key (an account, an unknown name or a client address).

    locked_until is set only for account and name keys.
    """

    __tablename__ = "login_throttle"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    failures: Mapped[int] = mapped_column(Integer)
    last_failure_at: Mapped[datetime] = mapped_column(TZ)
    locked_until: Mapped[datetime | None] = mapped_column(TZ)


class WebSession(Base):
    __tablename__ = "web_session"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    expires_at: Mapped[datetime] = mapped_column(TZ)


class AhAccount(Base):
    __tablename__ = "ah_account"
    __table_args__ = (
        CheckConstraint("status in ('ok','needs_relink')"),
        CheckConstraint(
            "(device_model is null) = (device_os is null)", name="ah_account_device_both_or_none"
        ),
        CheckConstraint("platform in ('ios', 'android')", name="ah_account_platform"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None] = mapped_column(TZ)
    member_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="ok")
    last_sync_at: Mapped[datetime | None] = mapped_column(TZ)
    last_sync_error: Mapped[str | None] = mapped_column(Text)
    last_sync_warning: Mapped[str | None] = mapped_column(Text)
    # The Albert Heijn app this account was linked with: ios or android.
    platform: Mapped[str] = mapped_column(Text, server_default="ios")
    # The phone this account presents itself as, like iPhone16,1 and 26.1, or Google Pixel 9
    # and 16. Both are null until one is assigned.
    device_model: Mapped[str | None] = mapped_column(Text)
    device_os: Mapped[str | None] = mapped_column(Text)
    # The app installation id the account sends, new on every link. Null until assigned.
    installation_id: Mapped[str | None] = mapped_column(Text)
    # The last failed token refresh: when, and what happened, without tokens (see
    # bonnetje.sync.tokens). Kept after later refreshes and links.
    refresh_failed_at: Mapped[datetime | None] = mapped_column(TZ)
    refresh_failure: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class AhAnonymousSession(Base):
    """The single row holding the anonymous AH session the catalogue crawl uses.

    It belongs to no user. The tokens are encrypted like those of an AhAccount; the device
    profile and installation id stay the same for as long as the row lives.
    """

    __tablename__ = "ah_anonymous_session"
    __table_args__ = (
        CheckConstraint("id", name="ah_anonymous_session_one_row"),
        CheckConstraint("platform in ('ios', 'android')", name="ah_anonymous_session_platform"),
    )

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None] = mapped_column(TZ)
    platform: Mapped[str] = mapped_column(Text)
    device_model: Mapped[str] = mapped_column(Text)
    device_os: Mapped[str] = mapped_column(Text)
    installation_id: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    renewed_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class Receipt(Base):
    __tablename__ = "receipt"
    __table_args__ = (
        UniqueConstraint("user_id", "ah_receipt_id"),
        UniqueConstraint("id", "user_id", name="receipt_id_user_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    ah_receipt_id: Mapped[str] = mapped_column(Text)
    purchased_at: Mapped[datetime] = mapped_column(TZ)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    discount_total_cents: Mapped[int] = mapped_column(BigInteger, server_default="0")
    store: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ah_format: Mapped[str | None] = mapped_column(Text)
    parsed_with: Mapped[str | None] = mapped_column(Text)
    reconcile_diff_cents: Mapped[int] = mapped_column(BigInteger, server_default="0")
    stamps_cents: Mapped[int] = mapped_column(BigInteger, server_default="0")
    # The receipt.gql.2 details; null for receipts stored in an older format.
    store_type: Mapped[str | None] = mapped_column(Text)
    ah_discount_total_cents: Mapped[int | None] = mapped_column(BigInteger)
    change_cents: Mapped[int | None] = mapped_column(BigInteger)
    vat_cents: Mapped[int | None] = mapped_column(BigInteger)
    # VAT per rate, payments (method and amount), loyalty points earned, stamps bought.
    extras: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    # Set by the owner: the statistics leave the receipt out (see bonnetje.lines).
    excluded: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class ReceiptTag(Base):
    """A free-text tag the owner put on one of their receipts.

    A tag is trimmed, 1 to 40 characters, and appears once per receipt regardless of case.
    """

    __tablename__ = "receipt_tag"
    __table_args__ = (
        ForeignKeyConstraint(
            ["receipt_id", "user_id"],
            ["receipt.id", "receipt.user_id"],
            ondelete="cascade",
            name="receipt_tag_receipt_owner_fkey",
        ),
        CheckConstraint(
            "tag = btrim(tag) and char_length(tag) between 1 and 40", name="receipt_tag_shape"
        ),
        Index("receipt_tag_once", "receipt_id", func.lower(text("tag")), unique=True),
        Index("receipt_tag_user", "user_id", "tag"),
    )

    receipt_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    tag: Mapped[str] = mapped_column(Text, primary_key=True)


class AhUnparsed(Base):
    __tablename__ = "ah_unparsed"
    __table_args__ = (CheckConstraint("kind in ('receipt','product')"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    kind: Mapped[str] = mapped_column(Text)
    ah_id: Mapped[str] = mapped_column(Text)
    ah_format: Mapped[str | None] = mapped_column(Text)
    parsed_with: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    field_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    resolved_at: Mapped[datetime | None] = mapped_column(TZ)


class ReceiptLine(Base):
    __tablename__ = "receipt_line"
    __table_args__ = (
        Index("receipt_line_user_hq", "user_id", "hq_id"),
        Index("receipt_line_receipt", "receipt_id"),
        ForeignKeyConstraint(
            ["receipt_id", "user_id"],
            ["receipt.id", "receipt.user_id"],
            ondelete="cascade",
            name="receipt_line_receipt_owner_fkey",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    receipt_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[UUID] = _user_fk()
    line_no: Mapped[int] = mapped_column(Integer)
    hq_id: Mapped[int | None] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(Text)
    quantity: Mapped[float] = mapped_column(Double)
    weight_amount: Mapped[float | None] = mapped_column(Double)
    weight_unit: Mapped[str | None] = mapped_column(Text)
    unit_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    deposit_cents: Mapped[int] = mapped_column(BigInteger, server_default="0")
    discount_flag: Mapped[str | None] = mapped_column(Text)
    discount_share_cents: Mapped[int] = mapped_column(BigInteger, server_default="0")


class ReceiptDiscount(Base):
    __tablename__ = "receipt_discount"
    __table_args__ = (
        ForeignKeyConstraint(
            ["receipt_id", "user_id"],
            ["receipt.id", "receipt.user_id"],
            ondelete="cascade",
            name="receipt_discount_receipt_owner_fkey",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    receipt_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[UUID] = _user_fk()
    type: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    amount_cents: Mapped[int] = mapped_column(BigInteger)


class CategoryGroup(Base):
    __tablename__ = "category_group"
    __table_args__ = (UniqueConstraint("id", "user_id", name="category_group_id_user_key"),)

    id: Mapped[UUID] = mapped_column(PG_UUID, primary_key=True, server_default=NEW_UUID)
    user_id: Mapped[UUID] = _user_fk()
    name: Mapped[str] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(Text)


class CategoryGroupMember(Base):
    __tablename__ = "category_group_member"
    __table_args__ = (
        UniqueConstraint("user_id", "taxonomy_id"),
        ForeignKeyConstraint(
            ["group_id", "user_id"],
            ["category_group.id", "category_group.user_id"],
            ondelete="cascade",
            name="category_group_member_group_owner_fkey",
        ),
    )

    group_id: Mapped[UUID] = mapped_column(PG_UUID, primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    taxonomy_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class LineOverride(Base):
    __tablename__ = "line_override"
    __table_args__ = (
        CheckConstraint(
            "(category_group_id is not null) <> (taxonomy_id is not null)",
            name="line_override_one_target",
        ),
        ForeignKeyConstraint(
            ["category_group_id", "user_id"],
            ["category_group.id", "category_group.user_id"],
            ondelete="cascade",
            name="line_override_group_owner_fkey",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    hq_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    category_group_id: Mapped[UUID | None] = mapped_column(PG_UUID)
    taxonomy_id: Mapped[int | None] = mapped_column(BigInteger)


class Household(Base):
    __tablename__ = "household"

    id: Mapped[UUID] = mapped_column(PG_UUID, primary_key=True, server_default=NEW_UUID)
    name: Mapped[str] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class HouseholdMember(Base):
    __tablename__ = "household_member"
    __table_args__ = (CheckConstraint("role in ('owner','member')"),)

    household_id: Mapped[UUID] = mapped_column(
        ForeignKey("household.id", ondelete="cascade"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text)
    joined_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class HouseholdInvite(Base):
    __tablename__ = "household_invite"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    household_id: Mapped[UUID] = mapped_column(ForeignKey("household.id", ondelete="cascade"))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("app_user.id", ondelete="cascade"))
    expires_at: Mapped[datetime] = mapped_column(TZ)
    used_by: Mapped[UUID | None] = mapped_column(ForeignKey("app_user.id", ondelete="set null"))
    used_at: Mapped[datetime | None] = mapped_column(TZ)


class Budget(Base):
    """A monthly budget of a user (personal) or a household (shared by its members).

    category_key is null for the total, else "ah:<taxonomy id>" or "group:<uuid>".
    """

    __tablename__ = "budget"
    __table_args__ = (
        CheckConstraint("(user_id is null) <> (household_id is null)", name="budget_one_owner"),
        CheckConstraint("amount_cents > 0", name="budget_amount_positive"),
        UniqueConstraint(
            "user_id",
            "household_id",
            "category_key",
            name="budget_one_per_key",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade")
    )
    household_id: Mapped[UUID | None] = mapped_column(
        PG_UUID, ForeignKey("household.id", ondelete="cascade")
    )
    category_key: Mapped[str | None] = mapped_column(Text)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class NotificationTarget(Base):
    """One Apprise URL of a user, stored encrypted because it holds tokens.

    kind is the URL's scheme. test_requested_at asks the worker to send a test message; the
    worker records the outcome in tested_at and test_ok.
    """

    __tablename__ = "notification_target"

    id: Mapped[UUID] = mapped_column(PG_UUID, primary_key=True, server_default=NEW_UUID)
    user_id: Mapped[UUID] = _user_fk()
    url_enc: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    test_requested_at: Mapped[datetime | None] = mapped_column(TZ)
    tested_at: Mapped[datetime | None] = mapped_column(TZ)
    test_ok: Mapped[bool | None] = mapped_column(Boolean)


class NotificationSetting(Base):
    """A user's notification choices and what was already sent.

    weekly_weekday runs from 0 (Monday) to 6 and summary_hour from 0 to 23, in Amsterdam time.
    relink_notified_at and failing_notified_at are set while the user was told of a problem
    that still lasts. weekly_sent_at and monthly_sent_at are the last summaries sent.
    """

    __tablename__ = "notification_setting"

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    notify_relink: Mapped[bool] = mapped_column(Boolean, server_default="true")
    notify_sync_failing: Mapped[bool] = mapped_column(Boolean, server_default="true")
    weekly_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    monthly_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    weekly_weekday: Mapped[int] = mapped_column(Integer, server_default="0")
    summary_hour: Mapped[int] = mapped_column(Integer, server_default="8")
    relink_notified_at: Mapped[datetime | None] = mapped_column(TZ)
    failing_notified_at: Mapped[datetime | None] = mapped_column(TZ)
    weekly_sent_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    monthly_sent_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class SyncJob(Base):
    __tablename__ = "sync_job"
    __table_args__ = (
        CheckConstraint("state in ('queued','running','done','failed')"),
        Index(
            "sync_job_one_active",
            "user_id",
            unique=True,
            postgresql_where=text("state in ('queued','running')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[UUID] = _user_fk()
    state: Mapped[str] = mapped_column(Text, server_default="queued")
    done: Mapped[int] = mapped_column(Integer, server_default="0")
    total: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    started_at: Mapped[datetime | None] = mapped_column(TZ)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)


class Product(Base):
    __tablename__ = "product"

    webshop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    hq_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    title: Mapped[str] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(Text)
    sales_unit_size: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ah_format: Mapped[str | None] = mapped_column(Text)
    parsed_with: Mapped[str | None] = mapped_column(Text)
    # Prices that are the same for everyone, from the last fetch; see ProductPrice.
    was_cents: Mapped[int | None] = mapped_column(BigInteger)
    now_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_unit: Mapped[str | None] = mapped_column(Text)
    offer: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    gtin: Mapped[str | None] = mapped_column(Text)
    nutri_score: Mapped[str | None] = mapped_column(Text)
    orderable: Mapped[bool | None] = mapped_column(Boolean)
    availability_label: Mapped[str | None] = mapped_column(Text)
    private_label: Mapped[bool | None] = mapped_column(Boolean)


class ProductPrice(Base):
    """A product's prices as seen at one fetch, the same for everyone.

    was_cents is the regular shelf price and unit_price_cents the regular price per
    unit_price_unit ("KG" or "LT"). now_cents and offer are the price and offer for everyone;
    a member's own offer is in PersonalPrice instead.
    """

    __tablename__ = "product_price"

    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    observed_at: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    was_cents: Mapped[int | None] = mapped_column(BigInteger)
    now_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_unit: Mapped[str | None] = mapped_column(Text)
    offer: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class PersonalPrice(Base):
    """A member's own offer on a product (Bonus Premium), as seen at one fetch.

    raw holds the priceV2 and price objects AH sent to that member.
    """

    __tablename__ = "personal_price"
    __table_args__ = (Index("personal_price_product", "webshop_id"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    observed_at: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    now_cents: Mapped[int | None] = mapped_column(BigInteger)
    offer: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class PersonalCheck(Base):
    """When a user last fetched a product with their own account.

    A fetch by another user does not show this user's own offers, so the staples refresh
    judges what is due for each user from this table.
    """

    __tablename__ = "personal_check"
    __table_args__ = (Index("personal_check_product", "webshop_id"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    checked_at: Mapped[datetime] = mapped_column(TZ)


class ProductSize(Base):
    """A product's sales unit size from valid_from up to valid_to (null: still valid)."""

    __tablename__ = "product_size"
    __table_args__ = (
        CheckConstraint("valid_to > valid_from", name="product_size_valid_range"),
        Index(
            "product_size_one_open",
            "webshop_id",
            unique=True,
            postgresql_where=text("valid_to is null"),
        ),
    )

    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    sales_unit_size: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    valid_to: Mapped[datetime | None] = mapped_column(TZ)


class Taxonomy(Base):
    __tablename__ = "taxonomy"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    parent_id: Mapped[int | None] = mapped_column(BigInteger)


class ProductTaxonomy(Base):
    __tablename__ = "product_taxonomy"

    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    taxonomy_id: Mapped[int] = mapped_column(ForeignKey("taxonomy.id"))


class HqProduct(Base):
    __tablename__ = "hq_product"

    hq_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    webshop_id: Mapped[int | None] = mapped_column(BigInteger)
    resolved_at: Mapped[datetime | None] = mapped_column(TZ)


class ProductEstimate(Base):
    """The category of a similar product, for a product AH gives no category.

    taxonomy_id is None when the last search, at searched_at, found no similar product.
    source_webshop_id and source_title name the product the category was taken from; score
    is how similar its title is, from 0 to 1. Without an estimate, the suggested_ columns may
    hold a looser match in the same way, which is only offered to the user as a choice.
    """

    __tablename__ = "product_estimate"

    webshop_id: Mapped[int] = mapped_column(
        ForeignKey("product.webshop_id", ondelete="cascade"), primary_key=True
    )
    searched_at: Mapped[datetime] = mapped_column(TZ)
    taxonomy_id: Mapped[int | None] = mapped_column(ForeignKey("taxonomy.id"))
    source_webshop_id: Mapped[int | None] = mapped_column(BigInteger)
    source_title: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Double)
    suggested_taxonomy_id: Mapped[int | None] = mapped_column(ForeignKey("taxonomy.id"))
    suggested_webshop_id: Mapped[int | None] = mapped_column(BigInteger)
    suggested_title: Mapped[str | None] = mapped_column(Text)
    suggested_score: Mapped[float | None] = mapped_column(Double)


class CatalogueProduct(Base):
    """A product of AH's range, as the catalogue crawl last found it.

    Only data that is the same for every member is kept: shelf_cents is the regular shelf
    price of one sales unit and unit_price_cents the regular price per unit_price_unit ("kg"
    or "l"). taxonomy_id is the lowest AH category. gone_at is set when two finished crawls
    in a row did not find the product, and cleared when a crawl finds it again.
    """

    __tablename__ = "catalogue_product"
    __table_args__ = (
        CheckConstraint("unit_price_unit in ('kg', 'l')", name="catalogue_product_unit_price_unit"),
        CheckConstraint(
            "nutri_score in ('A', 'B', 'C', 'D', 'E')", name="catalogue_product_nutri_score"
        ),
        Index("catalogue_product_taxonomy", "taxonomy_id"),
        Index("catalogue_product_hq", "hq_id"),
    )

    webshop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    hq_id: Mapped[int | None] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(Text)
    sales_unit_size: Mapped[str | None] = mapped_column(Text)
    shelf_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    unit_price_unit: Mapped[str | None] = mapped_column(Text)
    nutri_score: Mapped[str | None] = mapped_column(Text)
    taxonomy_id: Mapped[int | None] = mapped_column(ForeignKey("taxonomy.id"))
    image_url: Mapped[str | None] = mapped_column(Text)
    orderable: Mapped[bool | None] = mapped_column(Boolean)
    availability_label: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)
    last_seen_at: Mapped[datetime] = mapped_column(TZ)
    gone_at: Mapped[datetime | None] = mapped_column(TZ)


class CatalogueCrawl(Base):
    """One crawl of AH's range.

    todo lists the AH categories still to crawl, the first being the one in progress, and
    next_page is its next result page. The first entry is an object instead of an id while its
    category is paged so that it can be split, or read by searches (see
    bonnetje.sync.catalogue); during the searches next_page is the next page of the current
    search. finished_at is null while the crawl is open; at most one crawl is open. failed
    lists the pages AH refused even in smaller pieces and the categories searches could not
    read in full, as objects with category, page and error; the products of those categories
    are not marked gone.
    stalls counts the slices in a row that stopped on an error at the same page.
    """

    __tablename__ = "catalogue_crawl"
    __table_args__ = (
        Index(
            "catalogue_crawl_one_open",
            text("(finished_at is null)"),
            unique=True,
            postgresql_where=text("finished_at is null"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(TZ)
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
    todo: Mapped[list[int | dict[str, Any]]] = mapped_column(JSONB)
    next_page: Mapped[int] = mapped_column(Integer, server_default="0")
    requests: Mapped[int] = mapped_column(Integer, server_default="0")
    products: Mapped[int] = mapped_column(Integer, server_default="0")
    last_run_at: Mapped[datetime | None] = mapped_column(TZ)
    last_error: Mapped[str | None] = mapped_column(Text)
    failed: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    stalls: Mapped[int] = mapped_column(Integer, server_default="0")


class HiddenAlternative(Base):
    """A suggestion a user hid: alternative_webshop_id as an alternative for webshop_id."""

    __tablename__ = "hidden_alternative"
    __table_args__ = (
        CheckConstraint("webshop_id <> alternative_webshop_id", name="hidden_alternative_other"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    webshop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    alternative_webshop_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    hidden_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class OverviewLayout(Base):
    """A user's own overview: the widgets in order, each shown or hidden.

    layout is {"version": 1, "widgets": [{"id": ..., "visible": ...}, ...]}.
    """

    __tablename__ = "overview_layout"
    __table_args__ = (
        CheckConstraint("jsonb_typeof(layout) = 'object'", name="overview_layout_object"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    layout: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class AhSimilar(Base):
    """AH's similar products for a product, most similar first, shared by everyone.

    wanted_at is when the alternatives last needed the list; fetched_at is when it was last
    read from AH, null before the first time.
    """

    __tablename__ = "ah_similar"
    __table_args__ = (Index("ah_similar_due", text("fetched_at nulls first")),)

    webshop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    similar_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    wanted_at: Mapped[datetime] = mapped_column(TZ)
    fetched_at: Mapped[datetime | None] = mapped_column(TZ)


class AhStore(Base):
    """An AH store as AH lists it, shared by everyone.

    fetched_at is when AH last showed it, in a store search or as a store's own details.
    """

    __tablename__ = "ah_store"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str | None] = mapped_column(Text)
    store_type: Mapped[str | None] = mapped_column(Text)
    street: Mapped[str | None] = mapped_column(Text)
    house_number: Mapped[str | None] = mapped_column(Text)
    house_number_extra: Mapped[str | None] = mapped_column(Text)
    postal_code: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(TZ)


class UserStore(Base):
    """The store a user chose as their own; row-level security keeps it to that user."""

    __tablename__ = "user_store"
    __table_args__ = (Index("user_store_store", "store_id"),)

    user_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("app_user.id", ondelete="cascade"), primary_key=True
    )
    store_id: Mapped[int] = mapped_column(ForeignKey("ah_store.id"))
    chosen_at: Mapped[datetime] = mapped_column(TZ, server_default=NOW)


class StoreAssortment(Base):
    """Whether a store carries a product, as AH last said, shared by everyone.

    status is IN_ASSORTMENT or NOT_IN_ASSORTMENT, or None when AH did not say; checked_at is
    when it was last asked.
    """

    __tablename__ = "store_assortment"
    __table_args__ = (
        CheckConstraint(
            "status in ('IN_ASSORTMENT', 'NOT_IN_ASSORTMENT')", name="store_assortment_status"
        ),
    )

    store_id: Mapped[int] = mapped_column(
        ForeignKey("ah_store.id", ondelete="cascade"), primary_key=True
    )
    webshop_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    status: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(TZ)


class HqSuggestion(Base):
    """A suggested category for a receipt product AH cannot resolve, found by its receipt text.

    query is the receipt text searched for. The other columns are as in ProductEstimate.
    """

    __tablename__ = "hq_suggestion"

    hq_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    query: Mapped[str] = mapped_column(Text)
    searched_at: Mapped[datetime] = mapped_column(TZ)
    taxonomy_id: Mapped[int | None] = mapped_column(ForeignKey("taxonomy.id"))
    source_webshop_id: Mapped[int | None] = mapped_column(BigInteger)
    source_title: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Double)
