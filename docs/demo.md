# The public demo

The demo at <https://ykpdang.github.io/bonnetje/> runs entirely in the browser. It has no backend. The receipts are made up on your device, in the style of one real user's shopping. What you do in it stays in your browser; only the product pictures load from Albert Heijn.

CI builds it with `npm run build:demo` in `frontend` and publishes it to GitHub Pages on every push to `main`, after the other checks pass. In the repository settings, Pages must use the source "GitHub Actions".

## Refresh the demo data

The made-up receipts follow a pattern file, `frontend/src/demo/pattern.json`. It describes how often one user shops, what they buy and what it costs. It holds no receipts.

Make a new one where the data lives. The user's id is in the `app_user` table; [ah-format-changes.md](ah-format-changes.md) shows a query for it.

Compose:

```sh
docker compose exec api python -m bonnetje.cli demo-profile <user id> --out /tmp/pattern.json
docker compose cp api:/tmp/pattern.json pattern.json
```

Kubernetes:

```sh
kubectl --namespace bonnetje exec deploy/bonnetje-api -- python -m bonnetje.cli demo-profile <user id> --out /tmp/pattern.json
kubectl --namespace bonnetje cp <api pod>:/tmp/pattern.json pattern.json
```

Copy `pattern.json` to `frontend/src/demo/pattern.json`, check it, and commit it. The command fails if the user does not exist or has no receipts.
