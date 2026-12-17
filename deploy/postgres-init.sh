#!/bin/sh
# Legt beim ersten Start die Anwendungsrolle ohne Superuser-Rechte an.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE statichub_app LOGIN PASSWORD '${STATICHUB_DB_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE statichub OWNER statichub_app;
REVOKE ALL ON DATABASE statichub FROM PUBLIC;
SQL
