#!/usr/bin/env bash
# ==============================================================================
# MEOPHIM ADVANCED DATABASE MANAGER (scripts/db_manager.sh)
# Zero Data Loss & Anti-ENOSPC Disaster Recovery Protocol
# Supports: PostgreSQL 16 (PgBouncer) & SQLite3
# ==============================================================================

set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SERVER_DIR="$ROOT_DIR/server"
BACKUP_DIR="$SERVER_DIR/backups"
TIMESTAMP="$(date +'%Y%m%d_%H%M%S')"
RETENTION_DAYS=3

mkdir -p "$BACKUP_DIR"

# Load environment (Shell ENV > server/.env > root .env, matching Django settings/base.py)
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
    if [ -L "$SERVER_DIR/db.sqlite3" ]; then
        local target
        target="$(readlink -f "$SERVER_DIR/db.sqlite3" 2>/dev/null || true)"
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
    printf '%s' "$SERVER_DIR/db.sqlite3"
}

load_env_no_override "$SERVER_DIR/.env"
load_env_no_override "$ROOT_DIR/.env"

USE_PG="${USE_POSTGRES:-false}"
PG_DB="${POSTGRES_DB:-meophim_prod}"
PG_USER="${POSTGRES_USER:-postgres}"
PG_HOST="${POSTGRES_HOST:-localhost}"
PG_PORT="${POSTGRES_DIRECT_PORT:-${POSTGRES_PORT:-5432}}"

log_info() {
    echo -e "[$(date +'%Y-%m-%d %H:%M:%S')] [INFO] $*"
}

log_error() {
    echo -e "[$(date +'%Y-%m-%d %H:%M:%S')] [ERROR] $*" >&2
}

log_success() {
    echo -e "[$(date +'%Y-%m-%d %H:%M:%S')] [SUCCESS] $*"
}

validate_pg_db_name() {
    if [[ ! "$PG_DB" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        log_error "Tên database PostgreSQL không hợp lệ: '$PG_DB'"
        exit 1
    fi
}

# ------------------------------------------------------------------------------
# COMMAND: backup
# ------------------------------------------------------------------------------
do_backup() {
    log_info "Bắt đầu sao lưu cơ sở dữ liệu MeoPhim..."

    if [[ "$USE_PG" =~ ^([Tt]rue|1|[Yy]es)$ ]]; then
        validate_pg_db_name
        BACKUP_FILE="$BACKUP_DIR/meophim_backup_${TIMESTAMP}.sql.gz"
        log_info "Đang dump PostgreSQL (DB: $PG_DB @ $PG_HOST:$PG_PORT)..."
        PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}" pg_dump -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" \
            --clean --if-exists --no-owner --no-privileges | gzip -9 > "$BACKUP_FILE"
    else
        SQLITE_DB="$(resolve_sqlite_path)"
        if [ ! -f "$SQLITE_DB" ]; then
            log_error "Không tìm thấy file SQLite: $SQLITE_DB"
            exit 1
        fi
        BACKUP_FILE="$BACKUP_DIR/meophim_backup_${TIMESTAMP}.sqlite3.gz"
        log_info "Đang sao lưu SQLite: $SQLITE_DB..."
        if command -v sqlite3 >/dev/null 2>&1; then
            TEMP_SQLITE="$(mktemp "$BACKUP_DIR/tmp_${TIMESTAMP}_XXXXXX.sqlite3")"
            sqlite3 "$SQLITE_DB" ".backup '$TEMP_SQLITE'"
            gzip -9 < "$TEMP_SQLITE" > "$BACKUP_FILE"
            rm -f "$TEMP_SQLITE"
        elif command -v python3 >/dev/null 2>&1; then
            TEMP_SQLITE="$(mktemp "$BACKUP_DIR/tmp_${TIMESTAMP}_XXXXXX.sqlite3")"
            python3 - "$SQLITE_DB" "$TEMP_SQLITE" <<'PY'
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
            gzip -9 < "$TEMP_SQLITE" > "$BACKUP_FILE"
            rm -f "$TEMP_SQLITE"
        else
            gzip -9 < "$SQLITE_DB" > "$BACKUP_FILE"
        fi
    fi

    # Kiểm tra tính toàn vẹn file backup vừa tạo
    if gzip -t "$BACKUP_FILE" 2>/dev/null; then
        FILE_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
        log_success "Sao lưu thành công: $BACKUP_FILE (Dung lượng: $FILE_SIZE)"
    else
        log_error "File sao lưu bị lỗi cấu trúc: $BACKUP_FILE"
        rm -f "$BACKUP_FILE"
        exit 1
    fi

    # Anti-ENOSPC: Dọn dẹp bản backup cũ hơn RETENTION_DAYS
    log_info "Dọn dẹp bản sao lưu cũ hơn $RETENTION_DAYS ngày..."
    find "$BACKUP_DIR" -type f \( -name "meophim_backup_*.gz" -o -name "trumphim_backup_*.gz" \) -mtime "+$RETENTION_DAYS" -exec rm -f {} + || true
    log_success "Hoàn tất chu kỳ sao lưu và bảo vệ dung lượng ổ đĩa."
}

# ------------------------------------------------------------------------------
# COMMAND: restore <file>
# ------------------------------------------------------------------------------
do_restore() {
    TARGET_FILE="$1"
    if [ -z "$TARGET_FILE" ] || [ ! -f "$TARGET_FILE" ]; then
        log_error "Vui lòng cung cấp đường dẫn hợp lệ tới file .gz cần khôi phục!"
        echo "Cách dùng: $0 restore /path/to/meophim_backup_TIMESTAMP.[sql|sqlite3].gz"
        exit 1
    fi

    log_info "Kiểm tra tính toàn vẹn file: $TARGET_FILE..."
    if ! gzip -t "$TARGET_FILE" 2>/dev/null; then
        log_error "File nén bị lỗi hoặc hỏng CRC. Hủy khôi phục để tránh mất dữ liệu!"
        exit 1
    fi

    read -r -p "CẢNH BÁO: Thao tác này sẽ ghi đè Database hiện tại. Bạn có chắc chắn? [y/N] " CONFIRM
    if [[ ! "$CONFIRM" =~ ^[Yy]$ ]]; then
        log_info "Hủy bỏ thao tác."
        exit 0
    fi

    if [[ "$TARGET_FILE" =~ \.sql\.gz$ ]]; then
        validate_pg_db_name
        log_info "Đang khôi phục PostgreSQL từ $TARGET_FILE..."
        # Ngắt các kết nối đang hoạt động tới DB (dùng psql variable chống SQL injection)
        PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}" psql \
            -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d postgres \
            -v ON_ERROR_STOP=1 -v target_db="$PG_DB" \
            -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'target_db' AND pid <> pg_backend_pid();" || true

        gunzip -c "$TARGET_FILE" | PGPASSWORD="${POSTGRES_PASSWORD}" psql \
            -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -v ON_ERROR_STOP=1
        log_success "Khôi phục PostgreSQL thành công!"
    elif [[ "$TARGET_FILE" =~ \.sqlite3\.gz$ ]]; then
        SQLITE_DB="$(resolve_sqlite_path)"
        log_info "Đang khôi phục SQLite sang $SQLITE_DB..."
        if [ -f "$SQLITE_DB" ]; then
            cp "$SQLITE_DB" "${SQLITE_DB}.pre_restore_bak"
        fi
        # Xóa WAL/SHM cũ trước khi ghi đè để tránh corrupt SQLite
        rm -f "${SQLITE_DB}-wal" "${SQLITE_DB}-shm"
        gunzip -c "$TARGET_FILE" > "$SQLITE_DB"
        log_success "Khôi phục SQLite thành công!"
    else
        log_error "Định dạng file không nhận diện được (yêu cầu .sql.gz hoặc .sqlite3.gz)!"
        exit 1
    fi
}

