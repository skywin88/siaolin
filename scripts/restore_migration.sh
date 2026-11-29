#!/usr/bin/env bash
# ==============================================================================
# 1-COMMAND DISASTER RECOVERY & 1-TO-2 VPS MIGRATION SCRIPT
# Khôi phục Database từ file nén .sql.gz / .sqlite3.gz
# Cách dùng:
#   ./scripts/restore_migration.sh backups/meophim_backup_20261115_120000.sql.gz
# ==============================================================================
set -euo pipefail

BACKUP_FILE="${1:-}"

if [ -z "$BACKUP_FILE" ] || [ ! -f "$BACKUP_FILE" ]; then
    echo "❌ Cách dùng: $0 <duong_dan_file_backup.[sql|sqlite3].gz>"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Nạp cấu hình từ .env (ưu tiên Shell ENV > server/.env > root .env, khớp Django settings/base.py)
load_env_no_override() {
    local env_file="$1"
    [ -f "$env_file" ] || return 0
    while IFS= read -r raw_line || [ -n "$raw_line" ]; do
        raw_line="${raw_line%$'\r'}"
        local line="${raw_line#"${raw_line%%[![:space:]]*}"}"
        [ -z "$line" ] && continue
        [[ "$line" == \#* ]] && continue
        [[ "$line" == export[[:space:]]* ]] && line="${line#export}" && line="${line#"${line%%[![:space:]]*}"}"
        [[ "$line" != *=* ]] && continue
        local key="${line%%=*}"
        key="${key%"${key##*[![:space:]]}"}"
        [[ ! "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && continue
        if [ -n "${!key+x}" ]; then
            continue
        fi
        local val="${line#*=}"
        val="${val#"${val%%[![:space:]]*}"}"
        val="${val%"${val##*[![:space:]]}"}"
        if [[ "$val" == \"*\" && ${#val} -ge 2 ]]; then
            val="${val:1:${#val}-2}"
        elif [[ "$val" == \'*\' && ${#val} -ge 2 ]]; then
            val="${val:1:${#val}-2}"
        else
            val="${val%%[[:space:]]#*}"
            val="${val%"${val##*[![:space:]]}"}"
        fi
        export "${key}=${val}"
    done < "$env_file"
}

resolve_sqlite_path() {
    if [ -n "${SQLITE_PATH:-}" ]; then
        printf '%s' "$SQLITE_PATH"
        return 0
    fi
    if [ -L "${ROOT_DIR}/server/db.sqlite3" ]; then
        local target
        target="$(readlink -f "${ROOT_DIR}/server/db.sqlite3" 2>/dev/null || true)"
        if [ -n "$target" ]; then
            printf '%s' "$target"
            return 0
        fi
    fi
    if [ -f "/var/data/meophim/db.sqlite3" ]; then
        printf '%s' "/var/data/meophim/db.sqlite3"
        return 0
    fi
    if [ -f "/var/data/trumphim/db.sqlite3" ]; then
        printf '%s' "/var/data/trumphim/db.sqlite3"
        return 0
    fi
    for mnt_db in /mnt/disks/*/db.sqlite3; do
        if [ -f "$mnt_db" ]; then
            printf '%s' "$mnt_db"
            return 0
        fi
    done
    printf '%s' "${ROOT_DIR}/server/db.sqlite3"
}

load_env_no_override "${ROOT_DIR}/server/.env"
load_env_no_override "${ROOT_DIR}/.env"

DB_NAME="${POSTGRES_DB:-meophim_prod}"
DB_USER="${POSTGRES_USER:-core_db_user}"
DB_HOST="${POSTGRES_HOST:-127.0.0.1}"
DB_PORT="${POSTGRES_DIRECT_PORT:-${POSTGRES_PORT:-5432}}"

echo "=========================================================================="
echo "⚠️  CẢNH BÁO: BẮT ĐẦU KHÔI PHỤC DATABASE TỪ: ${BACKUP_FILE}"
echo "    USE_POSTGRES=${USE_POSTGRES:-False} | Mục tiêu: ${DB_NAME} @ ${DB_HOST}:${DB_PORT}"
echo "=========================================================================="

# 1. Kiểm tra tính toàn vẹn của file nén
echo "[1/4] Kiểm tra tính toàn vẹn file nén..."
gzip -t "$BACKUP_FILE"

# 2. Xả nén và nạp theo USE_POSTGRES & đuôi file (không dựa vào command -v psql)
echo "[2/4] Nạp dữ liệu vào Database..."
if [[ "${USE_POSTGRES:-False}" =~ ^([Tt]rue|1|[Yy]es)$ ]]; then
    if [[ ! "$BACKUP_FILE" =~ \.sql\.gz$ ]]; then
        echo "❌ LỖI: USE_POSTGRES=True nhưng file backup không có đuôi .sql.gz: ${BACKUP_FILE}"
        exit 1
    fi
    if ! command -v psql &> /dev/null; then
        echo "❌ LỖI: USE_POSTGRES=True nhưng không tìm thấy psql!"
        exit 1
    fi
    export PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required when USE_POSTGRES=True}"
    gunzip -c "$BACKUP_FILE" | psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1
else
    if [[ ! "$BACKUP_FILE" =~ \.sqlite3\.gz$ ]]; then
        echo "❌ LỖI: USE_POSTGRES=False nhưng file backup không có đuôi .sqlite3.gz: ${BACKUP_FILE}"
        exit 1
    fi
    SQLITE_DB="$(resolve_sqlite_path)"
    export SQLITE_PATH="$SQLITE_DB"
    mkdir -p "$(dirname "$SQLITE_DB")"
    echo "-> Đích khôi phục SQLite: ${SQLITE_DB}"
    if [ -f "$SQLITE_DB" ]; then
        cp "$SQLITE_DB" "${SQLITE_DB}.pre_restore_bak"
    fi
    rm -f "${SQLITE_DB}-wal" "${SQLITE_DB}-shm"
    gunzip -c "$BACKUP_FILE" > "$SQLITE_DB"
fi

# 3. Chạy lại script phân quyền RBAC & tinh chỉnh Autovacuum (chỉ PostgreSQL)
echo "[3/4] Đồng bộ phân quyền RBAC cho Core và Edge VPS..."
if [[ "${USE_POSTGRES:-False}" =~ ^([Tt]rue|1|[Yy]es)$ ]] && [ -f "${ROOT_DIR}/scripts/setup_db_roles.sql" ]; then
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -f "${ROOT_DIR}/scripts/setup_db_roles.sql"
fi

# 4. Kiểm tra số lượng bản ghi sau khôi phục qua manage.py shell (fail-fast, không || true)
echo "[4/4] Kiểm tra tính toàn vẹn dữ liệu..."
cd "${ROOT_DIR}/server"
PYTHON_BIN="${ROOT_DIR}/server/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python3"
fi
"$PYTHON_BIN" manage.py check
"$PYTHON_BIN" manage.py shell -c "
from core.models import Movie, Episode, UserProfile
print(f'   - Movies: {Movie.objects.count()} bộ phim')
print(f'   - Episodes: {Episode.objects.count()} tập phim')
print(f'   - Profiles: {UserProfile.objects.count()} tài khoản người dùng')
"

echo "=========================================================================="
echo "✅ KHÔI PHỤC HOÀN TẤT AN TOÀN & ĐÃ XÁC MINH DỮ LIỆU!"
echo "=========================================================================="
