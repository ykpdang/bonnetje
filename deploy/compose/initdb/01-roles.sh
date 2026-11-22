#!/bin/sh
# Runs once, when the Postgres data volume is first created.
#
# Creates the two roles the app uses:
#   bonnetje_owner  owns the database and runs the migrations.
#   the app role    used by the api and the worker; it owns no tables and cannot
#                   bypass row-level security. Its name is BONNETJE_DB_APP_ROLE.
set -eu

psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v dbname="$POSTGRES_DB" \
    -v owner_password="$BONNETJE_DB_OWNER_PASSWORD" \
    -v app_role="${BONNETJE_DB_APP_ROLE:-bonnetje_app}" \
    -v app_password="$BONNETJE_DB_APP_PASSWORD" <<'SQL'
create role bonnetje_owner login nosuperuser nobypassrls password :'owner_password';
create role :"app_role" login nosuperuser nobypassrls password :'app_password';
alter database :"dbname" owner to bonnetje_owner;
\connect :"dbname"
grant all on schema public to bonnetje_owner;
SQL
