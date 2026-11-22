# Spending findings

The overview lists a few findings for the week, month or year you look at: spending that is higher than usual, or a change in what you buy. Most weeks have none, because most weeks are normal.

The kinds of finding:

| Finding | What it says |
|---|---|
| Spent more than usual | A week, month or year cost clearly more than usual. |
| Category spike | One category cost far more this month than usual. |
| Price rise | A product's price reached a level you haven't paid in the past year. |
| Switched product | You replaced a product you always bought with another one. |
| Not bought lately | You stopped buying a product you always bought. |
| New regular | You started buying something regularly. |

## How many, and in what order

- A week shows at most 3 findings, a month or a year at most 5.
- "Spent more than usual" always comes first. The rest are sorted by how much money they stand for over the period, largest first. For "Not bought lately" that is what you usually spend on the product in a period that long.
- When you look at a week, the findings for its month (the month its Thursday falls in) follow under "This month", minus the ones the week already shows.
- A year only shows "Spent more than usual" and price rises.
- Receipts you excluded from statistics are left out of every finding, as if you never bought them.

## Words used below

- **History:** the 12 weeks or months before the period. A period that started before your first receipt doesn't count, because it is only partly covered.
- **Usual:** the median (middle value) of the history.
- **Score:** how far a value is above usual, measured in spreads. The spread is 1.4826 times the median distance to the median. When the spread is very small, a minimum is used; each finding says which.
- **Period in progress:** the spending so far is compared with full earlier periods. Spending only grows, so this never fires too early.
- **Shelf price:** the regular price before Bonus, per item, or per kg or litre when the pack size is a weight or volume. Purchases on Bonus count at their shelf price. Only like is compared with like: per item with per item, per kg with per kg, per litre with per litre.

## Spent more than usual

The receipts of a week or month add up to clearly more than usual. It needs at least 6 weeks or 4 months of history. It fires when all of these hold:

| | Week | Month |
|---|---|---|
| Total, at least | 1.5 times usual | 1.25 times usual |
| Extra, at least | € 50 | € 60 |
| Score, at least (minimum spread: 5% of usual) | 2.5 | 2.5 |

A year uses the month values and compares with the full years before it: at least 2, at most 5. So it needs two full years first.

It names up to two categories that explain the extra: a category counts when it is above its own usual by at least 15% of the extra. When none is, it says the extra is spread over many categories. For a month, it also says when the total is at most 10% above the same month last year.

It doesn't look at single trips (one big shop in a normal week doesn't fire), and it doesn't report spending less than usual.

> You spent € 714,26 in March, € 203 more than a usual month (€ 511). Mostly Groente, aardappelen (+€ 58) and Huishouden (+€ 31). About the same as March 2025 (€ 709).

## Category spike

One category, as grouped on your overview, cost far more this month than usual. Months only: weekly amounts per category are too small to mean much. A month without the category counts as € 0 in the history. It fires when all of these hold:

- the category is at least 1.5 times usual;
- it is above usual by at least € 20, or by 4% of the usual monthly total if that is more;
- its score is at least 3 (minimum spread: 10% of usual or € 2, whichever is more).

It is skipped when "Spent more than usual" already names the category, or when this month is at most 1.2 times the same month last year (such as chocolate in December). Products with no category at all, not even an estimated one, are left out.

It names a product when what you spent on that product this month is at least 40% of the extra. It names a tag, such as "party", when one receipt's spend in the category is at least 50% of the extra and that receipt has a tag (the first tag is used).

> Huishouden: € 52,35 this month, usually about € 8,22. Mostly Gootsteenontstopper (€ 21,98).

## Price rise

A product's shelf price reached a level you haven't paid in the past year. A product here is one Albert Heijn product number, so a smaller pack at the same price shows up as a higher price per kg.

The price checked is the shelf price of your latest purchase in the period. It is compared with your purchases of the same product in the 365 days before. That needs at least 3 purchases on 3 different days, the latest at most 120 days before the period. The usual price is their median over the last 180 days, or of the last 3 if none are that recent.

It fires when all of these hold:

- the price is at least 1.10 times usual, and at least € 0,10 more per item or € 0,20 more per kg or litre;
- it is higher than every purchase in those 365 days, so each price level is reported once;
- it isn't seasonal: no purchase within 30 days of the same date last year cost at least the new price divided by 1.05;
- the rise, times how much you bought in those 365 days, is at least € 5 a year.

When the pack size changed (and the product isn't weighed), it names the new and old size. With less than a year of purchases, it says for example "highest in 7 months".

> Broccoli: € 2,68/kg → € 3,78/kg (+41%), highest in a year. About € 24 a year more at your usual amount.

> Chips naturel: now 200 g for € 2,49 (was 225 g), +12% per kg. About € 6 a year more.

## Switched product and not bought lately

Both start when a staple is overdue. A product here is one product title, so pack sizes and renumbered versions count as one.

A product is a staple, on the day you last bought it, when:

- you first bought it at least 120 days before;
- you bought it on at least 6 days in the 180 days up to then;
- the median gap between those days is at most 21 days.

Its limit is the largest of: 3 times the median gap, the median gap plus 5 spreads of the gaps, and 42 days. The limit must be at most 84 days, and no gap in those 180 days may already have been that long (this leaves out products that come and go). If you haven't bought it within the limit after your last purchase, it is overdue. The finding only shows in the week or month of the due day, so you see it once.

Seasonal products, such as cherries, are skipped: when your receipts cover the date a year before the due day and you didn't buy the product within 30 days of it, nothing is shown.

### Switched product

Another product in the same Albert Heijn category (the most specific one) took the staple's place if you bought it on at least 2 days, between 30 days before your last purchase of the staple and the due day. If several did, the one bought on the most days after that last purchase counts.

The prices compared are the old product's median shelf price over its last 180 days and the new product's since 30 days before your last purchase of the old one, per kg or litre when both have one, per item when neither does. A loose item and a pack can't be compared; then the old product shows as not bought lately. The change per month is the price difference times how much of the old product you bought per 30 days.

It shows when the change is at least € 1 a month, cheaper or dearer. When the new product already replaced another staple in the 90 days before, nothing is shown, so three flavours that all moved to one product show once.

> Switched from Skyr perzik (€ 13,50/kg) to Skyr naturel (€ 4,87/kg): about € 3,42 a month less.

### Not bought lately

When nothing took the staple's place, or the prices can't be compared, it shows as not bought lately. This finding has no euro amount.

> Not bought lately: Biologische eieren (usually every 20 days, last bought 26 Jul).

## New regular

You started buying something regularly. A product here is one product title. It fires when all of these hold:

- you bought it on 4 different days within 56 days, and the 4th day is in this period;
- you didn't buy it in the 400 days before the first of those days, and your receipts go back that far;
- you spent at least € 8 on it from the first day to the end of the 56 days or the period, whichever comes first.

The 400 days cover last year's season, so a seasonal product that comes back isn't new.

> New regular: Granola bar chocolade (4 times in 8 weeks, € 12,80 so far).

## Changing the thresholds

All thresholds above are in [backend/src/bonnetje/analytics/config.py](../backend/src/bonnetje/analytics/config.py). They are part of the code, so changing one needs a new image.
