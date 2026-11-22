import type { NewAccount } from "../api/types";

/** An empty new-account form. */
export const emptyAccount = (): Required<NewAccount> => ({ username: "", email: "", display_name: "", password: "" });

/**
 * The account as the API takes it: trimmed, without empty optional fields.
 *
 * :return: the body fields.
 */
export function cleanAccount(form: Required<NewAccount>): NewAccount {
  const out: NewAccount = { username: form.username.trim(), password: form.password };
  if (form.email.trim()) out.email = form.email.trim();
  if (form.display_name.trim()) out.display_name = form.display_name.trim();
  return out;
}
