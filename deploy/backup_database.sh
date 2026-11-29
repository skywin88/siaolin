#!/usr/bin/env bash
# ==============================================================================
# MeoPhim Automated Daily Database Backup Script (Linux Cron)
# Recommended Cron entry:
# 0 3 * * * /var/www/meophim/deploy/backup_database.sh >> /var/log/meophim_backup.log 2>&1
# ==============================================================================

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_DIR="${PROJECT_DIR}/backups"
RETENTION_DAYS=7

mkdir -p "${BACKUP_DIR}"

echo "[$(date -Iseconds)] Starting scheduled MeoPhim database backup..."

cd "${PROJECT_DIR}/server"

# Run Django management backup command with 7 days retention
if [ -d "${PROJECT_DIR}/server/.venv" ]; then
    "${PROJECT_DIR}/server/.venv/bin/python" manage.py backup_database --output-dir "${BACKUP_DIR}" --retention "${RETENTION_DAYS}"
else
    python3 manage.py backup_database --output-dir "${BACKUP_DIR}" --retention "${RETENTION_DAYS}"
fi

echo "[$(date -Iseconds)] Backup process completed successfully."
