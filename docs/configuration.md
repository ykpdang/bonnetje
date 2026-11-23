# Configuration

Every setting is an environment variable that starts with `BONNETJE_`. A setting you leave out uses its default.

- **Compose:** put them in `.env` (see [.env.example](../.env.example)).
- **Helm:** put secrets in the Secret named by `existingSecret`, and everything else under `config` in your values file, without the prefix. For example, `config.SYNC_HOUR` sets `BONNETJE_SYNC_HOUR`.

Settings marked secret belong in `.env` (with restricted access) or in the Kubernetes Secret, never in the values file.

## The Admin page

Settings marked "Admin page" below can also be changed by an admin on the Admin page. The value that applies is:

1. the environment variable, if it is set;
2. otherwise the value saved on the Admin page;
3. otherwise the default.

A setting set by an environment variable shows as locked on the Admin page, with its variable and value, even when the value equals the default. A change on the Admin page applies within a minute, without a restart.

## Required

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_DATABASE_URL` | Compose builds it | Database URL of the app role. Both `postgresql://` and `postgresql+asyncpg://` work. Compose builds it from `BONNETJE_DB_APP_PASSWORD`; set this variable to use another database. Secret. |
| `BONNETJE_SESSION_SECRET` | none | Signs the login cookie. At least 32 random characters. Normal mode refuses placeholders. Secret. |
| `BONNETJE_TOKEN_ENCRYPTION_KEY` | none | Fernet key that encrypts the stored Albert Heijn tokens and notification URLs. If you lose it, everyone has to link their account again. Secret. |

## Database

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_DATABASE_MIGRATION_URL` | Compose builds it | Database URL of the owner role. Only the migration step gets it, never the api or the worker. Compose builds it from `BONNETJE_DB_OWNER_PASSWORD`; set this variable to use another database. Secret. |
| `BONNETJE_DB_APP_ROLE` | `bonnetje_app` | Name of the app role that the migrations give access to. |

## Web

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_PUBLIC_URL` | `http://localhost:8000` | The address people open. OIDC redirects here and the cookies are Secure, so real installs need an https address. |
| `BONNETJE_TRUSTED_PROXIES` | `127.0.0.1` (Compose adds `172.16.0.0/12`; Helm trusts all private ranges) | Comma-separated IP addresses or networks of your reverse proxy or ingress. Only these may pass on the visitor's real address. Keep it narrow, for example the pod network of the ingress controller. |

The api sets the browser security headers itself (Content-Security-Policy, X-Frame-Options and others, plus Strict-Transport-Security when `BONNETJE_PUBLIC_URL` starts with `https://`). Your reverse proxy doesn't need to add them; if it does, it should not loosen them. The api refuses request bodies over 1 MB (2 MB for linking the Albert Heijn account).

## Logging in

People can log in with a local account (username or email, and a password), through OIDC, or both. OIDC is on when its issuer and client id are set.

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_AUTH_LOCAL` | `true` | Turns local accounts on or off. Admin page ("Log in with a password"). |
| `BONNETJE_OIDC_ISSUER` | none | Issuer URL of the OIDC provider. |
| `BONNETJE_OIDC_CLIENT_ID` | none | Client id registered with the provider. |
| `BONNETJE_OIDC_CLIENT_SECRET` | none | Client secret registered with the provider. Secret. |
| `BONNETJE_OIDC_PROVIDER_NAME` | first part of the issuer's host name | Name on the login button, for example `authentik`. |
| `BONNETJE_SESSION_DAYS` | `30` | Days without use after which a login ends, 1 to 365. Using the app renews a login at most once a day, or twice a day when this is 1. Admin page. |
| `BONNETJE_SETUP_TOKEN` | made at first start | Token that creates the first admin, at least 24 characters. Without it, the api makes a random one while no user exists and prints it once in its log. Secret. |
| `BONNETJE_AUTH_MODE` | `normal` | `normal` offers local accounts and OIDC. `dev` logs anyone in without a password and only runs on localhost. `oidc` is read as `normal`. |
| `BONNETJE_DEV_ALLOWED_HOSTS` | empty | Comma-separated host names that dev mode answers besides localhost, to reach a dev instance from another device over a VPN you trust. Everyone who can reach those names is logged in without a password. In Compose, also set `BONNETJE_BIND` so the port is reachable. |

Repeated wrong passwords lock an account for a growing time, up to 15 minutes. Many attempts from one address slow that address down but never block it (see [kubernetes.md](kubernetes.md#trusted-proxies)).

The Admin page only lets you turn local accounts off when OIDC is set up and you have an OIDC login yourself. A saved "off" only applies while OIDC is set up.

**Locked out?** If local accounts are off and OIDC login stops working, set `BONNETJE_AUTH_LOCAL=true` and restart the app (with Compose: `docker compose up -d`). An environment variable that is set wins over the Admin page, so password login comes back.

## Sync

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_SYNC_HOUR` | `6` | Each account is synced once a day, after this hour (Europe/Amsterdam). 0 to 23; `0` is midnight. Admin page. |

