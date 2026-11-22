"""Thresholds for the spending findings.

The robust z-score of a value is (x - median) / max(1.4826 * MAD, floor), where the floor
is a share of the median stated per rule. Amounts are in cents. docs/anomalies.md explains
each rule in plain words.
"""

from bonnetje.periods import PeriodKind

# Ranking: findings shown per period, the "spent more than usual" finding first.
MAX_FINDINGS: dict[PeriodKind, int] = {"week": 3, "month": 5, "year": 5}

# History periods for spend_up and category_spike: those before the period that start on
# or after the first purchase.
HISTORY_PERIODS = 12  # weeks or months
YEAR_HISTORY_PERIODS = 5
MIN_HISTORY_PERIODS: dict[PeriodKind, int] = {"week": 6, "month": 4, "year": 2}

# spend_up: the period's total against the median total of the history periods.
SPEND_MIN_RATIO: dict[PeriodKind, float] = {"week": 1.5, "month": 1.25, "year": 1.25}
SPEND_MIN_CENTS: dict[PeriodKind, int] = {"week": 5000, "month": 6000, "year": 6000}
SPEND_ROBUST_Z = 2.5
SPEND_MAD_FLOOR = 0.05  # share of the usual total
DRIVER_MIN_SHARE = 0.15  # share of the extra a group needs to be named
DRIVER_MAX = 2
LAST_YEAR_SAME_RATIO = 1.10  # total / same month last year, at most, for "about the same"

# category_spike, months only: a group's spend against its median in the history months.
SPIKE_MIN_RATIO = 1.5
SPIKE_MIN_CENTS = 2000
SPIKE_MIN_SHARE = 0.04  # share of the usual monthly total; the larger minimum applies
SPIKE_ROBUST_Z = 3.0
SPIKE_MAD_FLOOR = 0.10  # share of the group's usual spend
SPIKE_MAD_FLOOR_CENTS = 200
SPIKE_LAST_YEAR_RATIO = 1.2  # skipped when current / same month last year is at most this
SPIKE_TOP_PRODUCT_SHARE = 0.4  # share of the extra one product needs to be named
SPIKE_TAG_SHARE = 0.5  # share of the extra one tagged receipt needs for its tag to be named

# price_rise: the latest shelf price in the period against earlier purchases.
PRICE_MIN_POINTS = 3  # earlier purchases, on as many different days
PRICE_HISTORY_DAYS = 365  # days before the period the earlier purchases come from
PRICE_RECENT_DAYS = 120  # the latest earlier purchase is at most this many days old
PRICE_BASE_DAYS = 180  # earlier purchases in these days set the usual price
PRICE_BASE_FALLBACK = 3  # latest earlier purchases used when none are that recent
PRICE_MIN_RATIO = 1.10
PRICE_MIN_CENTS_ITEM = 10
PRICE_MIN_CENTS_UNIT = 20  # per kg or litre
PRICE_SEASON_DAYS = 30  # days around the same date last year
PRICE_SEASON_RATIO = 1.05  # a price last season at least now / this is seasonal
PRICE_MIN_YEARLY_CENTS = 500

# switched and staple_lapsed: a steady staple that became overdue.
STAPLE_MIN_SPAN_DAYS = 120  # first bought at least this long before the last purchase
STAPLE_WINDOW_DAYS = 180
STAPLE_MIN_DAYS = 6  # purchase days in the window
STAPLE_MAX_GAP_DAYS = 21  # median days between purchases, at most
LAPSE_GAP_MULT = 3
LAPSE_MAD_K = 5
LAPSE_MIN_DAYS = 42
LAPSE_MAX_DAYS = 84
SEASON_DAYS = 30  # days around the due day last year, for a seasonal pause
SWITCH_LOOKBACK_DAYS = 30  # a substitute counts from this many days before the last purchase
SWITCH_MIN_DAYS = 2  # purchase days of the substitute
SWITCH_MIN_MONTHLY_CENTS = 100
SWITCH_REPEAT_DAYS = 90

# new_regular
NEW_MIN_DAYS = 4
NEW_WINDOW_DAYS = 56
NEW_LOOKBACK_DAYS = 400
NEW_MIN_CENTS = 800

# Shopping habits (bonnetje.insights.habits). Amounts are trip totals in cents.
HABIT_WINDOW_DAYS = 365  # the habits look back this many days, up to the day asked for
HABIT_TRIP_MINUTES = 60  # receipts less than this far apart are one trip
HABIT_BIG_SHOP_PERCENTILE = 0.8  # a big shop is at least this percentile of the trip totals
HABIT_BIG_SHOP_FLOOR_CENTS = 2500  # but never less than this
HABIT_BIG_SHOP_MIN_TRIPS = 50  # trips in the window needed to tell which are big shops
HABIT_SMALL_TRIP_PERCENTILE = 0.3  # a small trip is below this percentile of the trip totals
HABIT_SMALL_TRIP_CENTS = 1500  # but never above this
HABIT_SMALL_MIN_TRIPS = 20  # trips in the window needed to tell which are small
HABIT_FOLLOW_UP_HOURS = 36  # a trip that is not a big shop this soon after one follows it up
HABIT_MIN_BIG_SHOPS = 10  # big shops needed before follow-ups or a big-shop day are shown
HABIT_FOLLOW_UP_MIN_TRIPS = 3  # follow-up trips an item needs to be named
HABIT_FOLLOW_UP_ITEMS = 3
HABIT_BIG_DAY_MIN_SHARE = 0.3  # share of the big shops the usual day needs to be named
HABIT_STAPLE_MIN_TRIPS = 15
HABIT_STAPLE_MIN_SMALL_TRIPS = 3  # small or follow-up trips a staple needs
HABIT_STAPLE_MIN_SINGLE = 0.8  # share of its trips a staple is bought one at a time
HABIT_STAPLES = 5
HABIT_RHYTHM_WEEKS = 13  # trips per week: these last weeks against the same weeks a year earlier
HABIT_RHYTHM_MIN_WEEKS = 12  # weeks of receipts needed before the rhythm is shown

# Days of lines loaded before the period. It covers the new-regular look-back plus its
# window (456), and the year plus season of the paused-last-year check for a lapse due up
# to SWITCH_REPEAT_DAYS before the period (485), which the switch repeat check looks at.
LINES_HISTORY_DAYS = 485
