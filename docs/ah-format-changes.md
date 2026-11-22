# When Albert Heijn changes its data format

For maintainers and operators.

Albert Heijn's API has no versions: fields can change or disappear at any time. The app notices this, doesn't store wrong data, and can recover from the responses it kept.

## In short

1. **Check:** run `check-ah` after an Albert Heijn app update or when the dashboard shows a sync problem.
2. **Fix:** add a new format version and release a new image.
3. **Recover:** run `rebuild`, then press **Sync now** in Settings.

The commands run inside the api container. With Compose, run them from `deploy/compose`.

## Format versions

Each response shape the app understands is a named format version, such as `receipt.gql.2` or `product.gql.2`. Each one is a module in `backend/src/bonnetje/ah/formats/` with:

- the GraphQL queries the app sends;
- a strict description of the expected response (required fields, types, sane ranges);
- a translator from Albert Heijn's shape into the app's own receipt or product.

How the app handles a response:

- **Core fields** (receipt id, date, total, each line's product id, quantity and amount, and so on) must be present and valid, or the response fails the check.
- **Optional fields** (store address, weight unit, discount flags, deposit, brand and so on) may be missing. The value is stored as empty and the sync records a warning.
- **A response that fails the check** is kept in quarantine (`ah_unparsed`) with the error and the field path. For a receipt, the sync for that account stops and reports the problem. For products, the sync stops only when at least 3 products, and more than 20%, of a batch of 25 fail; otherwise it goes on with a warning.
- **Every raw response** is stored with its format version. Rows built from it also record the translator revision, such as `receipt.gql.2@1`.
- **Old format versions are never removed.** A bug fix in an old translator raises that module's `PARSER_REV`, so rows built earlier get rebuilt.

The sync also stops when, in a run with at least 5 new receipts, more than 20% of them don't add up, or when at least 3 and more than 20% of a product batch come back with other product ids. Either usually means a field changed its meaning.

## What the app asks for and stores

The current formats (`product.gql.2` and `receipt.gql.2`) ask for every field known to carry data. The whole product is stored, so later features can use it without asking again. Receipts include payments (method and amount; Albert Heijn sends no card data). The member id, the Bonus card number and gift cards are never asked for, and are removed if Albert Heijn sends them anyway.

### Prices and offers

- Each time a product is fetched, its prices are saved with the time, so the price history has points between purchases.
- Products bought in the last 180 days are fetched again once a week during the daily sync, 25 per request. Other products are fetched again after 30 days, when they appear on a new receipt. The log line `sync of user ...` gives the number of product requests.
- Products a user buys regularly (on at least 3 days in the last year, by them or their household) are fetched again in every daily sync once their last fetch is about a day old, so current Bonus and personal offers are known. This costs about one request per 25 such products a day. The log line `offers of user ...` gives the number of these requests.
- Albert Heijn shows each member their own offers, such as Bonus Premium. Product data is shared by all users, so it only holds what is the same for everyone: the regular price, the price per kilo or litre, and offers for everyone (national and AH online). A member's own offer is stored separately, visible only to that member.

## Check that the formats still work

`check-ah` fetches one receipt and one product with the current formats and prints `OK` or the problems, one per line. The exit code is 0 for `OK`, otherwise 1. It refuses to run while a sync for that user is queued or running.

It needs the id of a user whose Albert Heijn account to use:

```sh
docker compose exec db psql -U postgres -d bonnetje -c "select id, display_name, email from app_user"
docker compose exec api python -m bonnetje.cli check-ah --user <user id>
```

On Kubernetes, run the query against your database and use `kubectl -n bonnetje exec deploy/bonnetje-api -- python -m bonnetje.cli check-ah --user <user id>`.

## Add a new format version

1. Copy the newest module, for example `receipt_gql_2.py` to `receipt_gql_3.py`.
2. In the copy, set `FORMAT_ID` to the next id (`receipt.gql.3`) and `PARSER_REV` to `1`. Change the queries, the response description and the translator to the new shape.
3. Register it in `backend/src/bonnetje/ah/formats/__init__.py`: add it to `RECEIPT_FORMATS` (or `PRODUCT_FORMATS`) and point `CURRENT_RECEIPT_FORMAT` (or `CURRENT_PRODUCT_FORMAT`) at it.
4. Add test fixtures from the new response (see below) and tests next to the ones in `backend/tests/test_formats.py`.
5. Don't change what an old version produces: stored responses depend on it.
6. Run the backend tests, then release a new image.

### Test fixtures

Fixtures are real responses with personal data removed, in `backend/tests/fixtures/ah`.

- `backend/scripts/record_fixtures.py` fetches responses from an Albert Heijn account, removes personal data and writes the fixtures. Its docstring explains the options. It needs the account owner's token file in `legacy/`, which is not in version control. `--gql2` fetches the receipts and products of the last plain recording again in the current formats and writes them to `backend/tests/fixtures/ah/gql2`, so make a plain recording first.
- You can also save a response by hand. Remove names, card numbers, real receipt ids and store addresses first. `backend/tests/test_fixtures_privacy.py` checks that no personal data is left.

## Rebuild after a fix

Once the new version is deployed, rebuild from the stored responses. This doesn't contact Albert Heijn.

Rebuild rows made by an older translator revision. `--user` limits the receipts to one user; products are shared, so they are always rebuilt for everyone.

```sh
docker compose exec api python -m bonnetje.cli rebuild
docker compose exec api python -m bonnetje.cli rebuild --user <user id>
```

To also read the quarantined responses with the new format, pass its id. Use a receipt format id for quarantined receipts and a product format id for quarantined products:

```sh
docker compose exec api python -m bonnetje.cli rebuild --quarantine-format receipt.gql.2
```

Responses the new format accepts are stored as a normal sync would. The rest stay in quarantine. The command prints what it did.

Then press **Sync now** in Settings to continue the stopped sync.

## Fetch stored receipts and products again

Receipts stored in an older format lack newer details, such as payments and VAT. `refetch` asks Albert Heijn for them again and stores them in the current format. It then fetches again the products on the user's receipts that are in an older format or due for a refetch, even when no receipt was in an older format.

```sh
docker compose exec api python -m bonnetje.cli refetch
docker compose exec api python -m bonnetje.cli refetch --user <user id>
```

`refetch-receipts` is another name for the same command.

- Without `--user` it runs for every user with a working Albert Heijn link.
- It sends about one request per receipt and one per 25 products. It has its own rate limit of `BONNETJE_AH_REQUESTS_PER_SECOND`, so together with a running sync the rate can be twice that.
- Lines and discounts that Albert Heijn reports differently are replaced, as a rebuild would. Receipts Albert Heijn no longer has, or whose new response doesn't fit, keep what they had.
- It prints what it did, including `products_refetched`, `products_converted` (hq ids sent for conversion) and `products_failed` (set aside because they fail the format or have another hq id).
- It gives way to a sync of the same user. It then prints what is left (`remaining` receipts, `products_remaining` hq ids) and exits with code 1. Run it again later to carry on.

## If Albert Heijn rejects the app version

The app version sent to Albert Heijn is set per platform: `BONNETJE_AH_CLIENT_VERSION` for iPhone accounts and `BONNETJE_AH_ANDROID_CLIENT_VERSION` for Android accounts. It goes in the user agent and the `x-client-version` header. Raise it to match the current Albert Heijn app and restart. No new release is needed.

Each linked account has its own phone model and system version, picked at random when it is linked and kept until it is linked again. The choices are in `backend/src/bonnetje/ah/device.py`. `BONNETJE_AH_USER_AGENT` replaces the whole user agent for every account on both platforms, so use it for debugging only.
