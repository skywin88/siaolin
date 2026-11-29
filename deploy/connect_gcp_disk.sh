#!/usr/bin/env bash
# ==============================================================================
# MEOPHIM ENTERPRISE - ZERO-DATA-LOSS GCP PERSISTENT DISK CONNECTOR
# ==============================================================================
# Connects a Google Cloud Persistent Disk containing MeoPhim's SQLite database
# (and optional media/HLS storage) permanently and safely to the deployment:
#   - NEVER auto-formats any disk or partition
#   - Mounts disk (or reuses existing mountpoint) & persists UUID in /etc/fstab
#   - Inspects SQLite DB read-only (size, movie counts, PRAGMA quick_check)
#   - Safely migrates local server/db.sqlite3 via SQLite backup API if disk is empty
#   - Writes Single Source of Truth SQLITE_PATH into server/.env (clears root .env conflict)
#   - Enforces WAL-safe permissions & parent directory traverse (+x)
#   - Runs non-destructive Django migrations against the persistent disk DB
#   - Installs systemd drop-in overrides (After=local-fs.target, RequiresMountsFor=)
#   - Flushes stale Redis cache, restarts services, runs check_storage & verifies API
#
# Usage:
#   sudo bash deploy/connect_gcp_disk.sh \
#     [--device /dev/disk/by-id/google-...] \
#     [--mountpoint /var/data/meophim] \
#     [--db-file /var/data/meophim/db.sqlite3] \
#     [--app-dir /var/www/meophim] \
#     [--sync-media]
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

DEVICE="${DEVICE:-}"
MOUNTPOINT="${MOUNTPOINT:-/var/data/meophim}"
DB_FILE="${DB_FILE:-}"
APP_DIR="${APP_DIR:-$DEFAULT_APP_DIR}"
SYNC_MEDIA="${SYNC_MEDIA:-0}"

usage() {
    cat <<'EOF'
Usage: sudo bash deploy/connect_gcp_disk.sh [OPTIONS]

Options:
  --device <path>       Block device path (e.g. /dev/disk/by-id/google-meophim-data).
                        Optional: if omitted and --mountpoint is already mounted,
                        mount is skipped; otherwise non-boot GCP disks are auto-discovered.
  --mountpoint <dir>    Mount directory (default: /var/data/meophim).
                        Pass an existing mountpoint (e.g. /mnt/disks/meophim-data)
                        to bind an already-mounted GCP Persistent Disk without remounting.
  --db-file <path>      Explicit path to SQLite DB file inside the disk.
                        Optional: auto-searches up to depth 3 inside --mountpoint
                        for the largest valid SQLite database (*.sqlite3 / db.sqlite3).
  --app-dir <dir>       MeoPhim repository root (default: auto-detected from script parent).
  --sync-media          Also create <mountpoint>/media and <mountpoint>/hls and persist
                        MEDIA_ROOT_PATH and HLS_OUTPUT_ROOT_PATH into server/.env.
  -h, --help            Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --device)
            [ $# -ge 2 ] || { echo "❌ --device requires a value" >&2; exit 1; }
            DEVICE="$2"
            shift 2
            ;;
        --device=*)
            DEVICE="${1#*=}"
            shift
            ;;
        --mountpoint)
            [ $# -ge 2 ] || { echo "❌ --mountpoint requires a value" >&2; exit 1; }
            MOUNTPOINT="$2"
            shift 2
            ;;
        --mountpoint=*)
            MOUNTPOINT="${1#*=}"
            shift
            ;;
        --db-file)
            [ $# -ge 2 ] || { echo "❌ --db-file requires a value" >&2; exit 1; }
            DB_FILE="$2"
            shift 2
            ;;
        --db-file=*)
            DB_FILE="${1#*=}"
            shift
            ;;
        --app-dir)
            [ $# -ge 2 ] || { echo "❌ --app-dir requires a value" >&2; exit 1; }
            APP_DIR="$2"
            shift 2
            ;;
        --app-dir=*)
            APP_DIR="${1#*=}"
            shift
            ;;
        --sync-media)
            SYNC_MEDIA=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "❌ Unknown argument: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

# Normalize paths (strip trailing slash except root)
MOUNTPOINT="${MOUNTPOINT%/}"
APP_DIR="${APP_DIR%/}"
if [ -z "$MOUNTPOINT" ] || [ "$MOUNTPOINT" = "/" ]; then
    echo "❌ Invalid --mountpoint: refusing to use root '/'" >&2
    exit 1
fi
if [ ! -d "$APP_DIR/server" ]; then
    echo "❌ Invalid --app-dir='$APP_DIR': missing $APP_DIR/server" >&2
    exit 1
fi