# ------------------------------------------------------------------------------
# COMMAND: transfer <target_ssh_user@target_ip>
# ------------------------------------------------------------------------------
do_transfer() {
    DEST="$1"
    if [ -z "$DEST" ] || [[ "$DEST" == -* ]]; then
        log_error "Vui lòng cung cấp địa chỉ máy chủ đích hợp lệ (ví dụ: root@<YOUR_VPS_IP> hoặc edge-vps)!"
        echo "Cách dùng: $0 transfer user@edge_ip [remote_dir]"
        exit 1
    fi

    REMOTE_DIR="${2:-/var/www/meophim/server/backups}"
    LATEST_BACKUP=$(find "$BACKUP_DIR" -type f -name "meophim_backup_*.gz" | sort -r | head -n 1)

    if [ -z "$LATEST_BACKUP" ] || [ ! -f "$LATEST_BACKUP" ]; then
        log_info "Chưa có bản backup nào. Đang tạo bản mới..."
        do_backup
        LATEST_BACKUP=$(find "$BACKUP_DIR" -type f -name "meophim_backup_*.gz" | sort -r | head -n 1)
    fi

    log_info "Đang đồng bộ bản backup mới nhất ($LATEST_BACKUP) sang $DEST:$REMOTE_DIR..."
    printf -v QUOTED_REMOTE_DIR '%q' "$REMOTE_DIR"
    ssh -o ConnectTimeout=5 -o BatchMode=yes -- "$DEST" "mkdir -p -- ${QUOTED_REMOTE_DIR}"
    rsync -avzs --progress -- "$LATEST_BACKUP" "${DEST}:${REMOTE_DIR}/"
    log_success "Đã chuyển bản backup sang máy chủ phụ thành công (Disaster Recovery Ready)!"
}

# ------------------------------------------------------------------------------
# MAIN ROUTER
# ------------------------------------------------------------------------------
case "${1:-}" in
    backup)
        do_backup
        ;;
    restore)
        do_restore "${2:-}"
        ;;
    transfer)
        do_transfer "${2:-}" "${3:-}"
        ;;
    *)
        echo "================================================================="
        echo "   MEOPHIM HIGH-SCALE DATABASE MANAGER & DISASTER RECOVERY      "
        echo "================================================================="
        echo "Cách dùng:"
        echo "  $0 backup                        - Sao lưu nén .gz và dọn backup cũ > 3 ngày"
        echo "  $0 restore <file.gz>             - Khôi phục an toàn cơ sở dữ liệu từ file nén"
        echo "  $0 transfer <user@ip> [rem_dir]  - Đẩy bản backup mới nhất sang VPS Edge/Backup"
        echo ""
        exit 1
        ;;
esac
