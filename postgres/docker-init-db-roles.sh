#!/usr/bin/env bash
# ==============================================================================
# DOCKER POSTGRES ENTRYPOINT INIT: RBAC ROLES & SCRAM-SHA-256 PASSWORD INJECTION
# Mounted at: /docker-entrypoint-initdb.d/01-setup-roles.sh:ro
# Fixes [I-C1]:
#   1. Ensures core_db_user is NEVER left as NOLOGIN when POSTGRES_CORE_PASSWORD
#      is omitted (falls back to POSTGRES_APP_PASSWORD with a warning).
#   2. Ensures Django migrations work cleanly under PostgreSQL 15+ where PUBLIC
#      has no CREATE privilege on schema `public`:
#        - If a dedicated POSTGRES_CORE_PASSWORD is set: core_db_user owns DDL
#          (USAGE, CREATE), while app_user stays least-privilege DML-only unless
#          POSTGRES_APP_ALLOW_DDL=true.
#        - If POSTGRES_CORE_PASSWORD is empty (single-node Docker default):
#          grants CREATE on schema `public` to app_user unless explicitly set
#          POSTGRES_APP_ALLOW_DDL=false, so `manage.py migrate` succeeds cleanly.
# ==============================================================================
set -euo pipefail

APP_USER="${POSTGRES_APP_USER:-app_user}"
APP_PASSWORD="${POSTGRES_APP_PASSWORD:-}"
CORE_USER="${POSTGRES_CORE_USER:-core_db_user}"
CORE_PASSWORD="${POSTGRES_CORE_PASSWORD:-}"
EDGE_USER="${POSTGRES_EDGE_USER:-edge_db_user}"
EDGE_PASSWORD="${POSTGRES_EDGE_PASSWORD:-}"
APP_ALLOW_DDL_RAW="${POSTGRES_APP_ALLOW_DDL:-}"
BASE_SQL="/opt/setup_db_roles.sql"

if [ -z "$APP_PASSWORD" ]; then
    echo "[init-db-roles] ERROR: POSTGRES_APP_PASSWORD must not be empty." >&2
    exit 1
fi

HAS_DEDICATED_CORE_PASSWORD=0
if [ -n "$CORE_PASSWORD" ]; then
    HAS_DEDICATED_CORE_PASSWORD=1
else
    echo "[init-db-roles] WARN: POSTGRES_CORE_PASSWORD is empty; provisioning '${CORE_USER}' with LOGIN using POSTGRES_APP_PASSWORD fallback. Set a dedicated POSTGRES_CORE_PASSWORD in production." >&2
    CORE_PASSWORD="$APP_PASSWORD"
fi

# Determine whether app_user receives CREATE on schema public
ALLOW_APP_DDL=0
case "${APP_ALLOW_DDL_RAW,,}" in
    true|1|yes)
        ALLOW_APP_DDL=1
        ;;
    false|0|no)
        ALLOW_APP_DDL=0
        ;;
    "")
        # Single-node convenience: allow app_user DDL only when no dedicated core_db_user password was provided
        if [ "$HAS_DEDICATED_CORE_PASSWORD" -eq 0 ]; then
            ALLOW_APP_DDL=1
        fi
        ;;
esac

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
SET password_encryption = 'scram-sha-256';
SELECT CASE
    WHEN NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = :'r_user')
    THEN format('CREATE ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', :'r_user', :'r_pass')
    ELSE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'r_user', :'r_pass')
END \gexec
EOSQL
}

# Provision SCRAM-SHA-256 passwords & LOGIN for roles
provision_role_password "$APP_USER" "$APP_PASSWORD"
provision_role_password "$CORE_USER" "$CORE_PASSWORD"
if [ -n "$EDGE_PASSWORD" ]; then
    provision_role_password "$EDGE_USER" "$EDGE_PASSWORD"
fi

# Ensure custom APP_USER / CORE_USER receive full schema grants
psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    -v app_user="$APP_USER" \
    -v core_user="$CORE_USER" \
    -v allow_app_ddl="$ALLOW_APP_DDL" <<'EOSQL'
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'app_user') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'core_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app_user') \gexec
SELECT format('GRANT USAGE, CREATE ON SCHEMA public TO %I', :'core_user') \gexec
SELECT CASE
    WHEN :'allow_app_ddl' = '1'
    THEN format('GRANT CREATE ON SCHEMA public TO %I', :'app_user')
    ELSE format('REVOKE CREATE ON SCHEMA public FROM %I', :'app_user')
END \gexec
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I', :'app_user') \gexec
SELECT format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I', :'app_user') \gexec
SELECT format('GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO %I', :'core_user') \gexec
SELECT format('GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO %I', :'core_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I', :'core_user', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I', :'core_user', :'app_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT ALL ON TABLES TO %I', :'app_user', :'core_user') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT ALL ON SEQUENCES TO %I', :'app_user', :'core_user') \gexec
EOSQL
