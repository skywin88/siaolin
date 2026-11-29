#!/usr/bin/env bash
# ==============================================================================
# ZERO DATA LOSS AUTO-BACKUP & DISK MONITORING (RUNS EVERY 6 HOURS)
# Target: PostgreSQL 16 + Telegram Channel & Cloudflare R2 Upload
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKUP_DIR="${ROOT_DIR}/backups"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
TEMP_SQLITE=""

cleanup() {
    [ -n "${TEMP_SQLITE}" ] && rm -f "${TEMP_SQLITE}" || true
}
trap cleanup EXIT

mkdir -p "${BACKUP_DIR}"

# 1. Nạp cấu hình từ .env (ưu tiên Shell ENV > server/.env > root .env, khớp Django settings/base.py)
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

echo "[$(date -Iseconds)] Bắt đầu sao lưu Database..."

# 2. Thực thi pg_dump (kết nối trực tiếp cổng 5432, tránh PgBouncer 6432) hoặc SQLite fallback
DB_NAME="${POSTGRES_DB:-meophim_prod}"
DB_USER="${POSTGRES_USER:-core_db_user}"
DB_HOST="${POSTGRES_HOST:-127.0.0.1}"
DB_PORT="${POSTGRES_DIRECT_PORT:-5432}"

if [[ "${USE_POSTGRES:-False}" =~ ^([Tt]rue|1|[Yy]es)$ ]]; then
    if ! command -v pg_dump &> /dev/null; then
        echo "❌ USE_POSTGRES=True nhưng không tìm thấy pg_dump!"
        exit 1
    fi
    BACKUP_FILE="${BACKUP_DIR}/meophim_backup_${TIMESTAMP}.sql.gz"
    PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required when USE_POSTGRES=True}" pg_dump \
        -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
        --no-owner --no-privileges --clean --if-exists | gzip -9 > "${BACKUP_FILE}"
else
    # Fallback cho SQLite với đuôi .sqlite3.gz và file tạm mktemp an toàn (WAL-safe backup)
    SQLITE_PATH="$(resolve_sqlite_path)"
    if [ -f "$SQLITE_PATH" ]; then
        echo "-> Đang sao lưu SQLite: ${SQLITE_PATH}"
        BACKUP_FILE="${BACKUP_DIR}/meophim_backup_${TIMESTAMP}.sqlite3.gz"
        TEMP_SQLITE="$(mktemp "${BACKUP_DIR}/sqlite_backup_XXXXXX.db")"
        if command -v sqlite3 &> /dev/null; then
            sqlite3 -cmd ".timeout 30000" "$SQLITE_PATH" ".backup '${TEMP_SQLITE}'"
        else
            python3 - "$SQLITE_PATH" "$TEMP_SQLITE" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(sys.argv[2], timeout=30)
try:
    with dst:
        src.backup(dst)
finally:
    dst.close()
    src.close()
PY
        fi
        gzip -9 -c "${TEMP_SQLITE}" > "${BACKUP_FILE}"
        rm -f "${TEMP_SQLITE}"
        TEMP_SQLITE=""
    else
        echo "❌ Không tìm thấy Database để sao lưu (${SQLITE_PATH})."
        exit 1
    fi
fi

# 3. Kiểm tra tính toàn vẹn của file nén
if gzip -t "${BACKUP_FILE}"; then
    FILE_SIZE=$(du -h "${BACKUP_FILE}" | cut -f1)
    echo "✅ File sao lưu hợp lệ: ${BACKUP_FILE} (${FILE_SIZE})"
else
    echo "❌ File nén bị hỏng!"
    exit 1
fi

# 4. Gửi file sao lưu về Telegram Private Channel
TG_TOKEN="${TELEGRAM_BOT_TOKEN:-}"
TG_CHAT_ID="${TELEGRAM_CHAT_ID:-}"

if [ -n "$TG_TOKEN" ] && [ -n "$TG_CHAT_ID" ]; then
    echo "Đang đẩy file sao lưu lên Telegram..."
    curl -s -F chat_id="$TG_CHAT_ID" \
        -F document=@"${BACKUP_FILE}" \
        -F caption="📦 MeoPhim Auto-Backup: ${TIMESTAMP} | Dung lượng: ${FILE_SIZE}" \
        "https://api.telegram.org/bot${TG_TOKEN}/sendDocument" > /dev/null || true
fi

# 5. Đẩy lên Cloudflare R2 nếu được cấu hình
if [[ "${USE_S3_STORAGE:-False}" =~ ^([Tt]rue|1|[Yy]es)$ ]] && command -v aws &> /dev/null; then
    export AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:-${S3_ACCESS_KEY_ID:-}}"
    export AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:-${S3_SECRET_ACCESS_KEY:-}}"
    export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-${S3_REGION_NAME:-auto}}"
    R2_BUCKET="${S3_BUCKET_NAME:-meophim-hls}"
    echo "Đang đẩy lên Cloudflare R2 bucket: ${R2_BUCKET}..."
    aws s3 cp "${BACKUP_FILE}" "s3://${R2_BUCKET}/db_backups/$(basename "${BACKUP_FILE}")" \
        --endpoint-url "${S3_ENDPOINT_URL}" || true
fi

# 6. Giữ lại duy nhất 3 bản backup gần nhất trên ổ cứng
echo "Dọn dẹp bản backup cũ (giữ lại 3 bản gần nhất)..."
find "${BACKUP_DIR}" -maxdepth 1 \( -name "meophim_backup_*.sql.gz" -o -name "meophim_backup_*.sqlite3.gz" \) -type f | sort -r | tail -n +4 | xargs -d '\n' -r rm -f

# 7. Giám sát dung lượng ổ cứng (Cảnh báo nếu vượt quá 80%)
DISK_USAGE=$(df / | tail -1 | awk '{print $5}' | tr -d '%')
if [ "$DISK_USAGE" -ge 80 ]; then
    MSG="⚠️ CẢNH BÁO: Dung lượng ổ cứng máy chủ đã đạt ${DISK_USAGE}%! Vui lòng dọn dẹp bộ nhớ."
    echo "$MSG"
    if [ -n "$TG_TOKEN" ] && [ -n "$TG_CHAT_ID" ]; then
        curl -s --data-urlencode "chat_id=${TG_CHAT_ID}" --data-urlencode "text=${MSG}" \
            "https://api.telegram.org/bot${TG_TOKEN}/sendMessage" > /dev/null || true
    fi
fi

echo "[$(date -Iseconds)] Hoàn tất sao lưu thành công."
