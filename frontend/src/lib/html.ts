const ENTITIES: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

/**
 * Escape text for use inside HTML, such as a chart tooltip that ECharts puts into innerHTML.
 *
 * :return: the text with &, <, >, " and ' replaced by entities.
 */
export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ENTITIES[c]);
}

/**
 * Join lines of plain text into HTML, one line per row.
 *
 * :return: the escaped lines separated by <br>.
 */
export function htmlLines(lines: string[]): string {
  return lines.map(escapeHtml).join("<br>");
}
