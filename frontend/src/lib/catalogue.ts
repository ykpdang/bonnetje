import type { CatalogueStatus } from "../api/types";
import { i18n } from "../i18n";
import { formatInstantDayMonth, formatNumber } from "./format";

/**
 * One line on the state of the AH range, for example "AH range: 12,345
 * products, updated 20 Nov.", with "Updating now." while a crawl runs.
 */
export function catalogueLine(c: CatalogueStatus): string {
  const t = i18n.global.t;
  if (!c.enabled) return t("savings.catalogue.off");
  if (c.crawl === null || c.products === 0) return t("savings.catalogue.empty");
  const at = c.crawl.finished_at ?? c.crawl.last_run_at;
  const base = at
    ? t("savings.catalogue.status", { n: formatNumber(c.products), date: formatInstantDayMonth(at) })
    : t("savings.catalogue.count", { n: formatNumber(c.products) });
  return c.crawl.finished_at === null ? `${base} ${t("savings.catalogue.updating")}` : base;
}
