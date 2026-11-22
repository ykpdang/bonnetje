import { getISOWeek } from "date-fns";
import type { Finding, LineGroup, PriceBasis } from "../api/types";
import { bucketLabel, type Translate } from "./aggregate";
import { formatDayMonth, formatEuro, formatMonth, formatPeriod, formatWholeEuro } from "./format";
import { parseDay, sameLastYear, type Period } from "./periods";

/** The label of a finding's group, as the category list shows it. */
export function groupLabel(g: LineGroup, t: Translate): string {
  return bucketLabel({ kind: g.kind, label: g.name, rest: g.rest }, t);
}

/** A shelf price per item, or per kg or litre, for example "€ 3,78/kg". */
export function unitPrice(cents: number, unit: PriceBasis, t: Translate): string {
  return unit === "item" ? formatEuro(cents) : t(`finding.per.${unit}`, { amount: formatEuro(cents) });
}

/** The rise from before to now as a whole percentage, for example "+41%". */
function rise(before: number, now: number): string {
  return before === 0 ? "" : `+${Math.round(((now - before) / before) * 100)}%`;
}

/** How far back a price is the highest, for example "a year" or "7 months". */
function highSpan(months: number, t: Translate): string {
  if (months >= 12) return t("finding.span.year");
  return months === 1 ? t("finding.span.month") : t("finding.span.months", { n: months });
}

function spendUpText(f: Extract<Finding, { kind: "spend_up" }>, t: Translate, period: Period): string {
  const amounts = {
    total: formatEuro(f.total_cents),
    extra: formatWholeEuro(f.total_cents - f.usual_cents),
    usual: formatWholeEuro(f.usual_cents),
  };
  const start = parseDay(period.start);
  const sentences = [
    period.kind === "week"
      ? t("finding.spend_up.week", { ...amounts, n: getISOWeek(start) })
      : period.kind === "month"
        ? t("finding.spend_up.month", { ...amounts, month: formatMonth(period.start) })
        : t("finding.spend_up.year", { ...amounts, year: start.getFullYear() }),
  ];
  const drivers = f.drivers.map((d) =>
    t("finding.spend_up.driver", { name: groupLabel(d.group, t), amount: formatWholeEuro(d.extra_cents) }),
  );
  if (drivers.length === 0) {
    sentences.push(t("finding.spend_up.spread"));
  } else {
    const named = drivers.length === 1 ? drivers[0] : t("finding.spend_up.twoDrivers", { first: drivers[0], second: drivers[1] });
    sentences.push(t("finding.spend_up.drivers", { drivers: named }));
  }
  if (f.last_year_cents !== null) {
    sentences.push(
      t("finding.spend_up.lastYear", {
        period: formatPeriod(sameLastYear(period)),
        amount: formatWholeEuro(f.last_year_cents),
      }),
    );
  }
  return sentences.join(" ");
}

/**
 * The sentence that describes a finding, for example "Zuivel: € 40,00 this month, usually about € 22,00.".
 *
 * :param f: the finding.
 * :param t: the translate function.
 * :param period: the period the finding was found in.
 * :return: the sentence.
 */
export function findingText(f: Finding, t: Translate, period: Period): string {
  switch (f.kind) {
    case "spend_up":
      return spendUpText(f, t, period);
    case "category_spike": {
      const text = t("finding.category_spike", {
        name: groupLabel(f.group, t),
        current: formatEuro(f.current_cents),
        usual: formatEuro(f.usual_cents),
      });
      const parts = [text];
      const top = f.top_product;
      if (top) parts.push(t("finding.topProduct", { title: top.title, amount: formatEuro(top.cents) }));
      if (f.tag) parts.push(t("finding.tagged", { tag: f.tag }));
      return parts.join(" ");
    }
    case "price_rise": {
      const yearly = formatWholeEuro(f.yearly_extra_cents);
      if (f.before_size !== null && f.now_size !== null) {
        return t("finding.pack_change", {
          title: f.title,
          nowSize: f.now_size,
          beforeSize: f.before_size,
          pack: formatEuro(f.now_pack_cents ?? f.now_cents),
          pct: rise(f.before_cents, f.now_cents),
          unit: t(`finding.unit.${f.unit}`),
          yearly,
        });
      }
      return t("finding.price_rise", {
        title: f.title,
        before: unitPrice(f.before_cents, f.unit, t),
        now: unitPrice(f.now_cents, f.unit, t),
        pct: rise(f.before_cents, f.now_cents),
        span: highSpan(f.months_high, t),
        yearly,
      });
    }
    case "switched":
      return t(f.monthly_change_cents < 0 ? "finding.switched.less" : "finding.switched.more", {
        from: f.from_title,
        fromPrice: unitPrice(f.from_cents, f.unit, t),
        to: f.to_title,
        toPrice: unitPrice(f.to_cents, f.unit, t),
        monthly: formatEuro(Math.abs(f.monthly_change_cents)),
      });
    case "staple_lapsed":
      return t("finding.staple_lapsed", { title: f.title, days: f.usual_days, date: formatDayMonth(f.last_bought) });
    case "new_regular":
      return t("finding.new_regular", {
        title: f.title,
        times: f.times,
        weeks: f.weeks_window,
        spent: formatEuro(f.spent_cents),
      });
  }
}

/**
 * What a finding is about, so the same finding from a week and its month is shown once.
 *
 * :param f: the finding.
 * :return: the kind and subject, for example "price_rise:1002"; null for a spend finding,
 *     which is about its own period.
 */
export function findingKey(f: Finding): string | null {
  switch (f.kind) {
    case "spend_up":
      return null;
    case "category_spike":
      return `${f.kind}:${f.group.key}`;
    case "switched":
      return `${f.kind}:${f.from_webshop_id}:${f.to_webshop_id}`;
    default:
      return `${f.kind}:${f.webshop_id}`;
  }
}
