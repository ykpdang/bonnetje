import { ApiError } from "../api/client";
import { i18n } from "../i18n";

/** Fields whose validation errors get their own message. */
const FIELDS = ["username", "email", "days", "url", "password"];

/**
 * The plain-English message for a failed request, by its error code.
 *
 * A lockout names the minutes left from Retry-After. A validation error names
 * the field when it is one with its own message. Unknown codes get a generic
 * message.
 *
 * :return: the message.
 */
export function errorText(e: unknown): string {
  const { t, te } = i18n.global;
  if (!(e instanceof ApiError)) return t("errors.generic");
  if (e.detail === "too_many_attempts") {
    const minutes = Math.max(1, Math.ceil((e.retryAfter ?? 60) / 60));
    return t("errors.too_many_attempts", { minutes }, minutes);
  }
  if (e.detail === "invalid_request") {
    // The message names each bad field by its place, such as "body.username: ...".
    const field = FIELDS.find((f) => new RegExp(`(^|; )((body|query)\\.)?${f}:`).test(e.message));
    return field ? t(`errors.field.${field}`) : t("errors.invalid_request");
  }
  const key = `errors.${e.detail}`;
  return te(key) ? t(key) : t("errors.generic");
}
