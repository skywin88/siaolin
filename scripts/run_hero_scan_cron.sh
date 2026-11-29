#!/usr/bin/env bash
# ==============================================================================
# MeoPhim - Automated Hero Image Quality Batch Scanner (Crontab Fallback)
# Chạy định kỳ mỗi 10 phút, tự kiểm tra file lock để đảm bảo duy nhất 1 worker quét.
# ==============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVER_DIR="${APP_DIR}/server"
PYTHON_BIN="${SERVER_DIR}/.venv/bin/python"

if [ ! -f "${PYTHON_BIN}" ]; then
    PYTHON_BIN="python3"
fi

cd "${SERVER_DIR}"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting automated Hero Image HD Quality scan batch..."
"${PYTHON_BIN}" manage.py scan_hero_quality --auto-batch 40
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Hero scan batch completed successfully."
