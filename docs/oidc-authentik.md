# Login with Authentik

Bonnetje can log people in through OpenID Connect (OIDC), next to its own local accounts or instead of them. This guide sets it up in Authentik. Other providers work the same way: you need a client id, a client secret and the redirect URI.

You need the app's public HTTPS address first, for example `https://bonnetje.example.com`. OIDC login doesn't work over plain HTTP.

## 1. Create the provider

1. In the Authentik admin interface, go to **Applications > Providers** and click **Create**.
2. Choose **OAuth2/OpenID Provider**.
3. Fill in:
   - **Name:** `bonnetje`
   - **Authorization flow:** the explicit or implicit consent flow you normally use.
   - **Client type:** `Confidential`
   - **Client ID:** keep the generated one, or choose `bonnetje`. Note it down.
   - **Client Secret:** keep the generated one. Note it down.
   - **Redirect URIs/Origins:** exactly `<BONNETJE_PUBLIC_URL>/auth/callback`, for example `https://bonnetje.example.com/auth/callback`. Use strict matching.
   - **Scopes:** `openid`, `email` and `profile`.
   - **Signing key:** select a signing key.
4. Click **Finish**.

## 2. Create the application

1. Go to **Applications > Applications** and click **Create**.
2. Set **Name** to `Bonnetje` and **Slug** to `bonnetje`.
3. Set **Provider** to the provider from step 1.
4. Click **Create**.
5. To limit who can log in, open the application's **Policy / Group / User Bindings** tab and bind the people or groups that may use it.

## 3. Put the values into Bonnetje

| Setting | Value |
| --- | --- |
| `BONNETJE_OIDC_ISSUER` | The provider's **OpenID Configuration Issuer**, shown on the provider page, for example `https://authentik.example.com/application/o/bonnetje/`. Copy it exactly, including a trailing slash if there is one. |
| `BONNETJE_OIDC_CLIENT_ID` | The client id. |
| `BONNETJE_OIDC_CLIENT_SECRET` | The client secret. |
| `BONNETJE_PUBLIC_URL` | The app's public HTTPS address, with no path at the end. |

- With Docker Compose, write a `$` in the secret as `$$` in `.env`.
- On Kubernetes, put the client secret in the Secret under `BONNETJE_OIDC_CLIENT_SECRET`.

Restart the app after changing these values.

## How accounts work

- Authentik decides who can log in through OIDC. A person's first OIDC login creates their account in Bonnetje.
- On a new instance without users, the first OIDC login needs the setup token from the app's log (see the [README](../README.md#run-it-for-real)). That login creates the first admin.
- To offer only OIDC, turn off "Log in with a password" on the Admin page, or set `BONNETJE_AUTH_LOCAL=false`.
- To remove someone, disable them in Bonnetje or remove their access in Authentik. Deleting them in Bonnetje doesn't keep them out: their next login creates a new account.

**Locked out?** If local accounts are off and OIDC login stops working, set `BONNETJE_AUTH_LOCAL=true` and restart the app. An environment variable that is set wins over the Admin page, so password login comes back.

### Joining an OIDC login to a local account

Someone who has a local account and logs in through OIDC gets a second, separate account. An admin can join the two on the Admin page with **Link single sign-on**. This only works when:

- the OIDC account is enabled and has no data yet;
- Authentik reports its email as verified (the `email_verified` claim);
- that email equals the local account's email.

The admin confirms by typing the local username and that email. A matching email doesn't prove that one person owns both accounts, so only join accounts when their owner asked for it. Bonnetje never joins accounts by itself.

## If it doesn't work

Open the app and log in through OIDC. You should go to Authentik, log in, and come back to the dashboard. If you get an error:

| Error | Cause |
| --- | --- |
| Redirect URI mismatch | The redirect URI in Authentik is not exactly `<BONNETJE_PUBLIC_URL>/auth/callback`. |
| "Login failed: mismatching_state" | The app is not served over HTTPS, so the browser drops the Secure login cookie. |
| "Enter the setup token before the first login" | The app has no users yet. Enter the setup token from the log on the setup page first, then log in in the same browser. If the token was replaced since (with `python -m bonnetje.cli setup-token`), use the new one. |
| The app doesn't start | Only one of `BONNETJE_OIDC_ISSUER` and `BONNETJE_OIDC_CLIENT_ID` is set, neither is set while local accounts are off, or the session secret is a placeholder. The log names the variables to fix. |
