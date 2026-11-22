# Running on Kubernetes

The Helm chart in `deploy/helm/bonnetje` installs:

- the api (Deployment and Service, plus an optional Ingress);
- the sync worker (a Deployment that always runs one replica; don't scale it);
- a migration Job that runs before every install and upgrade.

It does not install a database. You bring PostgreSQL 15 or newer and give the chart the connection details in a Secret.

## What you need

- A PostgreSQL database with two roles:
  - an **owner** role that owns the database and runs the migrations. On PostgreSQL 15 and newer it needs `CREATE` on schema `public`.
  - an **app** role (default name `bonnetje_app`) with `LOGIN`, no `BYPASSRLS`, and no tables of its own. The api and the worker use it.
- An HTTPS address for the app. Login needs HTTPS.
- Optional: an OIDC client (see [oidc-authentik.md](oidc-authentik.md)). Without one, people log in with local accounts.

This guide puts everything in the namespace `bonnetje`:

```sh
kubectl create namespace bonnetje
```

## Example database with CloudNativePG

Save this as `db.yaml` and run `kubectl apply --namespace bonnetje -f db.yaml`. It creates a database `bonnetje` owned by `bonnetje_owner`, and a role `bonnetje_app`.

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: bonnetje-db-owner
type: kubernetes.io/basic-auth
stringData:
  username: bonnetje_owner
  password: <owner password, letters and digits only>
---
apiVersion: v1
kind: Secret
metadata:
  name: bonnetje-db-app
  labels:
    cnpg.io/reload: "true"
type: kubernetes.io/basic-auth
stringData:
  username: bonnetje_app
  password: <app password, letters and digits only>
---
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: bonnetje-db
spec:
  instances: 1
  storage:
    size: 5Gi
  bootstrap:
    initdb:
      database: bonnetje
      owner: bonnetje_owner
      secret:
        name: bonnetje-db-owner
  managed:
    roles:
      - name: bonnetje_app
        ensure: present
        login: true
        bypassrls: false
        passwordSecret:
          name: bonnetje-db-app
```

The database is then reachable at `bonnetje-db-rw` from the `bonnetje` namespace. Add instances and backups as you see fit.

## The Secret

Create the Secret **before** you install: the migration Job runs before everything else and needs it.

| Key | Value |
| --- | --- |
| `BONNETJE_DATABASE_URL` | URL of the app role, for the api and the worker. |
| `BONNETJE_DATABASE_MIGRATION_URL` | URL of the owner role, only for the migration Job. |
| `BONNETJE_SESSION_SECRET` | At least 32 random characters. The api refuses the dev-mode placeholder from `.env.example`. |
| `BONNETJE_TOKEN_ENCRYPTION_KEY` | A Fernet key. Back it up: if you lose it, everyone has to link their Albert Heijn account again. |
| `BONNETJE_OIDC_CLIENT_SECRET` | Optional, only for OIDC login. |
| `BONNETJE_SETUP_TOKEN` | Optional. Token to create the first admin, at least 24 characters. Without it, the api makes a random one on its first start without users and prints it once in its log. |

The database URLs can start with `postgresql://` (what CloudNativePG writes, `sslmode` included) or `postgresql+asyncpg://`. For the example database:

```sh
kubectl --namespace bonnetje create secret generic bonnetje-secrets \
  --from-literal=BONNETJE_DATABASE_URL='postgresql://bonnetje_app:<app password>@bonnetje-db-rw:5432/bonnetje' \
  --from-literal=BONNETJE_DATABASE_MIGRATION_URL='postgresql://bonnetje_owner:<owner password>@bonnetje-db-rw:5432/bonnetje' \
  --from-literal=BONNETJE_SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
  --from-literal=BONNETJE_TOKEN_ENCRYPTION_KEY="$(openssl rand -base64 32 | tr '+/' '-_')" \
  --from-literal=BONNETJE_OIDC_CLIENT_SECRET='<client secret>'
```

## Install

Create a `values.yaml`:

```yaml
existingSecret: bonnetje-secrets

config:
  PUBLIC_URL: https://bonnetje.example.com
  OIDC_ISSUER: https://authentik.example.com/application/o/bonnetje/
  OIDC_CLIENT_ID: bonnetje
  # The pod network of the ingress controller; see below.
  TRUSTED_PROXIES: 10.42.0.0/16

ingress:
  enabled: true
  className: nginx
  host: bonnetje.example.com
  tls:
    - secretName: bonnetje-tls
      hosts:
        - bonnetje.example.com
```

Then, from the repository root:

```sh
helm install bonnetje deploy/helm/bonnetje --namespace bonnetje -f values.yaml
```

After the first install, open `<PUBLIC_URL>/setup` and create the first admin with the setup token from the api log (`kubectl --namespace bonnetje logs deploy/bonnetje-api`). It is printed only once. If you lost it, make a new one with `kubectl --namespace bonnetje exec deploy/bonnetje-api -- python -m bonnetje.cli setup-token`.

### Other settings

- `config.PUBLIC_URL` is required.
- Other settings go under `config` without the `BONNETJE_` prefix, for example `SYNC_HOUR` or `DB_APP_ROLE`. YAML booleans and `0` are passed on as written; empty values are left out. [configuration.md](configuration.md) lists every setting.
- Settings marked "Admin page" in configuration.md can be changed on the Admin page instead. Set one under `config` only if you want to fix it from cluster config; it then shows as locked on the Admin page. This includes "Allow private addresses" for a self-hosted ntfy (see [notifications.md](notifications.md)) and the product catalogue settings.
- The image is `ghcr.io/ykpdang/bonnetje`. The tag defaults to the chart's `appVersion`; set `image.tag` to use another, for example `latest`.

### Trusted proxies

`TRUSTED_PROXIES` lists the addresses or networks your ingress controller connects from, usually the cluster's pod network (`10.42.0.0/16` on k3s, `10.244.0.0/16` on kubeadm with flannel). Only requests from there may pass on the visitor's real address.

The app uses that address to slow down login attempts: after 20 attempts from one address, each further request from it waits 1 second, doubling up to 10 seconds. The count starts again after an hour without attempts. An address is never locked out; only an account is, after repeated wrong passwords.

- **Left out the ingress controller?** Then every visitor looks like the ingress controller, and failed logins from anyone make everyone's logins wait up to 10 seconds.
- **Too wide?** The chart's default trusts all private ranges. That works when only the ingress reaches the ClusterIP Service, but any pod can then claim any visitor address. The same goes for clients inside a trusted range, such as a home LAN, when the ingress keeps the client's own address (for example with host networking). This only lets them avoid the per-address delay. Narrow it where you can.

### Traefik

Set `ingress.className: traefik` and list the TLS secret as above. `TRUSTED_PROXIES` must cover the pods Traefik connects from; if Traefik runs on another network than the one the app pods see, use that network. Traefik can end TLS and forward plain HTTP to the Service: the app trusts the forwarded protocol only from `TRUSTED_PROXIES`.

## Operator commands

Run them in the api pod:

```sh
kubectl --namespace bonnetje exec deploy/bonnetje-api -- python -m bonnetje.cli <command>
```

[configuration.md](configuration.md#operator-commands) describes each command.

## Upgrade

```sh
helm upgrade bonnetje deploy/helm/bonnetje --namespace bonnetje -f values.yaml
```

- The migration Job runs first. Helm waits for it with the `--timeout` you give (5 minutes by default). Use `--timeout 15m` if migrations or the image pull are slow.
- The old worker finishes the sync it is running (at most 50 minutes) before the new one starts. Keep `worker.terminationGracePeriodSeconds` above 50 minutes.
- **Don't use `helm upgrade --wait` with a short timeout**, because the worker can take up to about 50 minutes to stop. Use `--timeout 60m` or longer, or leave `--wait` out.

## Changing the Secret

Pods only read the Secret when they start. **Changing the Secret does not restart them.** Restart them yourself:

```sh
kubectl --namespace bonnetje rollout restart deployment/bonnetje-api deployment/bonnetje-worker
```

## Without the chart

Any setup that runs the same image works, for example Flux or plain kustomize:

- Run `alembic upgrade head` once per release before the api and worker start, for example as a Job, or as an initContainer if the api runs one replica.
- Give that step the owner database URL as `BONNETJE_DATABASE_MIGRATION_URL`, plus the same `BONNETJE_DATABASE_URL`, `BONNETJE_SESSION_SECRET` and `BONNETJE_TOKEN_ENCRYPTION_KEY` as the app.
- Keep the worker at one replica.