## Notifications

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_NOTIFICATIONS_ENABLED` | `true` | `false` stops all notifications for everyone. Admin page. |
| `BONNETJE_NOTIFICATIONS_ALLOW_PRIVATE` | `false` | Lets every user send to private and internal addresses, such as a self-hosted ntfy. Otherwise only admins can. Admin page ("Allow private addresses"). |
| `BONNETJE_NOTIFICATIONS_MAX_TARGETS` | `10` | How many notification URLs a user may add. `0` means no limit. Admins have no limit. Admin page. |

See [notifications.md](notifications.md).

## Albert Heijn

Leave these at their defaults unless Albert Heijn changes something.

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_AH_API_BASE` | `https://api.ah.nl` | Base URL of the Albert Heijn API. |
| `BONNETJE_AH_LOGIN_BASE` | `https://login.ah.nl` | Base URL of the Albert Heijn login. |
| `BONNETJE_AH_CLIENT_VERSION` | `9.28` | App version sent by accounts linked as an iPhone. |
| `BONNETJE_AH_ANDROID_CLIENT_VERSION` | `9.49.0` | App version sent by accounts linked as an Android phone. |
| `BONNETJE_AH_USER_AGENT` | none | For debugging only. Every account sends this user agent instead of its own. |
| `BONNETJE_AH_REQUESTS_PER_SECOND` | `2.0` | Average number of requests per second to Albert Heijn. |
| `BONNETJE_AH_REQUEST_JITTER` | `0.5` | How much the gap between requests varies, from `0` (even) to just below `1`. |
| `BONNETJE_AH_REQUEST_PAUSES` | `true` | Pause briefly now and then during long runs. |

## Product catalogue

The worker reads Albert Heijn's whole product range into a shared catalogue, for the cheaper and healthier alternatives and for "My store". It also reads similar products and checks what each chosen store sells. All of this uses an anonymous Albert Heijn session of its own, never a user's login.

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_CATALOGUE_ENABLED` | `true` | Turns the catalogue on or off. Off also stops the similar products and "My store". Admin page. |
| `BONNETJE_CATALOGUE_INTERVAL_DAYS` | `7` | Days between the starts of two full reads. At least 1. Admin page. |
| `BONNETJE_CATALOGUE_REQUESTS_PER_DAY` | `400` | Most requests per day for the catalogue, 1 to 1000. A read that doesn't fit in one day goes on the next day. Admin page. |
| `BONNETJE_SIMILAR_REQUESTS_PER_DAY` | `30` | Most requests per day for similar products, 1 to 500. Admin page. |
| `BONNETJE_ASSORTMENT_REQUESTS_PER_DAY` | `300` | Most requests per day to check what stores sell, 0 to 2000. `0` turns "My store" off. Each store is checked again once a week. Admin page. |

## Compose only

Compose itself reads these. They are not app settings.

| Name | Default | What it does |
| --- | --- | --- |
| `BONNETJE_DB_ADMIN_PASSWORD` | none | Password of the database admin account inside the db container. |
| `BONNETJE_DB_OWNER_PASSWORD` | none | Password of `bonnetje_owner`. Compose builds `BONNETJE_DATABASE_MIGRATION_URL` from it. |
| `BONNETJE_DB_APP_PASSWORD` | none | Password of the app role. Compose builds `BONNETJE_DATABASE_URL` from it. |
| `BONNETJE_BIND` | `127.0.0.1` | Address the api is published on. |
| `BONNETJE_PORT` | `8000` | Port the api is published on. |

The database passwords only apply when the database is first created.

## Operator commands

Run these inside the api container:

```sh
docker compose exec api python -m bonnetje.cli <command>
# or on Kubernetes:
kubectl --namespace bonnetje exec deploy/bonnetje-api -- python -m bonnetje.cli <command>
```

The docstring at the top of `backend/src/bonnetje/cli.py` lists all options.

| Command | What it does |
| --- | --- |
| `setup-token` | Makes a new token for creating the first admin. Only works while no user exists and `BONNETJE_SETUP_TOKEN` is not set. |
| `refetch [--user <uuid>]` | Fetches receipts and products stored in an older format again. |
| `estimate-categories [--user <uuid>]` | Searches Albert Heijn for a category for products that have none. |
| `crawl-catalogue [--requests <n>] [--new]` | Runs one day's part of the catalogue read now. `--new` starts a new read even if the last one is recent. |
| `rebuild [--user <uuid>]` | Rebuilds receipts and products from the stored responses. |
| `check-ah --user <uuid>` | Checks that Albert Heijn's responses still match the formats the app knows. |
