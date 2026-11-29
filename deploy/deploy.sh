#!/usr/bin/env bash
# ==============================================================================
# MeoPhim Zero-Touch Deployment & Domain Switch Script (Ubuntu 24.04 LTS)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DOMAIN=""
SKIP_BUILD=false
CURRENT_USER="$(id -un)"

function print_usage() {
    echo "Usage: ./deploy.sh [OPTIONS]"
    echo ""
    echo "Options:"
    echo "  -d, --domain <domain>     Target production domain (e.g. example.com)"
    echo "      --skip-build          Skip Next.js npm build step (faster backend-only update)"
    echo "  -h, --help                Show this help message"
    echo ""
    echo "Example:"
    echo "  ./deploy/deploy.sh --domain mynewphim.com"
}

# 1. Parse CLI arguments
while [[ $# -gt 0 ]]; do
    case "$1" in
        -d|--domain)
            DOMAIN="$2"
            shift 2
            ;;
        --skip-build)
            SKIP_BUILD=true
            shift
            ;;
        -h|--help)
            print_usage
            exit 0
            ;;
        *)
            echo "[-] Unknown option: $1"
            print_usage
            exit 1
            ;;
    esac
done

echo "======================================================================"
echo " [MeoPhim] Starting Zero-Touch Deployment at $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
echo "======================================================================"
echo "[+] Application root: ${APP_DIR}"
echo "[+] Operating system user: ${CURRENT_USER}"

# 2. Resolve target domain
if [[ -z "${DOMAIN}" ]]; then
    if [[ -f "${APP_DIR}/server/.env" ]]; then
        DOMAIN=$(grep -E '^SITE_DOMAINS=' "${APP_DIR}/server/.env" | head -n1 | cut -d'=' -f2 | tr -d '"' | tr -d "'" | cut -d',' -f1 | tr -d ' ' || true)
    fi
    if [[ -z "${DOMAIN}" ]]; then
        echo "[-] Error: Target domain not specified. Please pass --domain <domain>."
        exit 1
    fi
fi
echo "[+] Target domain: ${DOMAIN}"
DOMAIN_SLUG=$(echo "${DOMAIN}" | tr '.' '_')

# 3. Verify GCP Persistent Disk mount (/mnt/disks/db_data)
GCP_DISK="/mnt/disks/db_data"
if [[ -d "${GCP_DISK}" ]]; then
    if mountpoint -q "${GCP_DISK}" 2>/dev/null; then
        echo "[+] Verified: Persistent disk ${GCP_DISK} is actively mounted."
    else
        echo "[*] Persistent disk directory detected at ${GCP_DISK}."
    fi
    mkdir -p "${GCP_DISK}/media" "${GCP_DISK}/logs" "${GCP_DISK}/tmp" "${GCP_DISK}/backups"
    if [[ -w "${GCP_DISK}" ]]; then
        echo "[+] Persistent disk is writable."
    else
        echo "[*] Granting write permissions to ${CURRENT_USER} on ${GCP_DISK}..."
        sudo chown -R "${CURRENT_USER}:${CURRENT_USER}" "${GCP_DISK}" || true
    fi
else
    echo "[!] Note: ${GCP_DISK} not mounted. Falling back to internal ${APP_DIR}/server storage."
    mkdir -p "${APP_DIR}/server/storage" "${APP_DIR}/server/backups"
fi

# 4. Ensure environment files exist
if [[ ! -f "${APP_DIR}/server/.env" ]]; then
    echo "[*] Creating server/.env from template..."
    if [[ -f "${APP_DIR}/server/.env.example" ]]; then
        cp "${APP_DIR}/server/.env.example" "${APP_DIR}/server/.env"
    elif [[ -f "${APP_DIR}/.env.example" ]]; then
        cp "${APP_DIR}/.env.example" "${APP_DIR}/server/.env"
    else
        touch "${APP_DIR}/server/.env"
    fi
fi

# Inject / update central domain settings in server/.env
sed -i '/^SITE_DOMAINS=/d' "${APP_DIR}/server/.env"
sed -i '/^ALLOW_ANY_HOST=/d' "${APP_DIR}/server/.env"
sed -i '/^DATA_DIR_PATH=/d' "${APP_DIR}/server/.env"

echo "SITE_DOMAINS=\"${DOMAIN},www.${DOMAIN},cdn.${DOMAIN}\"" >> "${APP_DIR}/server/.env"
echo "ALLOW_ANY_HOST=true" >> "${APP_DIR}/server/.env"
if [[ -d "${GCP_DISK}" ]]; then
    echo "DATA_DIR_PATH=\"${GCP_DISK}\"" >> "${APP_DIR}/server/.env"
fi