# ------------------------------------------------------------------------------
# PRIVILEGE, USER & .ENV HELPERS
# ------------------------------------------------------------------------------
APP_USER="${APP_USER:-${SUDO_USER:-$(stat -c '%U' "$APP_DIR")}}"
APP_HOME="$(getent passwd "$APP_USER" | cut -d: -f6 || true)"
if [ -z "$APP_HOME" ]; then
    if [ "$APP_USER" = "root" ]; then
        APP_HOME="/root"
    else
        APP_HOME="/home/$APP_USER"
    fi
fi

run_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

run_as_app_user() {
    if [ "$(id -u)" -eq 0 ] && [ "$APP_USER" != "root" ]; then
        sudo -u "$APP_USER" -H env "HOME=$APP_HOME" "PATH=$PATH" "$@"
    else
        env "HOME=$APP_HOME" "PATH=$PATH" "$@"
    fi
}

get_env_var() {
    local env_file="$1"
    local key="$2"
    python3 - "$env_file" "$key" <<'PY'
import pathlib, sys
env_path = pathlib.Path(sys.argv[1])
target = sys.argv[2]
if not env_path.is_file():
    sys.exit(0)
val = ""
for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    if k.strip() == target:
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        val = v
sys.stdout.write(val)
PY
}

upsert_env_var() {
    local env_file="$1"
    local key="$2"
    local value="$3"
    python3 - "$env_file" "$key" "$value" <<'PY'
import pathlib, sys
env_path = pathlib.Path(sys.argv[1])
key = sys.argv[2]
value = sys.argv[3].replace("\r", "").replace("\n", "")
env_path.parent.mkdir(parents=True, exist_ok=True)
lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines() if env_path.is_file() else []
out = []
replaced = False
for raw in lines:
    stripped = raw.lstrip()
    if stripped and not stripped.startswith("#") and "=" in stripped:
        k = stripped.split("=", 1)[0].strip()
        if k == key:
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
    out.append(raw)
if not replaced:
    out.append(f"{key}={value}")
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

remove_env_var() {
    local env_file="$1"
    local key="$2"
    [ -f "$env_file" ] || return 0
    python3 - "$env_file" "$key" <<'PY'
import pathlib, sys
env_path = pathlib.Path(sys.argv[1])
key = sys.argv[2]
lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
out = []
removed = False
for raw in lines:
    stripped = raw.lstrip()
    if stripped and not stripped.startswith("#") and "=" in stripped:
        if stripped.split("=", 1)[0].strip() == key:
            removed = True
            continue
    out.append(raw)
if removed:
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

ensure_parent_traverse() {
    local target_path="$1"
    local cur
    cur="$(dirname "$target_path")"
    while [ -n "$cur" ] && [ "$cur" != "/" ]; do
        case "$cur" in
            /mnt|/mnt/*|/var/data|/var/data/*|/srv|/srv/*|/opt|/opt/*)
                if [ -d "$cur" ]; then
                    run_root chmod a+x "$cur" 2>/dev/null || true
                fi
                ;;
        esac
        cur="$(dirname "$cur")"
    done
}

discover_non_boot_disks() {
    local root_src root_pk
    root_src="$(findmnt -n -o SOURCE / 2>/dev/null || true)"
    root_pk=""
    if [ -n "$root_src" ] && [ -b "$root_src" ]; then
        root_pk="$(lsblk -no PKNAME "$root_src" 2>/dev/null | head -n1 || true)"
    fi
    local root_disk=""
    if [ -n "$root_pk" ]; then
        root_disk="/dev/$root_pk"
    elif [ -n "$root_src" ]; then
        root_disk="$root_src"
    fi

    echo "-> Scanning attached non-boot disks (root disk: ${root_disk:-unknown})..."
    if ls /dev/disk/by-id/google-* >/dev/null 2>&1; then
        echo "   GCP /dev/disk/by-id/google-* symlinks:"
        for link in /dev/disk/by-id/google-*; do
            [ -e "$link" ] || continue
            local real
            real="$(readlink -f "$link" 2>/dev/null || echo "$link")"
            local real_pk
            real_pk="$(lsblk -no PKNAME "$real" 2>/dev/null | head -n1 || true)"
            if [ "$real" = "$root_disk" ] || { [ -n "$root_pk" ] && [ "$real_pk" = "$root_pk" ]; }; then
                continue
            fi
            local info
            info="$(lsblk -dnpo SIZE,FSTYPE,UUID,MOUNTPOINT "$real" 2>/dev/null || true)"
            echo "     - $link -> $real  [$info]"
        done
    fi

    echo "   Block devices (lsblk):"
    lsblk -o NAME,TYPE,SIZE,FSTYPE,UUID,MOUNTPOINT 2>/dev/null | sed 's/^/     /' || true

    # Collect unambiguous non-boot candidates that already have a filesystem
    local -a candidates=()
    local -a mounted_candidates=()
    while IFS= read -r dev_line; do
        [ -n "$dev_line" ] || continue
        local d_name d_type d_fstype d_mnt d_pk
        read -r d_name d_type d_fstype d_mnt <<< "$dev_line"
        [ -n "$d_name" ] || continue
        [[ "$d_type" == "disk" || "$d_type" == "part" ]] || continue
        d_pk="$(lsblk -no PKNAME "$d_name" 2>/dev/null | head -n1 || true)"
        if [ "$d_name" = "$root_disk" ] || [ "$d_name" = "$root_src" ] || { [ -n "$root_pk" ] && [ "$d_pk" = "$root_pk" ]; }; then
            continue
        fi
        case "$d_fstype" in
            ""|"swap"|"vfat"|"iso9660"|"squashfs")
                continue
                ;;
        esac
        if [ -n "${d_mnt:-}" ]; then
            mounted_candidates+=("${d_name}:${d_mnt}")
        else
            candidates+=("$d_name")
        fi
    done < <(lsblk -lnpo NAME,TYPE,FSTYPE,MOUNTPOINT 2>/dev/null || true)

    if [ "${#candidates[@]}" -eq 1 ] && [ "${#mounted_candidates[@]}" -eq 0 ]; then
        DEVICE="${candidates[0]}"
        echo "-> Auto-selected single unmounted data device: $DEVICE"
        return 0
    fi

    if [ "${#mounted_candidates[@]}" -eq 1 ] && [ "${#candidates[@]}" -eq 0 ]; then
        local mc="${mounted_candidates[0]}"
        local mc_dev="${mc%%:*}"
        local mc_mnt="${mc#*:}"
        echo ""
        echo "ℹ️  Detected an already-mounted non-boot persistent disk:"
        echo "   Device:     $mc_dev"
        echo "   Mountpoint: $mc_mnt"
        echo "   Re-run with: sudo bash deploy/connect_gcp_disk.sh --mountpoint \"$mc_mnt\""
        exit 1
    fi

    echo ""
    echo "⚠️  Could not unambiguously auto-select a single disk (${#candidates[@]} unmounted, ${#mounted_candidates[@]} mounted)."
    echo "   Please re-run specifying either:"
    echo "     --device /dev/disk/by-id/google-<disk-name> --mountpoint $MOUNTPOINT"
    echo "   or if already mounted:"
    echo "     --mountpoint <existing-mountpoint>"
    exit 1
}

echo "=========================================================================="
echo "💾 MEOPHIM GCP PERSISTENT DISK CONNECTOR (ZERO-DATA-LOSS MODE)"
echo "   APP_DIR:    $APP_DIR"
echo "   APP_USER:   $APP_USER"
echo "   MOUNTPOINT: $MOUNTPOINT"
echo "   DEVICE:     ${DEVICE:-<auto>}"
echo "   DB_FILE:    ${DB_FILE:-<auto-detect>}"
echo "   SYNC_MEDIA: $SYNC_MEDIA"
echo "=========================================================================="

# ------------------------------------------------------------------------------
# STEP 1 & 2: VERIFY OR MOUNT GCP PERSISTENT DISK (NEVER AUTO-FORMAT!)
# ------------------------------------------------------------------------------
echo "=== [1/9] Checking mountpoint & GCP Persistent Disk ==="
if mountpoint -q "$MOUNTPOINT" 2>/dev/null; then
    ACTIVE_SOURCE="$(findmnt -n -o SOURCE --target "$MOUNTPOINT" 2>/dev/null || echo 'unknown')"
    ACTIVE_FSTYPE="$(findmnt -n -o FSTYPE --target "$MOUNTPOINT" 2>/dev/null || echo 'unknown')"
    echo "✅ Mountpoint '$MOUNTPOINT' is already mounted (source=$ACTIVE_SOURCE, fstype=$ACTIVE_FSTYPE). Skipping mount."
else
    if [ -z "$DEVICE" ]; then
        discover_non_boot_disks
    fi

    if [ ! -b "$DEVICE" ]; then
        echo "❌ Block device does not exist: $DEVICE" >&2
        exit 1
    fi

    REAL_DEVICE="$(readlink -f "$DEVICE" 2>/dev/null || echo "$DEVICE")"

    # Check if this device is already mounted elsewhere
    EXISTING_MNT="$(findmnt -n -o TARGET --source "$REAL_DEVICE" 2>/dev/null | head -n1 || true)"
    if [ -n "$EXISTING_MNT" ]; then
        echo "⚠️  Device '$DEVICE' ($REAL_DEVICE) is already mounted at '$EXISTING_MNT'."
        echo "   To bind it safely without remounting, re-run with:"
        echo "     sudo bash deploy/connect_gcp_disk.sh --mountpoint \"$EXISTING_MNT\""
        exit 1
    fi

    # CRITICAL SAFETY RULE #1: NEVER AUTO-FORMAT ANY DISK!
    DISK_FSTYPE="$(run_root blkid -o value -s TYPE "$REAL_DEVICE" 2>/dev/null || true)"
    if [ -z "$DISK_FSTYPE" ]; then
        # Check if user passed a whole disk whose partition actually holds the filesystem
        CHILD_PARTS="$(lsblk -lnpo NAME,TYPE,FSTYPE "$REAL_DEVICE" 2>/dev/null | awk '$2=="part" && $3!="" {print $1 " (" $3 ")"}' || true)"
        echo "==========================================================================" >&2
        echo "⛔ SAFETY STOP: NO FILESYSTEM DETECTED ON $DEVICE ($REAL_DEVICE)" >&2
        echo "   This script NEVER auto-formats disks to guarantee zero data loss." >&2
        if [ -n "$CHILD_PARTS" ]; then
            echo "   Partitions with existing filesystems were found on this disk:" >&2
            printf '%s\n' "$CHILD_PARTS" | sed 's/^/     - /' >&2
            echo "   Re-run with --device <partition_path> (e.g. ${DEVICE}-part1)." >&2
        else
            echo "   If this is a brand-new empty GCP disk and you are 100% sure it has no data," >&2
            echo "   format it manually first, then re-run this script:" >&2
            echo "     sudo mkfs.ext4 -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard \"$DEVICE\"" >&2
        fi
        echo "==========================================================================" >&2
        exit 1
    fi

    echo "-> Verified existing filesystem on $DEVICE ($REAL_DEVICE): fstype=$DISK_FSTYPE"
    run_root mkdir -p "$MOUNTPOINT"
    echo "-> Mounting $DEVICE -> $MOUNTPOINT (options: defaults,nofail,noatime,nodiratime)..."
    run_root mount -o defaults,nofail,noatime,nodiratime "$DEVICE" "$MOUNTPOINT"
    echo "✅ Mounted $DEVICE at $MOUNTPOINT"
fi

# ------------------------------------------------------------------------------
# STEP 3: PERSIST MOUNT IN /etc/fstab (UUID + defaults,nofail,noatime,nodiratime)
# ------------------------------------------------------------------------------
echo "=== [2/9] Persisting mount in /etc/fstab ==="
MOUNT_SOURCE="$(findmnt -n -o SOURCE --target "$MOUNTPOINT" 2>/dev/null || true)"
MOUNT_FSTYPE="$(findmnt -n -o FSTYPE --target "$MOUNTPOINT" 2>/dev/null || true)"
MOUNT_UUID=""
if [ -n "$MOUNT_SOURCE" ] && [ -b "$MOUNT_SOURCE" ]; then
    MOUNT_UUID="$(run_root blkid -o value -s UUID "$MOUNT_SOURCE" 2>/dev/null || true)"
    if [ -z "$MOUNT_FSTYPE" ]; then
        MOUNT_FSTYPE="$(run_root blkid -o value -s TYPE "$MOUNT_SOURCE" 2>/dev/null || true)"
    fi
fi

if [ -n "$MOUNT_UUID" ] && [ -n "$MOUNT_FSTYPE" ]; then
    if awk -v uuid="UUID=${MOUNT_UUID}" -v mp="$MOUNTPOINT" '
        /^[[:space:]]*#/ || NF < 2 { next }
        $1 == uuid || $2 == mp { found = 1 }
        END { exit !found }
    ' /etc/fstab; then
        echo "✅ /etc/fstab already contains an entry for UUID=$MOUNT_UUID or $MOUNTPOINT."
    else
        FSTAB_BAK="/etc/fstab.bak.meophim.$(date +%Y%m%d_%H%M%S)"
        run_root cp /etc/fstab "$FSTAB_BAK"
        FSTAB_ENTRY="UUID=${MOUNT_UUID} ${MOUNTPOINT} ${MOUNT_FSTYPE} defaults,nofail,noatime,nodiratime 0 2"
        echo "-> Appending to /etc/fstab: $FSTAB_ENTRY"
        printf '%s\n' "$FSTAB_ENTRY" | run_root tee -a /etc/fstab >/dev/null
        if ! run_root mount -a; then
            echo "❌ 'mount -a' failed after updating /etc/fstab! Restoring $FSTAB_BAK..." >&2
            run_root cp "$FSTAB_BAK" /etc/fstab
            exit 1
        fi
        echo "✅ /etc/fstab updated and verified via 'mount -a' (backup: $FSTAB_BAK)"
    fi
else
    echo "⚠️  Skipping /etc/fstab update (could not resolve block UUID for source='${MOUNT_SOURCE:-none}')."
fi
run_root systemctl enable --now fstrim.timer 2>/dev/null || true

# ------------------------------------------------------------------------------
# STEP 4: INSPECT / AUTO-DETECT / SAFELY SEED SQLITE DATABASE
# ------------------------------------------------------------------------------
echo "=== [3/9] Inspecting SQLite database on persistent disk ==="
RESOLVED_DB=""

if [ -n "$DB_FILE" ]; then
    RESOLVED_DB="$DB_FILE"
    echo "-> Using explicit --db-file: $RESOLVED_DB"
else
    # Auto-search up to depth 3 inside MOUNTPOINT for the largest valid SQLite file (as root for 770 dirs)
    RESOLVED_DB="$(run_root python3 - "$MOUNTPOINT" <<'PY'
import os, pathlib, sqlite3, sys

mountpoint = pathlib.Path(sys.argv[1])
candidates = []

def is_sqlite_header(p: pathlib.Path) -> bool:
    try:
        with p.open("rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False

def inspect_candidate(p: pathlib.Path):
    has_movies = 0
    for uri in (f"file:{p}?mode=ro", f"file:{p}?mode=ro&immutable=1"):
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5)
            try:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='core_movie'"
                ).fetchone()
                if row:
                    has_movies = 1
                break
            finally:
                conn.close()
        except sqlite3.Error:
            continue
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    # Never discard a file that already passed is_sqlite_header(); keep it so we never overwrite it
    return (has_movies, size, str(p))

for root, dirs, files in os.walk(mountpoint):
    rel = os.path.relpath(root, mountpoint)
    depth = 0 if rel == "." else rel.count(os.sep) + 1
    if depth >= 3:
        dirs[:] = []
    # Skip lost+found and hidden/backup temp folders
    dirs[:] = [d for d in dirs if d not in ("lost+found", ".Trash-0", "backups")]
    for fname in files:
        if not (fname == "db.sqlite3" or fname.endswith(".sqlite3")):
            continue
        if fname.endswith(("-wal", "-shm", "-journal", ".bak", ".tmp")):
            continue
        fpath = pathlib.Path(root) / fname
        if not fpath.is_file() or fpath.is_symlink():
            continue
        if not is_sqlite_header(fpath):
            continue
        meta = inspect_candidate(fpath)
        if meta is not None:
            candidates.append(meta)

if candidates:
    # Prefer DB containing core_movie table, then largest size
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    sys.stdout.write(candidates[0][2])
PY
)"
fi

if [ -n "$RESOLVED_DB" ] && run_root test -f "$RESOLVED_DB"; then
    echo "-> Found SQLite DB on persistent disk: $RESOLVED_DB"
else
    TARGET_DB="${RESOLVED_DB:-$MOUNTPOINT/db.sqlite3}"
    LOCAL_DB="$APP_DIR/server/db.sqlite3"
    RESOLVED_DB="$TARGET_DB"
    run_root mkdir -p "$(dirname "$RESOLVED_DB")"

    # Hard fail-closed guard: NEVER overwrite an existing file on the persistent disk
    if run_root test -e "$RESOLVED_DB"; then
        echo "❌ Refusing to overwrite existing file on persistent disk: $RESOLVED_DB" >&2
        exit 1
    fi

    if run_root test -f "$LOCAL_DB" && ! run_root test -L "$LOCAL_DB" && run_root test -s "$LOCAL_DB"; then
        LOCAL_REAL="$(run_root readlink -f "$LOCAL_DB" 2>/dev/null || echo "$LOCAL_DB")"
        TARGET_REAL="$(run_root readlink -f "$RESOLVED_DB" 2>/dev/null || echo "$RESOLVED_DB")"
        if [ "$LOCAL_REAL" != "$TARGET_REAL" ]; then
            echo "-> Persistent disk has no DB yet; safely cloning $LOCAL_DB -> $RESOLVED_DB via SQLite Backup API (WAL-safe)..."
            TMP_CLONE="${RESOLVED_DB}.init_backup_tmp"
            run_root rm -f "$TMP_CLONE"
            run_root python3 - "$LOCAL_DB" "$TMP_CLONE" <<'PY'
import sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(dst_path, timeout=30)
try:
    with dst:
        src.backup(dst)
    chk = dst.execute("PRAGMA quick_check").fetchone()
    if not chk or chk[0] != "ok":
        raise SystemExit(f"Backup quick_check failed: {chk}")
finally:
    dst.close()
    src.close()
PY
            if run_root test -e "$RESOLVED_DB"; then
                run_root rm -f "$TMP_CLONE"
                echo "❌ Refusing to overwrite existing file created concurrently at $RESOLVED_DB" >&2
                exit 1
            fi
            run_root mv -n "$TMP_CLONE" "$RESOLVED_DB"
            echo "✅ Safely cloned local SQLite DB to persistent disk: $RESOLVED_DB"
        fi
    else
        echo "ℹ️  No existing DB found on persistent disk or local server/; Django migrate will initialize $RESOLVED_DB."
    fi
fi

# Read-only inspection of the resolved DB (if it already exists)
if run_root test -f "$RESOLVED_DB"; then
    echo "-> Read-only SQLite health & inventory report ($RESOLVED_DB):"
    run_root python3 - "$RESOLVED_DB" <<'PY'
import os, pathlib, sqlite3, sys

db_path = pathlib.Path(sys.argv[1])
size_mb = db_path.stat().st_size / (1024 * 1024)
wal_path = pathlib.Path(str(db_path) + "-wal")
wal_mb = (wal_path.stat().st_size / (1024 * 1024)) if wal_path.is_file() else 0.0

conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=15)
try:
    qc = conn.execute("PRAGMA quick_check").fetchone()
    qc_status = qc[0] if qc else "unknown"
    has_movie = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='core_movie'"
    ).fetchone()
    total_movies = 0
    published_movies = 0
    if has_movie:
        total_movies = conn.execute("SELECT COUNT(*) FROM core_movie").fetchone()[0]
        cols = {r[1] for r in conn.execute("PRAGMA table_info(core_movie)").fetchall()}
        if "is_published" in cols:
            published_movies = conn.execute(
                "SELECT COUNT(*) FROM core_movie WHERE is_published = 1"
            ).fetchone()[0]
    print(f"   - File size:        {size_mb:.2f} MB (WAL: {wal_mb:.2f} MB)")
    print(f"   - PRAGMA quick_check: {qc_status}")
    print(f"   - core_movie total: {total_movies} (is_published=1: {published_movies})")
    if qc_status != "ok":
        print("❌ SQLite PRAGMA quick_check FAILED! Aborting to protect data.", file=sys.stderr)
        sys.exit(1)
finally:
    conn.close()
PY
fi

# ------------------------------------------------------------------------------
# STEP 5: SINGLE SOURCE OF TRUTH (server/.env) & OPTIONAL MEDIA/HLS SYNC
# ------------------------------------------------------------------------------
echo "=== [4/9] Updating Single Source of Truth (server/.env) ==="
SERVER_ENV="$APP_DIR/server/.env"
ROOT_ENV="$APP_DIR/.env"

if [ ! -f "$SERVER_ENV" ]; then
    if [ -f "$APP_DIR/server/.env.example" ]; then
        cp "$APP_DIR/server/.env.example" "$SERVER_ENV"
    else
        touch "$SERVER_ENV"
    fi
fi

upsert_env_var "$SERVER_ENV" "SQLITE_PATH" "$RESOLVED_DB"
echo "✅ Set SQLITE_PATH=$RESOLVED_DB in $SERVER_ENV"

if [ -f "$ROOT_ENV" ]; then
    OLD_ROOT_SQLITE="$(get_env_var "$ROOT_ENV" "SQLITE_PATH")"
    if [ -n "$OLD_ROOT_SQLITE" ]; then
        remove_env_var "$ROOT_ENV" "SQLITE_PATH"
        echo "✅ Removed conflicting SQLITE_PATH ('$OLD_ROOT_SQLITE') from $ROOT_ENV"
    fi
fi

if [ "$SYNC_MEDIA" -eq 1 ]; then
    MEDIA_DISK_DIR="$MOUNTPOINT/media"
    HLS_DISK_DIR="$MOUNTPOINT/hls"
    run_root mkdir -p "$MEDIA_DISK_DIR" "$HLS_DISK_DIR"
    run_root chown -R "$APP_USER:www-data" "$MEDIA_DISK_DIR" "$HLS_DISK_DIR"
    run_root chmod 775 "$MEDIA_DISK_DIR" "$HLS_DISK_DIR"
    upsert_env_var "$SERVER_ENV" "MEDIA_ROOT_PATH" "$MEDIA_DISK_DIR"
    upsert_env_var "$SERVER_ENV" "HLS_OUTPUT_ROOT_PATH" "$HLS_DISK_DIR"
    # Safely symlink server/static/hls -> persistent disk HLS dir so Nginx /static/hls/ serves directly
    LOCAL_HLS_DIR="$APP_DIR/server/static/hls"
    run_root mkdir -p "$APP_DIR/server/static"
    if [ ! -e "$LOCAL_HLS_DIR" ] && [ ! -L "$LOCAL_HLS_DIR" ]; then
        run_root ln -s "$HLS_DISK_DIR" "$LOCAL_HLS_DIR"
    elif [ -d "$LOCAL_HLS_DIR" ] && [ ! -L "$LOCAL_HLS_DIR" ] && [ -z "$(ls -A "$LOCAL_HLS_DIR" 2>/dev/null || true)" ]; then
        run_root rmdir "$LOCAL_HLS_DIR" && run_root ln -s "$HLS_DISK_DIR" "$LOCAL_HLS_DIR"
    fi
    echo "✅ Enabled --sync-media: MEDIA_ROOT_PATH=$MEDIA_DISK_DIR, HLS_OUTPUT_ROOT_PATH=$HLS_DISK_DIR"
fi

run_root chown "$APP_USER:www-data" "$SERVER_ENV"
run_root chmod 640 "$SERVER_ENV"

# ------------------------------------------------------------------------------
# STEP 6: WAL-SAFE PERMISSIONS ON PERSISTENT DISK & DB FILES
# ------------------------------------------------------------------------------
echo "=== [5/9] Enforcing WAL-safe permissions ==="
DB_PARENT_DIR="$(dirname "$RESOLVED_DB")"
ensure_parent_traverse "$MOUNTPOINT"
ensure_parent_traverse "$DB_PARENT_DIR"

run_root chown "$APP_USER:www-data" "$MOUNTPOINT"
run_root chmod 770 "$MOUNTPOINT"

if [ "$DB_PARENT_DIR" != "$MOUNTPOINT" ]; then
    run_root mkdir -p "$DB_PARENT_DIR"
    run_root chown "$APP_USER:www-data" "$DB_PARENT_DIR"
    run_root chmod 770 "$DB_PARENT_DIR"
fi

for f in "$RESOLVED_DB" "${RESOLVED_DB}-wal" "${RESOLVED_DB}-shm" "${RESOLVED_DB}-journal"; do
    if [ -e "$f" ]; then
        run_root chown "$APP_USER:www-data" "$f"
        run_root chmod 660 "$f"
    fi
done
echo "✅ Permissions enforced: dir=770 ($APP_USER:www-data), db*=660"

# ------------------------------------------------------------------------------
# STEP 7: SAFE NON-DESTRUCTIVE DJANGO MIGRATIONS
# ------------------------------------------------------------------------------
echo "=== [6/9] Running non-destructive Django migrations ==="
VENV_PYTHON="$APP_DIR/server/.venv/bin/python"
if [ ! -x "$VENV_PYTHON" ]; then
    echo "❌ Backend virtualenv not found at $VENV_PYTHON. Run deploy/gcp_deploy.sh or deploy/quick_update.sh first." >&2
    exit 1
fi

run_as_app_user env "SQLITE_PATH=$RESOLVED_DB" "$VENV_PYTHON" "$APP_DIR/server/manage.py" migrate --noinput

# Re-assert WAL/SHM permissions after migrations
for f in "$RESOLVED_DB" "${RESOLVED_DB}-wal" "${RESOLVED_DB}-shm" "${RESOLVED_DB}-journal"; do
    if [ -e "$f" ]; then
        run_root chown "$APP_USER:www-data" "$f"
        run_root chmod 660 "$f"
    fi
done
echo "✅ Migrations applied cleanly to $RESOLVED_DB"

# ------------------------------------------------------------------------------
# STEP 8: SYSTEMD BOOT-ORDER PROTECTION (RequiresMountsFor=)
# ------------------------------------------------------------------------------
echo "=== [7/9] Installing systemd drop-in overrides (RequiresMountsFor=$MOUNTPOINT) ==="
MANAGED_UNITS=(
    "meophim-backend.service"
    "meophim-realtime.service"
    "meophim-celery.service"
    "meophim-celery-beat.service"
    "meophim-hero-scan.service"
)
INSTALLED_UNITS=()

for unit in "${MANAGED_UNITS[@]}"; do
    if [ -f "/etc/systemd/system/$unit" ] || [ -f "/lib/systemd/system/$unit" ] || systemctl cat "$unit" >/dev/null 2>&1; then
        DROPIN_DIR="/etc/systemd/system/${unit}.d"
        DROPIN_FILE="${DROPIN_DIR}/10-gcp-disk.conf"
        run_root mkdir -p "$DROPIN_DIR"
        run_root tee "$DROPIN_FILE" >/dev/null <<EOF
[Unit]
After=local-fs.target
RequiresMountsFor=$MOUNTPOINT

[Service]
Environment="SQLITE_PATH=$RESOLVED_DB"
EOF
        INSTALLED_UNITS+=("$unit")
        echo "-> Installed drop-in: $DROPIN_FILE"
    fi
done

run_root systemctl daemon-reload
echo "✅ systemd daemon reloaded (${#INSTALLED_UNITS[@]} unit drop-ins configured)"

# ------------------------------------------------------------------------------
# STEP 9: FLUSH STALE REDIS CACHE, RESTART SERVICES & LIVE VERIFICATION
# ------------------------------------------------------------------------------
echo "=== [8/9] Flushing stale Redis cache & restarting services ==="
REDIS_URL_VAL="$(get_env_var "$SERVER_ENV" "REDIS_URL")"
REDIS_DB_IDX="1"
if [[ "$REDIS_URL_VAL" =~ /([0-9]+)$ ]]; then
    REDIS_DB_IDX="${BASH_REMATCH[1]}"
fi
if command -v redis-cli >/dev/null 2>&1; then
    if redis-cli -n "$REDIS_DB_IDX" FLUSHDB >/dev/null 2>&1; then
        echo "✅ Flushed Redis cache DB $REDIS_DB_IDX"
    else
        echo "⚠️  redis-cli FLUSHDB skipped (Redis unreachable or auth-protected)"
    fi
fi
# Also clear Django configured cache backend directly
run_as_app_user env "SQLITE_PATH=$RESOLVED_DB" "$VENV_PYTHON" "$APP_DIR/server/manage.py" shell -c \
    "from django.core.cache import cache; cache.clear(); print('✅ Django cache cleared')" 2>/dev/null || true

for unit in "${INSTALLED_UNITS[@]}"; do
    case "$unit" in
        meophim-backend.service|meophim-realtime.service)
            run_root systemctl restart "$unit"
            echo "-> Restarted $unit"
            ;;
        meophim-celery.service|meophim-celery-beat.service)
            if systemctl is-enabled "$unit" >/dev/null 2>&1 || systemctl is-active "$unit" >/dev/null 2>&1; then
                run_root systemctl restart "$unit"
                echo "-> Restarted $unit"
            fi
            ;;
        meophim-hero-scan.service)
            # Oneshot timer-triggered unit: do not block waiting on a full batch scan
            ;;
    esac
done

echo "=== [9/9] Storage diagnostic (check_storage) & Live API verification ==="
if run_as_app_user env "SQLITE_PATH=$RESOLVED_DB" "$VENV_PYTHON" "$APP_DIR/server/manage.py" help check_storage >/dev/null 2>&1; then
    run_as_app_user env "SQLITE_PATH=$RESOLVED_DB" "$VENV_PYTHON" "$APP_DIR/server/manage.py" check_storage
else
    echo "ℹ️  manage.py check_storage command not installed yet; skipping."
fi

API_URL="http://127.0.0.1:8000/api/movies/dashboard-curated/"
API_OK=0
API_BODY=""
API_TMP="$(mktemp)"
trap 'rm -f "$API_TMP"' EXIT
for _ in $(seq 1 15); do
    API_CODE="$(curl -s -o "$API_TMP" -w "%{http_code}" --max-time 5 "$API_URL" 2>/dev/null || echo "000")"
    if [ "$API_CODE" = "200" ]; then
        API_OK=1
        API_BODY="$(cat "$API_TMP" 2>/dev/null || true)"
        break
    fi
    sleep 1
done
rm -f "$API_TMP"

if [ "$API_OK" -eq 1 ]; then
    echo "✅ Live API check PASSED (HTTP 200): $API_URL"
    python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.read())
    if isinstance(data, dict):
        summary = {k: (len(v) if isinstance(v, list) else type(v).__name__) for k, v in data.items()}
        print("   Response summary:", summary)
    elif isinstance(data, list):
        print(f"   Response list length: {len(data)}")
except Exception as exc:
    print("   (Non-JSON or partial response:", exc, ")")
' <<< "$API_BODY"
else
    echo "⚠️  Live API check did not return HTTP 200 on $API_URL (last code: ${API_CODE:-000})."
    echo "   Check backend logs: sudo journalctl -u meophim-backend -n 30 --no-pager"
    exit 1
fi

echo "=========================================================================="
echo "✅ GCP PERSISTENT DISK CONNECTED & VERIFIED (ZERO DATA LOSS)"
echo "   Mountpoint:  $MOUNTPOINT"
echo "   SQLITE_PATH: $RESOLVED_DB"
echo "   Env file:    $SERVER_ENV"
echo "=========================================================================="
