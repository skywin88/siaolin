#!/usr/bin/env bash
# ==============================================================================
# DOCKER POSTGRES ENTRYPOINT INIT: RBAC ROLES & DYNAMIC PASSWORD INJECTION
# Mounted at: /docker-entrypoint-initdb.d/01-setup-roles.sh:ro
# Reads base schema grants from /opt/setup_db_roles.sql (NOLOGIN roles) and
# injects runtime passwords via env vars safely using psql format(%I, %L).
# ==============================================================================
set -euo pipefail

APP_USER="${POSTGRES_APP_USER:-app_user}"
APP_PASSWORD="${POSTGRES_APP_PASSWORD:-}"
CORE_USER="${POSTGRES_CORE_USER:-core_db_user}"
CORE_PASSWORD="${POSTGRES_CORE_PASSWORD:-}"
EDGE_USER="${POSTGRES_EDGE_USER:-edge_db_user}"
EDGE_PASSWORD="${POSTGRES_EDGE_PASSWORD:-}"
BASE_SQL="/opt/setup_db_roles.sql"

if [ -f "$BASE_SQL" ]; then
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$BASE_SQL"
fi

provision_role_password() {
    local role_name="$1"
    local role_pass="$2"
    if [ -z "$role_pass" ]; then
        return 0
    fi
    psql -v ON_ERROR_STOP=1 \
        --username "$POSTGRES_USER" \
        --dbname "$POSTGRES_DB" \
        -v r_user="$role_name" \
        -v r_pass="$role_pass" <<'EOSQL'
SELECT CASE
    WHEN NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = :'r_user')
    THEN format('CREATE ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', :'r_user', :'r_pass')
    ELSE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'r_user', :'r_pass')
END \gexec
EOSQL
}

# Provision passwords & LOGIN for all 3 roles from environment variables
provision_role_password "$APP_USER" "$APP_PASSWORD"
provision_role_password "$CORE_USER" "$CORE_PASSWORD"
provision_role_password "$EDGE_USER" "$EDGE_PASSWORD"

# Ensure custom POSTGRES_APP_USER (if different from default app_user) has full DML grants
psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v app_user="$APP_USER" <<'EOSQL'
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app_user') \gexec
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I', :'app_user') \gexec
SELECT format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I', :'app_user') \gexec
EOSQL