# Inject / update central domain settings in client/.env
mkdir -p "${APP_DIR}/client"
if [[ ! -f "${APP_DIR}/client/.env" ]]; then
    if [[ -f "${APP_DIR}/client/.env.example" ]]; then
        cp "${APP_DIR}/client/.env.example" "${APP_DIR}/client/.env"
    else
        touch "${APP_DIR}/client/.env"
    fi
fi
sed -i '/^NEXT_PUBLIC_SITE_URL=/d' "${APP_DIR}/client/.env"
sed -i '/^NEXT_PUBLIC_CDN_URL=/d' "${APP_DIR}/client/.env"
sed -i '/^INTERNAL_API_URL=/d' "${APP_DIR}/client/.env"
echo "NEXT_PUBLIC_SITE_URL=\"https://${DOMAIN}\"" >> "${APP_DIR}/client/.env"
echo "NEXT_PUBLIC_CDN_URL=\"https://cdn.${DOMAIN}\"" >> "${APP_DIR}/client/.env"
echo "INTERNAL_API_URL=\"http://127.0.0.1:8000\"" >> "${APP_DIR}/client/.env"

# 5. Setup Python Virtual Environment, Automated Backup & Run Django Migrations
echo "[+] Updating Python Backend (Django)..."
if [[ ! -d "${APP_DIR}/server/.venv" ]]; then
    echo "[*] Creating virtualenv at server/.venv..."
    python3 -m venv "${APP_DIR}/server/.venv"
fi

"${APP_DIR}/server/.venv/bin/pip" install --upgrade pip setuptools wheel --quiet
if [[ -f "${APP_DIR}/server/requirements.txt" ]]; then
    "${APP_DIR}/server/.venv/bin/pip" install -r "${APP_DIR}/server/requirements.txt" --quiet
fi

# Pre-flight Automated Database Backup Step
echo "[+] Running automated pre-flight database backup..."
BACKUP_TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="${GCP_DISK}/backups"
if [[ ! -d "${GCP_DISK}" ]]; then
    BACKUP_DIR="${APP_DIR}/server/backups"
fi
mkdir -p "${BACKUP_DIR}"

DB_BACKUP_SUCCESS=false

# 1. SQLite pre-flight backup
if [[ -f "${GCP_DISK}/db.sqlite3" ]]; then
    SQLITE_TARGET="${GCP_DISK}/db.sqlite3"
elif [[ -f "${APP_DIR}/server/db.sqlite3" ]]; then
    SQLITE_TARGET="${APP_DIR}/server/db.sqlite3"
else
    SQLITE_TARGET=""
fi

if [[ -n "${SQLITE_TARGET}" ]]; then
    SQLITE_BACKUP_FILE="${BACKUP_DIR}/sqlite_backup_${BACKUP_TIMESTAMP}.db"
    echo "[*] SQLite database detected at ${SQLITE_TARGET}. Creating snapshot..."
    if command -v sqlite3 &>/dev/null; then
        sqlite3 "${SQLITE_TARGET}" ".backup '${SQLITE_BACKUP_FILE}'" || cp "${SQLITE_TARGET}" "${SQLITE_BACKUP_FILE}"
    else
        cp "${SQLITE_TARGET}" "${SQLITE_BACKUP_FILE}"
    fi
    if [[ -f "${SQLITE_BACKUP_FILE}" ]]; then
        echo "[✔] SQLite backup created: ${SQLITE_BACKUP_FILE}"
        DB_BACKUP_SUCCESS=true
    fi
fi

# 2. PostgreSQL pre-flight backup (if pg_dump available and DB configured)
if [[ -f "${APP_DIR}/server/.env" ]]; then
    set -a
    source "${APP_DIR}/server/.env"
    set +a
fi

if [[ -n "${DB_NAME:-}" ]] && command -v pg_dump &>/dev/null; then
    PG_BACKUP_FILE="${BACKUP_DIR}/pg_backup_${DB_NAME}_${BACKUP_TIMESTAMP}.sql.gz"
    echo "[*] PostgreSQL database '${DB_NAME}' detected. Creating dump..."
    PGPASSWORD="${DB_PASS:-}" pg_dump -h "${DB_HOST:-127.0.0.1}" -p "${DB_PORT:-5432}" -U "${DB_USER:-postgres}" -d "${DB_NAME}" 2>/dev/null | gzip > "${PG_BACKUP_FILE}" || true
    if [[ -s "${PG_BACKUP_FILE}" ]]; then
        echo "[✔] PostgreSQL backup created: ${PG_BACKUP_FILE}"
        DB_BACKUP_SUCCESS=true
    else
        rm -f "${PG_BACKUP_FILE}"
    fi
fi

if [[ "${DB_BACKUP_SUCCESS}" == "true" ]]; then
    echo "[✔] Pre-flight database backup step completed successfully."
else
    echo "[*] Notice: No existing database snapshot required or created."
fi

echo "[*] Running Django migrations..."
"${APP_DIR}/server/.venv/bin/python" "${APP_DIR}/server/manage.py" migrate --noinput

