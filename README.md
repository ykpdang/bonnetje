# Bonnetje

A self-hosted dashboard that shows what you spend at Albert Heijn, per category, week and month. It reads the receipts in your own Albert Heijn account.

**Try the demo:** <https://ykpdang.github.io/bonnetje/>. It runs in your browser on generated data. What you do in it stays in your browser; only the product pictures load from Albert Heijn. See [docs/demo.md](docs/demo.md).

> This is an unofficial project, not affiliated with Albert Heijn or Ahold Delhaize. It uses the same private API as the Albert Heijn app, which Albert Heijn can change or close at any time.

## What it does

When you scan your bonus card, Albert Heijn saves the receipt in your account. Once a day, Bonnetje copies your new receipts and turns them into these pages:

| | |
|---|---|
| **Overview** | Spending per category, week and month, compared with last month or last year. You choose which panels you see and in what order. |
| **Budgets** | Set a budget and see whether you'll stay within it this month. |
| **Insights** | A note when a week, month or category cost more than usual, a price hit a new high, or you switched, stopped or started buying something. See [docs/anomalies.md](docs/anomalies.md). |
| **Habits** | How often you shop, how often you go back after a big shop, what small trips cost, and what is worth buying two at a time. |
| **Receipts** | Every receipt, with your own tags ("party", "for work"). You can leave a receipt out of the numbers without deleting it. |
| **Products** | Everything you bought, with its price over time, pack sizes, nutrition, allergens and Nutri-Score. |
| **Save money** | Cheaper or healthier alternatives, and what your usual shop would cost today. |
| **My store** | Whether your own Albert Heijn store sells a product. |
| **Bonus** | What Bonus saved you, and which of your usual products are on offer now. |
| **Year in review** | Your year at a glance, with a calendar of what you spent each day. |
| **More** | Your personal inflation, deposits (statiegeld), and a list of receipts or products the app couldn't read. |
| **Households** | Share spending with the people you shop with, as a total or per person. Other users never see your receipts. |
| **Notifications** | A weekly summary or an alert through Apprise (Telegram, email, ntfy and more). |
| **Export** | Download your receipts and lines as CSV. |
| **Keyboard** | Ctrl+K or `/` to search, arrow keys to change period, `?` for all shortcuts. |

The app is in Dutch and English, with a light and a dark theme.

## What you need

- Docker with Compose, or Kubernetes with Helm. Compose includes PostgreSQL. With Helm you bring your own PostgreSQL 15 or newer.
- For real use: HTTPS in front of the app.
- Optional: an OpenID Connect login provider (Authentik, Keycloak and the like). The app also has its own accounts.

To try it on your own machine you need neither HTTPS nor a login provider.

## Try it on your own machine

Dev mode skips login, so anyone who can reach the app is logged in. Only run it on localhost.

```sh
git clone https://github.com/ykpdang/bonnetje.git
cd bonnetje/deploy/compose
cp ../../.env.example .env
```

In `.env`, uncomment the four lines of the dev-mode block at the end. Make an encryption key with one of these commands and put it in `BONNETJE_TOKEN_ENCRYPTION_KEY` in that block:

```sh
openssl rand -base64 32 | tr '+/' '-_'
# or, if the Python cryptography package is installed:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Start it and open <http://localhost:8000>:

```sh
docker compose up -d --build
```

- Port 8000 taken? Set `BONNETJE_PORT` in `.env` and use the same port in `BONNETJE_PUBLIC_URL`.
- `docker compose down -v` stops it and deletes its data. The database passwords only apply to a new database, so run this before you change them.

## Run it for real

1. Optional, for OpenID Connect login: register the app with your login provider. The redirect URI is `<BONNETJE_PUBLIC_URL>/auth/callback`. [docs/oidc-authentik.md](docs/oidc-authentik.md) has the steps for Authentik.
2. Put an HTTPS reverse proxy in front of it. Compose only listens on `127.0.0.1:8000`.
3. Fill in `.env`:
   - `BONNETJE_PUBLIC_URL`
   - `BONNETJE_SESSION_SECRET` (at least 32 random characters)
   - `BONNETJE_TOKEN_ENCRYPTION_KEY`
   - for OIDC: `BONNETJE_OIDC_ISSUER`, `BONNETJE_OIDC_CLIENT_ID` and `BONNETJE_OIDC_CLIENT_SECRET`
   - new values for the three database passwords. Use letters and digits only. Compose reads `$` as the start of a variable, so a literal `$` must be written `$$`.

   If you tried dev mode first, comment out or delete the whole dev-mode block, because it overrides the real values. The app refuses to start in normal mode with the dev-mode session secret.
4. Run `docker compose up -d --build`.
5. Create the first admin. On its first start without users, the app prints a setup token once in its log (`docker compose logs api`). Open `<BONNETJE_PUBLIC_URL>/setup` and enter it. If you lost it, make a new one with `docker compose exec api python -m bonnetje.cli setup-token`.

Back up `BONNETJE_TOKEN_ENCRYPTION_KEY`. Without it, everyone has to link their Albert Heijn account again.

To update: back up the database, then run `git pull` and `docker compose up -d --build`. An update changes the database, and an older version refuses to start on a newer database, so you need the backup to go back.

For Kubernetes, the Helm chart is in [deploy/helm/bonnetje](deploy/helm/bonnetje). [docs/kubernetes.md](docs/kubernetes.md) explains how to install and upgrade it.

## Link your Albert Heijn account

Albert Heijn's login has a captcha, so the app can't log in for you. You log in to Albert Heijn in your browser, copy a one-time code from the developer tools and paste it into Settings. Use Chrome: Firefox often doesn't show the code. Your Albert Heijn password never reaches the app. [docs/linking-ah.md](docs/linking-ah.md) has the steps.

## Notifications

Bonnetje can tell you when your Albert Heijn login needs renewing or syncing keeps failing, and send a weekly or monthly summary, through Apprise. See [docs/notifications.md](docs/notifications.md).

## Your data

Everyone can download all their own data as a ZIP (JSON files plus a CSV) and delete their account, which removes everything of theirs. Shared product and category data stays.

## Settings

Settings are environment variables starting with `BONNETJE_`. [.env.example](.env.example) has what a new install needs. Day-to-day settings are also on the Admin page. If an environment variable is set, it wins and the setting shows as locked on the Admin page. [docs/configuration.md](docs/configuration.md) lists every setting and the operator commands.

## Good to know when you run it

- **Run one worker.**
- **Database roles.** The app uses an owner role for the migrations and an app role for everything else. It refuses to start if the app role owns tables or can bypass row-level security. Compose sets this up for you; for Helm see [docs/kubernetes.md](docs/kubernetes.md).
- **Login.** Local accounts, OIDC, or both. See [docs/configuration.md](docs/configuration.md#logging-in).
- **Reverse proxy.** Set `BONNETJE_TRUSTED_PROXIES` to your proxy's address or network. Otherwise every visitor looks like the proxy, and failed logins from anyone slow down everyone's logins.
- **Users.** Admins create accounts, send invite and password links, disable or delete users, and see sync problems on the Admin page. It never shows anyone's receipts. Without an invite, people can't register unless an admin opens registration.
- **Password resets.** An admin who resets a user's password can log in as that user. The user notices: their old password stops working and their sessions end.
- **OIDC users.** Deleting an OIDC user doesn't keep them out, because their next login creates a new account. Disable them instead.
- **When Albert Heijn changes its data,** receipts the app can't read are kept aside until an update can read them. See [docs/ah-format-changes.md](docs/ah-format-changes.md).

## Development

The backend needs [uv](https://docs.astral.sh/uv/) and a running Docker, because the tests start their own PostgreSQL. Tests never use the network: a test that tries to reach an outside host fails.

```sh
cd backend
uv sync
uv run pytest -n auto
uv run ruff check && uv run ruff format --check && uv run pyrefly check
```

The frontend needs Node 22. With `VITE_MOCK=1` it runs on built-in sample data. Without it, it sends `/api` and `/auth` to a backend on `localhost:8000`.

```sh
cd frontend
npm ci
VITE_MOCK=1 npm run dev   # PowerShell: $env:VITE_MOCK = "1"; npm run dev
npx vitest run
```

## License

[AGPL-3.0](LICENSE). If you run a modified version for other people, you have to offer them its source.