echo "[*] Collecting static files..."
"${APP_DIR}/server/.venv/bin/python" "${APP_DIR}/server/manage.py" collectstatic --noinput

# 6. Build Next.js Frontend (unless --skip-build)
if [[ "${SKIP_BUILD}" == "false" ]]; then
    echo "[+] Building Next.js Frontend..."
    cd "${APP_DIR}/client"
    if [[ -f "package-lock.json" ]]; then
        npm ci --prefer-offline --no-audit || npm install
    else
        npm install
    fi
    npm run build
    cd "${APP_DIR}"
fi

# 7. Restart Frontend with PM2
if command -v pm2 &> /dev/null; then
    echo "[+] Reloading Next.js via PM2..."
    cd "${APP_DIR}"
    pm2 reload ecosystem.config.js || pm2 start ecosystem.config.js
else
    echo "[!] PM2 not found in PATH; skipping PM2 reload."
fi

# 8. Configure Systemd Service for Gunicorn Backend
echo "[+] Configuring systemd service meophim-backend.service..."
SERVICE_FILE="/etc/systemd/system/meophim-backend.service"
if [[ -w "/etc/systemd/system" ]] || sudo -n true 2>/dev/null; then
    export APP_DIR SERVICE_USER="${CURRENT_USER}"
    envsubst '${APP_DIR} ${SERVICE_USER}' < "${APP_DIR}/deploy/meophim-backend.service.template" | sudo tee "${SERVICE_FILE}" > /dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable meophim-backend.service
    echo "[*] Reloading meophim-backend.service..."
    if sudo systemctl is-active --quiet meophim-backend.service; then
        sudo systemctl reload meophim-backend.service || sudo systemctl restart meophim-backend.service
    else
        sudo systemctl restart meophim-backend.service
    fi
    echo "[+] meophim-backend.service is running."
else
    echo "[!] sudo access required to install systemd service. Template available at deploy/meophim-backend.service.template"
fi

# 9. Configure Nginx Virtual Host
echo "[+] Configuring Nginx virtual host for ${DOMAIN}..."
NGINX_CONF_AVAIL="/etc/nginx/sites-available/${DOMAIN}.conf"
NGINX_CONF_ENAB="/etc/nginx/sites-enabled/${DOMAIN}.conf"

if [[ -w "/etc/nginx" ]] || sudo -n true 2>/dev/null; then
    export DOMAIN DOMAIN_SLUG
    envsubst '${DOMAIN} ${DOMAIN_SLUG}' < "${APP_DIR}/nginx/site.conf.template" | sudo tee "${NGINX_CONF_AVAIL}" > /dev/null
    sudo ln -sf "${NGINX_CONF_AVAIL}" "${NGINX_CONF_ENAB}"
    if sudo nginx -t; then
        sudo systemctl reload nginx
        echo "[+] Nginx configuration reloaded successfully."
    else
        echo "[-] Nginx configuration test failed! Check ${NGINX_CONF_AVAIL}."
    fi
else
    echo "[!] sudo access required to update Nginx. Template output generated at nginx/site.conf.template"
fi

# 10. Automated Zero-Surprise Post-Deploy Health Probe
echo "[+] Running post-deploy health probe on http://127.0.0.1:8000/healthz/ (verifying HTTP 200 within 15s)..."
PROBE_PASSED=false
for i in $(seq 1 15); do
    HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 2 http://127.0.0.1:8000/healthz/ || true)
    if [[ "${HTTP_CODE}" == "200" ]]; then
        echo "[✔] Health probe passed: HTTP 200 OK (elapsed: ${i}s)"
        PROBE_PASSED=true
        break
    fi
    echo "[*] Waiting for backend to become ready (attempt ${i}/15, got HTTP '${HTTP_CODE}')..."
    sleep 1
done

if [[ "${PROBE_PASSED}" != "true" ]]; then
    echo "======================================================================"
    echo " [CRITICAL ALERT] POST-DEPLOY HEALTH PROBE FAILED!"
    echo " Target: http://127.0.0.1:8000/healthz/ did not return HTTP 200 within 15 seconds."
    echo "======================================================================"
    echo " [ROLLBACK & INCIDENT MITIGATION INSTRUCTIONS]"
    echo " 1. Inspect recent service crash logs:"
    echo "      sudo journalctl -u meophim-backend.service -n 50 --no-pager"
    echo " 2. If recent database migrations caused errors, restore from snapshot:"
    echo "      Backup directory: ${BACKUP_DIR}"
    echo " 3. Rollback application to previous git commit:"
    echo "      git checkout HEAD~1"
    echo " 4. Reload backend service:"
    echo "      sudo systemctl reload meophim-backend.service"
    echo "======================================================================"
    exit 1
fi

echo "[✔] Deployment completed successfully for domain: ${DOMAIN}!"
