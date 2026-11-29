#!/usr/bin/env bash
# ==============================================================================
# MEOPHIM ENTERPRISE - IDEMPOTENT ZERO-TRUST DEPLOYMENT SCRIPT
# Usage: sudo bash deploy/gcp_deploy.sh [--role=all|core|edge] [--edge-ip=IP]
#   --role=core : PostgreSQL 16, PgBouncer, Django Admin (127.0.0.1:8001), Backup
#   --role=edge : Nginx, Next.js Standalone, Redis, Public API, Clean M3U8 Proxy
#   --role=all  : Single-VPS All-In-One Mode (Default)
# ==============================================================================
set -euo pipefail

ROLE="all"
EDGE_IP=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --role=*)
            ROLE="${1#*=}"
            shift
            ;;
        --edge-ip=*)
            EDGE_IP="${1#*=}"
            shift
            ;;
        -h|--help)
            echo "Usage: sudo bash deploy/gcp_deploy.sh [--role=all|core|edge] [--edge-ip=<IP>]"
            exit 0
            ;;
        *)
            echo "❌ Unknown argument: $1"
            exit 1
            ;;
    esac
done

case "$ROLE" in
    all|core|edge) ;;
    *)
        echo "❌ Invalid --role='$ROLE'. Expected one of: all, core, edge."
        exit 1
        ;;
esac

# ------------------------------------------------------------------------------
# DYNAMIC PATH, USER & PRIVILEGE HELPERS (ZERO HARDCODED PATHS / IPS / USERS)
# ------------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_USER="${SUDO_USER:-$(stat -c '%U' "$APP_DIR")}"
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

# Safe .env reader (handles quotes, ignores comments, no shell eval)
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

# Safe .env upserter (no sed delimiter breakage on /, &, |, $, quotes)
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

is_valid_secret() {
    local val="${1:-}"
    local min_len="${2:-32}"
    python3 - "$val" "$min_len" <<'PY'
import re, sys
val = (sys.argv[1] or "").strip()
min_len = int(sys.argv[2])
if len(val) < min_len:
    sys.exit(1)
if re.match(r"^(?:replace_with_|change[-_]?me|placeholder|your[-_]?(?:secret|revalidate)|default[-_]?secret|insecure|example|django-insecure-)", val, re.I):
    sys.exit(1)
sys.exit(0)
PY
}

normalize_bool_str() {
    local raw="${1:-}"
    local fallback="${2:-true}"
    case "${raw,,}" in
        true|1|yes|on) printf 'true' ;;
        false|0|no|off) printf 'false' ;;
        *) printf '%s' "$fallback" ;;
    esac
}

is_usable_cdn_url() {
    local val="${1:-}"
    [ -n "$val" ] || return 1
    case "${val,,}" in
        *cdn.yourdomain.com*) return 1 ;;
    esac
    return 0
}

# Configure single-instance Redis with volatile-lru so only TTL cache keys (DB 0) can evict,
# while persistent/no-TTL keys in DB 1 (locks/JWT), DB 2 (Celery broker), DB 3 (WT), DB 4 (results) are preserved.
configure_redis_volatile_lru() {
    local redis_conf="/etc/redis/redis.conf"
    if [ -f "$redis_conf" ]; then
        local changed
        changed="$(run_root python3 - "$redis_conf" <<'PY'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1])
orig = p.read_text(encoding="utf-8", errors="ignore")
lines = orig.splitlines()
out = []
saw_maxmem = False
saw_policy = False
for raw in lines:
    if re.match(r"^\s*maxmemory\s+\S+", raw):
        out.append(raw)
        saw_maxmem = True
    elif re.match(r"^\s*#\s*maxmemory\s+<bytes>\s*$", raw) and not saw_maxmem:
        out.append("maxmemory 256mb")
        saw_maxmem = True
    elif re.match(r"^\s*#?\s*maxmemory-policy\s+", raw):
        if not saw_policy:
            out.append("maxmemory-policy volatile-lru")
            saw_policy = True
    else:
        out.append(raw)
if not saw_maxmem:
    out.append("maxmemory 256mb")
if not saw_policy:
    out.append("maxmemory-policy volatile-lru")
new_text = "\n".join(out) + "\n"
if new_text != orig:
    p.write_text(new_text, encoding="utf-8")
    sys.stdout.write("1")
else:
    sys.stdout.write("0")
PY
)"
        if [ "$changed" = "1" ]; then
            run_root systemctl restart redis-server >/dev/null 2>&1 || true
        fi
    fi
    if command -v redis-cli >/dev/null 2>&1; then
        redis-cli CONFIG SET maxmemory-policy volatile-lru >/dev/null 2>&1 || true
    fi
}

# Enforce isolated Redis DB indices (0=cache, 1=core/security, 2=celery broker, 3=WT reserved, 4=celery results)
ensure_local_redis_db_isolation() {
    local env_file="$1"
    python3 - "$env_file" <<'PY'
import pathlib, re, sys
env_path = pathlib.Path(sys.argv[1])
targets = {
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "REDIS_CACHE_URL": "redis://127.0.0.1:6379/0",
    "REDIS_CORE_URL": "redis://127.0.0.1:6379/1",
    "CELERY_BROKER_URL": "redis://127.0.0.1:6379/2",
    "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6379/4",
}
local_redis_re = re.compile(r"^redis://(?:127\.0\.0\.1|localhost):6379(?:/[0-9]+)?/?$")
lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines() if env_path.is_file() else []
existing = {}
for raw in lines:
    s = raw.strip()
    if not s or s.startswith("#") or "=" not in s:
        continue
    k, v = s.split("=", 1)
    k = k.strip()
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        v = v[1:-1]
    existing[k] = v

updates = {}
for k, desired in targets.items():
    cur = existing.get(k, "")
    if not cur or local_redis_re.match(cur):
        if cur != desired:
            updates[k] = desired

if updates:
    out = []
    seen = set()
    for raw in lines:
        s = raw.lstrip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                if k not in seen:
                    out.append(f"{k}={updates[k]}")
                    seen.add(k)
                continue
        out.append(raw)
    for k, val in updates.items():
        if k not in seen:
            out.append(f"{k}={val}")
            seen.add(k)
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

detect_public_ip() {
    local ip=""
    ip="$(curl -4 -fsS --max-time 3 -H "Metadata-Flavor: Google" \
        "http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip" 2>/dev/null || true)"
    if [[ ! "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        ip="$(curl -4 -fsS --max-time 5 "https://api.ipify.org" 2>/dev/null || true)"
    fi
    if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        printf '%s' "$ip"
    fi
}

merge_hosts_and_csrf() {
    local env_file="$1"
    local public_ip="$2"
    python3 - "$env_file" "$public_ip" <<'PY'
import ipaddress, pathlib, sys
from urllib.parse import urlparse

env_path = pathlib.Path(sys.argv[1])
public_ip = sys.argv[2].strip()

def is_public_ipv4(host: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(host)
        return not addr.is_loopback
    except ValueError:
        return False

def parse_env(path: pathlib.Path):
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()

def get_val(lines, key):
    val = ""
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        if k.strip() == key:
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            val = v
    return val

def set_val(lines, key, value):
    out = []
    replaced = False
    for raw in lines:
        s = raw.lstrip()
        if s and not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == key:
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
        out.append(raw)
    if not replaced:
        out.append(f"{key}={value}")
    return out

lines = parse_env(env_path)

# Merge ALLOWED_HOSTS: preserve custom domains, replace stale non-loopback IPv4 when public_ip is known
base_hosts = [
    "meophim.net",
    "www.meophim.net",
    "meophim.vip",
    "www.meophim.vip",
    "localhost",
    "127.0.0.1",
]
existing_hosts = [h.strip() for h in get_val(lines, "ALLOWED_HOSTS").split(",") if h.strip()]
merged_hosts = []
for h in base_hosts + existing_hosts + ([public_ip] if public_ip else []):
    if public_ip and is_public_ipv4(h) and h != public_ip:
        continue
    if h not in merged_hosts:
        merged_hosts.append(h)
lines = set_val(lines, "ALLOWED_HOSTS", ",".join(merged_hosts))

# Merge CSRF_TRUSTED_ORIGINS: preserve custom origins, replace stale IPv4 origins when public_ip is known
base_origins = [
    "https://meophim.net",
    "https://www.meophim.net",
    "https://meophim.vip",
    "https://www.meophim.vip",
]
existing_origins = [o.strip() for o in get_val(lines, "CSRF_TRUSTED_ORIGINS").split(",") if o.strip()]
ip_origins = [f"http://{public_ip}", f"https://{public_ip}"] if public_ip else []
merged_origins = []
for origin in base_origins + existing_origins + ip_origins:
    parsed = urlparse(origin)
    host = (parsed.hostname or "").strip()
    if public_ip and host and is_public_ipv4(host) and host != public_ip:
        continue
    if origin not in merged_origins:
        merged_origins.append(origin)
lines = set_val(lines, "CSRF_TRUSTED_ORIGINS", ",".join(merged_origins))

env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
}

wait_for_http() {
    local url="$1"
    local label="$2"
    local timeout="${3:-20}"
    local elapsed=0
    while [ "$elapsed" -lt "$timeout" ]; do
        if curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
            echo "✅ Health Check OK: ${label} (${url})"
            return 0
        fi
        sleep 1
        elapsed=$((elapsed + 1))
    done
    return 1
}

echo "=========================================================================="
echo "🚀 MEOPHIM ZERO-TRUST DEPLOY | ROLE=${ROLE} | USER=${APP_USER} | DIR=${APP_DIR}"
echo "=========================================================================="

# ------------------------------------------------------------------------------
# 1. ANTI-ENOSPC GUARD & SYSTEM RESOURCES
# ------------------------------------------------------------------------------
echo "=== [1/8] Checking disk space, swap & log retention ==="
AVAILABLE_DISK_KB=$(df "$APP_DIR" | tail -1 | awk '{print $4}')
if [ "$AVAILABLE_DISK_KB" -lt 3000000 ]; then
    echo "❌ ERROR: Less than 3GB free disk space. Aborting to prevent ENOSPC."
    exit 1
fi

TOTAL_MEM_MB=$(free -m | awk '/^Mem:/{print $2}')
if [ "$TOTAL_MEM_MB" -lt 2000 ] && [ ! -f /swapfile ]; then
    echo "Creating 2GB swapfile for low-memory VPS..."
    run_root fallocate -l 2G /swapfile || run_root dd if=/dev/zero of=/swapfile bs=1M count=2048
    run_root chmod 600 /swapfile
    run_root mkswap /swapfile
    run_root swapon /swapfile
    if ! grep -q '^/swapfile ' /etc/fstab 2>/dev/null; then
        echo '/swapfile none swap sw 0 0' | run_root tee -a /etc/fstab >/dev/null
    fi
fi

run_root mkdir -p /etc/systemd/journald.conf.d/
run_root tee /etc/systemd/journald.conf.d/size-limit.conf >/dev/null <<'EOF'
[Journal]
SystemMaxUse=100M
SystemMaxFileSize=20M
EOF
run_root systemctl restart systemd-journald

run_root tee /etc/logrotate.d/meophim-logs >/dev/null <<EOF
$APP_DIR/logs/*.log {
    daily
    missingok
    rotate 3
    size 20M
    compress
    delaycompress
    notifempty
    copytruncate
    create 0640 $APP_USER www-data
}
EOF

# ------------------------------------------------------------------------------
# 2. SYSTEM DEPENDENCIES BY ROLE
# ------------------------------------------------------------------------------
echo "=== [2/8] Installing system dependencies ==="
run_root apt-get update
run_root apt-get install -y python3-pip python3-venv python3-dev build-essential libpq-dev git curl ufw fail2ban redis-server
run_root systemctl enable --now redis-server
configure_redis_volatile_lru

if [ "$ROLE" = "core" ] || [ "$ROLE" = "all" ]; then
    run_root apt-get install -y postgresql postgresql-contrib pgbouncer
    run_root systemctl enable --now postgresql
fi

if [ "$ROLE" = "edge" ] || [ "$ROLE" = "all" ]; then
    run_root apt-get install -y nginx
    if ! command -v node >/dev/null 2>&1; then
        if [ "$(id -u)" -eq 0 ]; then
            curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
        else
            curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
        fi
        run_root apt-get install -y nodejs
    fi
    if ! command -v pm2 >/dev/null 2>&1; then
        run_root npm install -g pm2
    fi
fi

# ------------------------------------------------------------------------------
# 3. UFW FIREWALL HARDENING
# ------------------------------------------------------------------------------
echo "=== [3/8] Configuring UFW firewall ==="
run_root ufw default deny incoming
run_root ufw default allow outgoing
run_root ufw allow 22/tcp

if [ "$ROLE" = "core" ]; then
    if [ -n "$EDGE_IP" ]; then
        run_root ufw allow from "$EDGE_IP" to any port 6432 proto tcp
    else
        echo "❌ SECURITY ERROR (Fail-Closed): --role=core requires --edge-ip=<EDGE_IP>. Refusing to expose port 6432 publicly."
        exit 1
    fi
elif [ "$ROLE" = "edge" ] || [ "$ROLE" = "all" ]; then
    run_root ufw allow 80/tcp
    run_root ufw allow 443/tcp
fi
run_root ufw --force enable

# ------------------------------------------------------------------------------
# 4. IDEMPOTENT ENVIRONMENT MANAGEMENT (BACKEND server/.env)
# ------------------------------------------------------------------------------
echo "=== [4/8] Managing backend server/.env (idempotent & zero-hardcode) ==="
SERVER_ENV="$APP_DIR/server/.env"
SERVER_ENV_EXAMPLE="$APP_DIR/server/.env.example"

if [ ! -f "$SERVER_ENV" ]; then
    if [ -f "$SERVER_ENV_EXAMPLE" ]; then
        cp "$SERVER_ENV_EXAMPLE" "$SERVER_ENV"
    else
        touch "$SERVER_ENV"
    fi
fi

CURRENT_SECRET_KEY="$(get_env_var "$SERVER_ENV" "DJANGO_SECRET_KEY")"
NEEDS_SECRET_KEY=0
if [ -z "$CURRENT_SECRET_KEY" ] || [ "${#CURRENT_SECRET_KEY}" -lt 32 ]; then
    NEEDS_SECRET_KEY=1
else
    case "$CURRENT_SECRET_KEY" in
        REPLACE_WITH_*|change_me*|django-insecure-*)
            NEEDS_SECRET_KEY=1
            ;;
    esac
fi
if [ "$NEEDS_SECRET_KEY" -eq 1 ]; then
    NEW_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
    upsert_env_var "$SERVER_ENV" "DJANGO_SECRET_KEY" "$NEW_SECRET_KEY"
    echo "-> Generated cryptographic DJANGO_SECRET_KEY in server/.env"
fi

CURRENT_TURNSTILE_SECRET="$(get_env_var "$SERVER_ENV" "TURNSTILE_SECRET_KEY")"
if [ -z "$CURRENT_TURNSTILE_SECRET" ]; then
    CANDIDATE_TURNSTILE_SECRET="${TURNSTILE_SECRET_KEY:-}"
    if [ -z "$CANDIDATE_TURNSTILE_SECRET" ] && [ -t 0 ]; then
        read -rs -p "Enter TURNSTILE_SECRET_KEY (leave blank to configure later): " CANDIDATE_TURNSTILE_SECRET
        echo ""
    fi
    if [ -n "$CANDIDATE_TURNSTILE_SECRET" ]; then
        upsert_env_var "$SERVER_ENV" "TURNSTILE_SECRET_KEY" "$CANDIDATE_TURNSTILE_SECRET"
        echo "-> Saved TURNSTILE_SECRET_KEY into server/.env"
    fi
fi

if [ -z "$(get_env_var "$SERVER_ENV" "TURNSTILE_ENABLED")" ]; then
    upsert_env_var "$SERVER_ENV" "TURNSTILE_ENABLED" "true"
fi
if [ -z "$(get_env_var "$SERVER_ENV" "TURNSTILE_ALLOWED_HOSTNAMES")" ]; then
    upsert_env_var "$SERVER_ENV" "TURNSTILE_ALLOWED_HOSTNAMES" "meophim.net,www.meophim.net,meophim.vip,www.meophim.vip"
fi

ROOT_ENV="$APP_DIR/.env"
CLIENT_ENV_PROD="$APP_DIR/client/.env.production"

resolve_or_generate_secret() {
    local key="$1"
    local min_len="${2:-32}"
    local shell_val="${!key:-}"
    local cand=""
    for cand in \
        "$shell_val" \
        "$(get_env_var "$SERVER_ENV" "$key")" \
        "$(get_env_var "$ROOT_ENV" "$key")" \
        "$(get_env_var "$CLIENT_ENV_PROD" "$key")"; do
        if is_valid_secret "$cand" "$min_len"; then
            printf '%s' "$cand"
            return 0
        fi
    done
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
}

REVALIDATE_SECRET_VAL="$(resolve_or_generate_secret "REVALIDATE_SECRET" 16)"
INTERNAL_SYNC_SECRET_VAL="$(resolve_or_generate_secret "INTERNAL_SYNC_SECRET" 32)"
upsert_env_var "$SERVER_ENV" "REVALIDATE_SECRET" "$REVALIDATE_SECRET_VAL"
upsert_env_var "$SERVER_ENV" "INTERNAL_SYNC_SECRET" "$INTERNAL_SYNC_SECRET_VAL"
echo "-> Synced REVALIDATE_SECRET & INTERNAL_SYNC_SECRET in server/.env"

# Shared local Redis with isolated DB indices:
#   DB 0: Public API/page/HLS cache (TTL keys, safe under volatile-lru)
#   DB 1: Security, JWT blacklist, locks & telemetry
#   DB 2: Celery broker queue
#   DB 3: Reserved for Watch Together (WT_REDIS_URL)
#   DB 4: Celery task results
ensure_local_redis_db_isolation "$SERVER_ENV"

# Zero-Proxy defaults for GCP Singapore VPS (prevent upstream VN movie CDN blocking/throttling)
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_PROXY_HLS")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_PROXY_HLS" "False"
fi
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_PROXY_IMAGES")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_PROXY_IMAGES" "False"
fi
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_HLS_SEGMENT_MODE")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_HLS_SEGMENT_MODE" "direct"
fi

PUBLIC_IP="$(detect_public_ip)"
if [ -n "$PUBLIC_IP" ]; then
    echo "-> Detected public IPv4: $PUBLIC_IP"
else
    echo "-> Public IPv4 unavailable (offline/restricted metadata); preserving domain allowlists."
fi
merge_hosts_and_csrf "$SERVER_ENV" "$PUBLIC_IP"
upsert_env_var "$SERVER_ENV" "SERVER_ROLE" "$ROLE"

run_root chown "$APP_USER:www-data" "$SERVER_ENV"
run_root chmod 640 "$SERVER_ENV"

# ------------------------------------------------------------------------------
# 5. BACKEND PYTHON VENV, MIGRATIONS & SYSTEMD SERVICE
# ------------------------------------------------------------------------------
echo "=== [5/8] Setting up Django Backend & meophim-backend.service ==="
run_root mkdir -p \
    "$APP_DIR/logs" \
    "$APP_DIR/server/logs" \
    "$APP_DIR/server/staticfiles" \
    "$APP_DIR/server/static/images" \
    "$APP_DIR/server/static/hls" \
    "$APP_DIR/server/media"

run_root chown -R "$APP_USER:www-data" "$APP_DIR/server" "$APP_DIR/logs"
run_root chmod -R 775 "$APP_DIR/server/static/images" "$APP_DIR/server/static/hls" "$APP_DIR/server/media"
run_root chmod 640 "$SERVER_ENV"
[ -f "$APP_DIR/.env" ] && run_root chmod 640 "$APP_DIR/.env"
[ -f "$APP_DIR/server/.secret_key" ] && run_root chmod 640 "$APP_DIR/server/.secret_key"

# Detect external SQLite path (matches deploy/quick_update.sh) and enforce WAL-safe permissions
RESOLVED_SQLITE_PATH="${SQLITE_PATH:-}"
if [ -z "$RESOLVED_SQLITE_PATH" ]; then
    RESOLVED_SQLITE_PATH="$(get_env_var "$SERVER_ENV" "SQLITE_PATH")"
fi
if [ -z "$RESOLVED_SQLITE_PATH" ] && [ -f "$APP_DIR/.env" ]; then
    RESOLVED_SQLITE_PATH="$(get_env_var "$APP_DIR/.env" "SQLITE_PATH")"
fi
if [ -z "$RESOLVED_SQLITE_PATH" ] && [ -L "$APP_DIR/server/db.sqlite3" ]; then
    RESOLVED_SQLITE_PATH="$(readlink -f "$APP_DIR/server/db.sqlite3" 2>/dev/null || true)"
fi
if [ -z "$RESOLVED_SQLITE_PATH" ]; then
    if [ -d "/var/data/meophim" ]; then
        RESOLVED_SQLITE_PATH="/var/data/meophim/db.sqlite3"
    elif [ -d "/var/data/trumphim" ]; then
        RESOLVED_SQLITE_PATH="/var/data/trumphim/db.sqlite3"
    else
        for mnt_db in /mnt/disks/*/db.sqlite3; do
            if [ -f "$mnt_db" ]; then
                RESOLVED_SQLITE_PATH="$mnt_db"
                break
            fi
        done
    fi
fi

fix_sqlite_permissions() {
    local target_dir="$1"
    local db_basename="${2:-db.sqlite3}"
    local dir_mode="${3:-770}"
    case "$target_dir" in
        ""|"/"|"/var"|"/var/data"|"/tmp"|"/etc"|"/home"|"/root")
            return 0
            ;;
    esac
    if [ -d "$target_dir" ]; then
        run_root chown "$APP_USER:www-data" "$target_dir"
        run_root chmod "$dir_mode" "$target_dir"
        for db_file in "$target_dir"/db.sqlite3* "$target_dir"/"${db_basename}"*; do
            if [ -e "$db_file" ]; then
                run_root chown "$APP_USER:www-data" "$db_file"
                run_root chmod 660 "$db_file"
            fi
        done
    fi
}

fix_sqlite_permissions "$APP_DIR/server" "db.sqlite3" "775"
[ -d "/var/data/meophim" ] && fix_sqlite_permissions "/var/data/meophim" "db.sqlite3" "770"
[ -d "/var/data/trumphim" ] && fix_sqlite_permissions "/var/data/trumphim" "db.sqlite3" "770"
if [ -n "$RESOLVED_SQLITE_PATH" ]; then
    case "$RESOLVED_SQLITE_PATH" in
        "~/"*) RESOLVED_SQLITE_PATH="${HOME}/${RESOLVED_SQLITE_PATH#~/}" ;;
    esac
    SQLITE_PARENT_DIR="$(dirname "$RESOLVED_SQLITE_PATH")"
    SQLITE_BASENAME="$(basename "$RESOLVED_SQLITE_PATH")"
    run_root mkdir -p "$SQLITE_PARENT_DIR"
    case "$SQLITE_PARENT_DIR" in
        /mnt/disks/*) run_root chmod a+x /mnt /mnt/disks 2>/dev/null || true ;;
        /var/data/*)  run_root chmod a+x /var/data 2>/dev/null || true ;;
    esac
    if [ "$SQLITE_PARENT_DIR" = "$APP_DIR/server" ]; then
        fix_sqlite_permissions "$SQLITE_PARENT_DIR" "$SQLITE_BASENAME" "775"
    else
        fix_sqlite_permissions "$SQLITE_PARENT_DIR" "$SQLITE_BASENAME" "770"
    fi
    upsert_env_var "$SERVER_ENV" "SQLITE_PATH" "$RESOLVED_SQLITE_PATH"
    run_root chown "$APP_USER:www-data" "$SERVER_ENV"
    run_root chmod 640 "$SERVER_ENV"
    export SQLITE_PATH="$RESOLVED_SQLITE_PATH"
    echo "-> Resolved & persisted SQLITE_PATH=$RESOLVED_SQLITE_PATH (Single Source of Truth: server/.env)"
fi

if [ ! -x "$APP_DIR/server/.venv/bin/python" ]; then
    run_as_app_user python3 -m venv "$APP_DIR/server/.venv"
fi
run_as_app_user "$APP_DIR/server/.venv/bin/pip" install --upgrade pip
run_as_app_user "$APP_DIR/server/.venv/bin/pip" install -r "$APP_DIR/server/requirements.txt" gunicorn
run_as_app_user "$APP_DIR/server/.venv/bin/pip" cache purge 2>/dev/null || true

if [ "$ROLE" = "core" ] || [ "$ROLE" = "all" ]; then
    echo "-> Running Django migrations (non-destructive)..."
    if [ -n "$RESOLVED_SQLITE_PATH" ]; then
        run_as_app_user env "SQLITE_PATH=$RESOLVED_SQLITE_PATH" "$APP_DIR/server/.venv/bin/python" "$APP_DIR/server/manage.py" migrate --noinput
    else
        run_as_app_user "$APP_DIR/server/.venv/bin/python" "$APP_DIR/server/manage.py" migrate --noinput
    fi
fi
echo "-> Running Django collectstatic..."
if [ -n "$RESOLVED_SQLITE_PATH" ]; then
    run_as_app_user env "SQLITE_PATH=$RESOLVED_SQLITE_PATH" "$APP_DIR/server/.venv/bin/python" "$APP_DIR/server/manage.py" collectstatic --noinput
else
    run_as_app_user "$APP_DIR/server/.venv/bin/python" "$APP_DIR/server/manage.py" collectstatic --noinput
fi

# Re-assert tight permissions after migrations/collectstatic (including SQLite WAL directories & media/HLS dirs)
run_root chown -R "$APP_USER:www-data" \
    "$APP_DIR/server/logs" \
    "$APP_DIR/server/staticfiles" \
    "$APP_DIR/server/media" \
    "$APP_DIR/server/static/images" \
    "$APP_DIR/server/static/hls" \
    "$APP_DIR/logs"
run_root chmod -R 775 "$APP_DIR/server/media" "$APP_DIR/server/static/images" "$APP_DIR/server/static/hls"
run_root chmod 640 "$SERVER_ENV"
# Nginx (www-data) phải đi xuyên được /home/<user> và $APP_DIR (Ubuntu 22.04+/24.04 mặc định home 0750)
run_root chmod o+x "$(dirname "$APP_DIR")" "$APP_DIR" 2>/dev/null || true
# Đồng bộ MEDIA_ROOT (Django) <-> $APP_DIR/server/media (Nginx alias) để ảnh/video upload không bao giờ 404
bash "$APP_DIR/deploy/sync_media_root.sh" "$APP_DIR" "$APP_USER" || echo "⚠️ Đồng bộ MEDIA_ROOT thất bại (tiếp tục deploy)."
fix_sqlite_permissions "$APP_DIR/server" "db.sqlite3" "775"
[ -d "/var/data/meophim" ] && fix_sqlite_permissions "/var/data/meophim" "db.sqlite3" "770"
[ -d "/var/data/trumphim" ] && fix_sqlite_permissions "/var/data/trumphim" "db.sqlite3" "770"
if [ -n "$RESOLVED_SQLITE_PATH" ]; then
    SQLITE_PARENT_DIR="$(dirname "$RESOLVED_SQLITE_PATH")"
    if [ "$SQLITE_PARENT_DIR" = "$APP_DIR/server" ]; then
        fix_sqlite_permissions "$SQLITE_PARENT_DIR" "$(basename "$RESOLVED_SQLITE_PATH")" "775"
    else
        fix_sqlite_permissions "$SQLITE_PARENT_DIR" "$(basename "$RESOLVED_SQLITE_PATH")" "770"
    fi
fi

BIND_PORT="8000"
if [ "$ROLE" = "core" ]; then
    BIND_PORT="8001"
fi

CPU_CORES=$(nproc 2>/dev/null || echo 2)
CPU_WORKERS=$(( (2 * CPU_CORES) + 1 ))
RAM_WORKERS=$(( TOTAL_MEM_MB / 768 ))
[ "$RAM_WORKERS" -lt 2 ] && RAM_WORKERS=2
[ "$RAM_WORKERS" -gt 8 ] && RAM_WORKERS=8
AUTO_WORKERS=$(( CPU_WORKERS < RAM_WORKERS ? CPU_WORKERS : RAM_WORKERS ))
GUNICORN_WORKERS="${GUNICORN_WORKERS:-$AUTO_WORKERS}"
echo "-> Gunicorn sizing (CPU=${CPU_CORES}, RAM=${TOTAL_MEM_MB}MB): workers=${GUNICORN_WORKERS}, threads=4, bind=127.0.0.1:${BIND_PORT}"

SQLITE_ENV_LINE=""
REQUIRES_MOUNTS_LINE=""
if [ -n "$RESOLVED_SQLITE_PATH" ]; then
    SQLITE_ENV_LINE="Environment=\"SQLITE_PATH=$RESOLVED_SQLITE_PATH\""
    case "$RESOLVED_SQLITE_PATH" in
        "$APP_DIR"/*) ;;
        *)
            SQLITE_MOUNT_TARGET="$(findmnt -n -o TARGET --target "$(dirname "$RESOLVED_SQLITE_PATH")" 2>/dev/null || true)"
            if [ -z "$SQLITE_MOUNT_TARGET" ] || [ "$SQLITE_MOUNT_TARGET" = "/" ]; then
                SQLITE_MOUNT_TARGET="$(dirname "$RESOLVED_SQLITE_PATH")"
            fi
            REQUIRES_MOUNTS_LINE="RequiresMountsFor=$SQLITE_MOUNT_TARGET"
            ;;
    esac
fi

run_root tee /etc/systemd/system/meophim-backend.service >/dev/null <<EOF
[Unit]
Description=MeoPhim Django Gunicorn Backend ($ROLE)
After=network.target local-fs.target
${REQUIRES_MOUNTS_LINE}

[Service]
User=$APP_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="SERVER_ROLE=$ROLE"
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/gunicorn \\
    --workers $GUNICORN_WORKERS \\
    --worker-class gthread \\
    --threads 4 \\
    --worker-tmp-dir /dev/shm \\
    --max-requests 1000 \\
    --max-requests-jitter 100 \\
    --timeout 60 \\
    --graceful-timeout 30 \\
    --keep-alive 5 \\
    --bind 127.0.0.1:$BIND_PORT \\
    server.wsgi:application
ExecReload=/bin/kill -s HUP \$MAINPID
KillMode=mixed
TimeoutStopSec=35
LimitNOFILE=65536
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

run_root systemctl daemon-reload
run_root systemctl enable meophim-backend
run_root systemctl restart meophim-backend

if [ "$ROLE" != "core" ]; then
    UVICORN_WORKERS=$(( CPU_CORES > 4 ? 4 : (CPU_CORES < 2 ? 2 : CPU_CORES) ))
    echo "-> Setting up meophim-realtime.service (Uvicorn ASGI 127.0.0.1:8001, workers=${UVICORN_WORKERS})..."
    run_root tee /etc/systemd/system/meophim-realtime.service >/dev/null <<EOF
[Unit]
Description=MeoPhim Realtime WebSocket ASGI (Uvicorn)
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$APP_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="SERVER_ROLE=$ROLE"
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/uvicorn server.asgi:application --host 127.0.0.1 --port 8001 --ws websockets --workers $UVICORN_WORKERS --timeout-keep-alive 30 --limit-concurrency 10000 --backlog 4096
LimitNOFILE=65535
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

    run_root systemctl daemon-reload
    run_root systemctl enable meophim-realtime
    run_root systemctl restart meophim-realtime
fi

echo "-> Setting up meophim-celery.service & meophim-celery-beat.service..."
run_root tee /etc/systemd/system/meophim-celery.service >/dev/null <<EOF
[Unit]
Description=MeoPhim Celery Background Worker ($ROLE)
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$APP_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="SERVER_ROLE=$ROLE"
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/celery -A server worker -l INFO --concurrency 2
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

if [ "$ROLE" != "edge" ]; then
    run_root tee /etc/systemd/system/meophim-celery-beat.service >/dev/null <<EOF
[Unit]
Description=MeoPhim Celery Beat Scheduler ($ROLE)
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$APP_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="SERVER_ROLE=$ROLE"
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/celery -A server beat -l INFO
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    run_root systemctl daemon-reload
    run_root systemctl enable meophim-celery meophim-celery-beat
    run_root systemctl restart meophim-celery meophim-celery-beat
else
    run_root systemctl daemon-reload
    run_root systemctl enable meophim-celery
    run_root systemctl restart meophim-celery
    run_root systemctl disable --now meophim-celery-beat >/dev/null 2>&1 || true
fi

# ------------------------------------------------------------------------------
# 6. FRONTEND STANDALONE BUILD, PM2 & IP-INDEPENDENT NGINX (EDGE / ALL)
# ------------------------------------------------------------------------------
if [ "$ROLE" = "edge" ] || [ "$ROLE" = "all" ]; then
    echo "=== [6/8] Preparing client/.env.production, Next.js Standalone build & PM2 ==="

    # Fix ownership before build so npm/.next never fail on root-owned files
    run_root chown -R "$APP_USER:www-data" "$APP_DIR/client" "$APP_DIR/logs"

    # Clean any stale PM2 frontend process mistakenly running under root
    if [ "$(id -u)" -eq 0 ] && [ "$APP_USER" != "root" ] && command -v pm2 >/dev/null 2>&1; then
        HOME=/root pm2 delete meophim-frontend >/dev/null 2>&1 || true
        HOME=/root pm2 save --force >/dev/null 2>&1 || true
    fi

    # Prepare client/.env.production BEFORE npm run build (synced with server/.env & .env)
    CLIENT_ENV_PROD="$APP_DIR/client/.env.production"
    CLIENT_ENV_LOCAL="$APP_DIR/client/.env.local"

    SITE_URL_VAL=""
    for cand in \
        "${NEXT_PUBLIC_SITE_URL:-}" \
        "$(get_env_var "$SERVER_ENV" "NEXT_PUBLIC_SITE_URL")" \
        "$(get_env_var "$ROOT_ENV" "NEXT_PUBLIC_SITE_URL")" \
        "$(get_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_SITE_URL")"; do
        if [ -n "$cand" ]; then
            SITE_URL_VAL="$cand"
            break
        fi
    done
    SITE_URL_VAL="${SITE_URL_VAL:-https://meophim.net}"

    CDN_URL_VAL=""
    for cand in \
        "${NEXT_PUBLIC_CDN_URL:-}" \
        "$(get_env_var "$SERVER_ENV" "NEXT_PUBLIC_CDN_URL")" \
        "$(get_env_var "$SERVER_ENV" "CDN_PUBLIC_DOMAIN")" \
        "$(get_env_var "$ROOT_ENV" "NEXT_PUBLIC_CDN_URL")" \
        "$(get_env_var "$ROOT_ENV" "CDN_PUBLIC_DOMAIN")" \
        "$(get_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_URL")"; do
        if is_usable_cdn_url "$cand"; then
            CDN_URL_VAL="$cand"
            break
        fi
    done

    RAW_PROXY_IMAGES=""
    for cand in \
        "${NEXT_PUBLIC_CDN_PROXY_IMAGES:-}" \
        "$(get_env_var "$SERVER_ENV" "CDN_PROXY_IMAGES")" \
        "$(get_env_var "$ROOT_ENV" "CDN_PROXY_IMAGES")" \
        "$(get_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_IMAGES")"; do
        if [ -n "$cand" ]; then
            RAW_PROXY_IMAGES="$cand"
            break
        fi
    done
    CDN_PROXY_IMAGES_VAL="$(normalize_bool_str "$RAW_PROXY_IMAGES" "false")"

    RAW_PROXY_HLS=""
    for cand in \
        "${NEXT_PUBLIC_CDN_PROXY_HLS:-}" \
        "$(get_env_var "$SERVER_ENV" "CDN_PROXY_HLS")" \
        "$(get_env_var "$ROOT_ENV" "CDN_PROXY_HLS")" \
        "$(get_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_HLS")"; do
        if [ -n "$cand" ]; then
            RAW_PROXY_HLS="$cand"
            break
        fi
    done
    CDN_PROXY_HLS_VAL="$(normalize_bool_str "$RAW_PROXY_HLS" "false")"

    TURNSTILE_SITE_KEY_VAL=""
    for cand in \
        "${NEXT_PUBLIC_TURNSTILE_SITE_KEY:-}" \
        "$(get_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_TURNSTILE_SITE_KEY")" \
        "$(get_env_var "$CLIENT_ENV_LOCAL" "NEXT_PUBLIC_TURNSTILE_SITE_KEY")" \
        "$(get_env_var "$SERVER_ENV" "NEXT_PUBLIC_TURNSTILE_SITE_KEY")" \
        "$(get_env_var "$ROOT_ENV" "NEXT_PUBLIC_TURNSTILE_SITE_KEY")"; do
        if [ -n "$cand" ] && [[ ! "$cand" =~ ^REPLACE_WITH_ ]]; then
            TURNSTILE_SITE_KEY_VAL="$cand"
            break
        fi
    done
    TURNSTILE_SITE_KEY_VAL="${TURNSTILE_SITE_KEY_VAL:-0x4AAAAAAGKh4StH1M4PgH9N}"

    upsert_env_var "$CLIENT_ENV_PROD" "NODE_ENV" "production"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_API_URL" "/api"
    upsert_env_var "$CLIENT_ENV_PROD" "INTERNAL_API_URL" "http://127.0.0.1:8000"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_SITE_URL" "$SITE_URL_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_URL" "$CDN_URL_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_IMAGES" "$CDN_PROXY_IMAGES_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_HLS" "$CDN_PROXY_HLS_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_TURNSTILE_SITE_KEY" "$TURNSTILE_SITE_KEY_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "REVALIDATE_SECRET" "$REVALIDATE_SECRET_VAL"
    upsert_env_var "$CLIENT_ENV_PROD" "INTERNAL_SYNC_SECRET" "$INTERNAL_SYNC_SECRET_VAL"

    run_root chown "$APP_USER:www-data" "$CLIENT_ENV_PROD"
    run_root chmod 640 "$CLIENT_ENV_PROD"

    # Install dependencies & build Next.js strictly as $APP_USER
    run_as_app_user bash -lc 'cd "$1" && (npm ci || npm install --production=false)' _ "$APP_DIR/client"
    run_as_app_user rm -rf "$APP_DIR/client/.next"
    if [ -d "$APP_DIR/client/node_modules/.bin" ]; then
        run_as_app_user chmod -R +x "$APP_DIR/client/node_modules/.bin" 2>/dev/null || true
    fi
    run_as_app_user bash -lc 'cd "$1" && npm run build' _ "$APP_DIR/client"
    run_as_app_user npm cache clean --force 2>/dev/null || true

    # Auto-locate Next.js standalone server.js (supports nested subdirs up to depth 3)
    STANDALONE_SERVER=""
    if [ -d "$APP_DIR/client/.next/standalone" ]; then
        STANDALONE_SERVER="$(find "$APP_DIR/client/.next/standalone" -maxdepth 4 \
            \( -name node_modules -o -name .next \) -prune -o \
            -type f -name "server.js" -print 2>/dev/null | head -n 1 || true)"
    fi

    if [ -n "$STANDALONE_SERVER" ]; then
        STANDALONE_DIR="$(dirname "$STANDALONE_SERVER")"
        echo "-> Detected Next.js standalone server: $STANDALONE_SERVER"
        run_as_app_user mkdir -p "$STANDALONE_DIR/.next"
        if [ -d "$APP_DIR/client/.next/static" ]; then
            run_as_app_user cp -r "$APP_DIR/client/.next/static" "$STANDALONE_DIR/.next/"
        fi
        if [ -d "$APP_DIR/client/public" ]; then
            run_as_app_user cp -r "$APP_DIR/client/public" "$STANDALONE_DIR/"
        fi
    else
        echo "-> Standalone server.js not found; ecosystem.config.js will fall back to next start."
    fi

    # Single-user PM2 startup via ecosystem.config.js
    PM2_INSTANCES=$([ "$TOTAL_MEM_MB" -lt 2500 ] && echo 1 || echo 2)
    run_as_app_user pm2 delete meophim-frontend >/dev/null 2>&1 || true
    run_as_app_user env \
        PM2_INSTANCES="$PM2_INSTANCES" \
        INTERNAL_API_URL="http://127.0.0.1:8000" \
        NEXT_PUBLIC_API_URL="/api" \
        NEXT_PUBLIC_SITE_URL="$SITE_URL_VAL" \
        NEXT_PUBLIC_CDN_URL="$CDN_URL_VAL" \
        NEXT_PUBLIC_CDN_PROXY_IMAGES="$CDN_PROXY_IMAGES_VAL" \
        NEXT_PUBLIC_CDN_PROXY_HLS="$CDN_PROXY_HLS_VAL" \
        NEXT_PUBLIC_TURNSTILE_SITE_KEY="$TURNSTILE_SITE_KEY_VAL" \
        REVALIDATE_SECRET="$REVALIDATE_SECRET_VAL" \
        INTERNAL_SYNC_SECRET="$INTERNAL_SYNC_SECRET_VAL" \
        pm2 start "$APP_DIR/ecosystem.config.js" --only meophim-frontend --env production --update-env
    run_as_app_user pm2 save
    run_root env "PATH=$PATH" pm2 startup systemd -u "$APP_USER" --hp "$APP_HOME" >/dev/null 2>&1 || true

    # --------------------------------------------------------------------------
    # IP-INDEPENDENT NGINX DEPLOYMENT (AUTO-DETECT SSL OR HTTP FALLBACK)
    # --------------------------------------------------------------------------
    echo "=== [7/8] Configuring Nginx reverse proxy ==="
    DETECTED_SSL_DIR=""
    for candidate_dir in "${SSL_CERT_DIR:-}" "/etc/letsencrypt/live/meophim.net" "/etc/letsencrypt/live/meophim.vip"; do
        if [ -n "$candidate_dir" ] && [ -f "$candidate_dir/fullchain.pem" ] && [ -f "$candidate_dir/privkey.pem" ]; then
            DETECTED_SSL_DIR="$candidate_dir"
            break
        fi
    done

    NGINX_SITE="/etc/nginx/sites-available/meophim"
    if [ -n "$DETECTED_SSL_DIR" ]; then
        echo "-> SSL certificate detected at $DETECTED_SSL_DIR; deploying hardened HTTPS config."
        run_root python3 - "$APP_DIR/deploy/nginx_meophim.conf" "$NGINX_SITE" "$APP_DIR" "$DETECTED_SSL_DIR" <<'PY'
import pathlib, re, sys
src, dst, app_dir, ssl_dir = sys.argv[1:5]
content = pathlib.Path(src).read_text(encoding="utf-8")
content = content.replace("__APP_DIR__", app_dir)
content = content.replace("/var/www/trumphim", app_dir)
content = content.replace("/var/www/meophim", app_dir)
content = re.sub(
    r"(ssl_certificate\s+)[^;]+;",
    rf"\1{ssl_dir}/fullchain.pem;",
    content,
)
content = re.sub(
    r"(ssl_certificate_key\s+)[^;]+;",
    rf"\1{ssl_dir}/privkey.pem;",
    content,
)
pathlib.Path(dst).write_text(content, encoding="utf-8")
PY
    else
        echo "-> No SSL certificate found yet; generating IP-independent HTTP port 80 Nginx config."
        run_root mkdir -p /var/www/certbot
        run_root tee "$NGINX_SITE" >/dev/null <<EOF
# Auto-generated HTTP-only Nginx config (pre-SSL) by deploy/gcp_deploy.sh
# Cloudflare Real IP Restoration
set_real_ip_from 173.245.48.0/20;
set_real_ip_from 103.21.244.0/22;
set_real_ip_from 103.22.200.0/22;
set_real_ip_from 103.31.4.0/22;
set_real_ip_from 141.101.64.0/18;
set_real_ip_from 108.162.192.0/18;
set_real_ip_from 190.93.240.0/20;
set_real_ip_from 188.114.96.0/20;
set_real_ip_from 197.234.240.0/22;
set_real_ip_from 198.41.128.0/17;
set_real_ip_from 162.158.0.0/15;
set_real_ip_from 104.16.0.0/13;
set_real_ip_from 104.24.0.0/14;
set_real_ip_from 172.64.0.0/13;
set_real_ip_from 131.0.72.0/22;
set_real_ip_from 2400:cb00::/32;
set_real_ip_from 2606:4700::/32;
set_real_ip_from 2803:f800::/32;
set_real_ip_from 2405:b500::/32;
set_real_ip_from 2405:8100::/32;
set_real_ip_from 2a06:98c0::/29;
set_real_ip_from 2c0f:f248::/32;
real_ip_header CF-Connecting-IP;
real_ip_recursive on;

map \$http_upgrade \$connection_upgrade {
    default upgrade;
    ''      '';
}

map \$upstream_http_set_cookie \$set_cookie_cache_control {
    ""      "";
    default "no-store, no-cache, must-revalidate, private";
}

map \$uri \$hls_static_cache_control {
    ~*\.m3u8\$ "public, max-age=15, stale-while-revalidate=5";
    ~*\.(ts|m4s|mp4|key)\$ "public, max-age=86400, immutable";
    default "public, max-age=86400";
}

upstream django_backend {
    server 127.0.0.1:8000;
    keepalive 32;
}

upstream backend_upstream {
    server 127.0.0.1:8000;
    keepalive 32;
}

upstream realtime_upstream {
    server 127.0.0.1:8001;
    keepalive 32;
}

upstream nextjs_frontend {
    server 127.0.0.1:3000;
    keepalive 32;
}

server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name meophim.net www.meophim.net meophim.vip www.meophim.vip _;

    server_tokens off;
    client_max_body_size 50M;

    proxy_buffer_size 128k;
    proxy_buffers 4 256k;
    proxy_busy_buffers_size 256k;
    proxy_set_header X-Client-IP "";

    proxy_hide_header X-Content-Type-Options;
    proxy_hide_header X-Frame-Options;
    proxy_hide_header Referrer-Policy;
    proxy_hide_header Permissions-Policy;
    proxy_hide_header Content-Security-Policy;

    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
    add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
    add_header Cache-Control \$set_cookie_cache_control always;

    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_comp_level 6;
    gzip_min_length 1024;
    gzip_types text/plain text/css text/xml application/xml application/json application/javascript text/javascript application/rss+xml image/svg+xml font/woff2;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        allow all;
    }

    location ~* \.(sqlite3|db|sql|gz|env|git|py|pyc|sh|ini|log|bak)\$ {
        deny all;
        return 404;
    }
    location ~ /\. {
        deny all;
        return 404;
    }

    location ~ ^/healthz/?\$ {
        rewrite ^ /healthz/ break;
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 3s;
        proxy_read_timeout 10s;
    }

    location /_next/static/ {
        alias $APP_DIR/client/.next/static/;
        expires 365d;
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        access_log off;
    }

    location /branding/ {
        alias $APP_DIR/client/public/branding/;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        try_files \$uri =404;
        access_log off;
    }

    location /images/ {
        root $APP_DIR/server/static;
        try_files \$uri @client_images;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        access_log off;
    }

    location @client_images {
        root $APP_DIR/client/public;
        try_files \$uri @backend_media;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        access_log off;
    }

    # HLS Video Stream Static Delivery: 15s cache for .m3u8 manifests, 24h for .ts/.m4s/.key segments
    location ^~ /static/hls/ {
        alias $APP_DIR/server/static/hls/;
        try_files \$uri =404;
        types {
            application/vnd.apple.mpegurl m3u8;
            video/mp2t ts;
            video/iso.segment m4s;
            video/mp4 mp4;
            text/vtt vtt;
            application/octet-stream key;
        }
        add_header Cache-Control \$hls_static_cache_control always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        add_header 'Access-Control-Allow-Origin' '*' always;
        add_header 'Access-Control-Allow-Methods' 'GET, HEAD, OPTIONS' always;
        add_header 'Access-Control-Allow-Headers' 'DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization' always;
        add_header 'Access-Control-Expose-Headers' 'Content-Length,Content-Range,Accept-Ranges' always;
        access_log off;
    }

    location /static/ {
        alias $APP_DIR/server/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, immutable" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        access_log off;
    }

    # Hero Banner Custom Images & Preview Videos (fallback to @backend_media for GCP Persistent Disk parity)
    location ^~ /media/hero_banners/ {
        alias $APP_DIR/server/media/hero_banners/;
        try_files \$uri @backend_media;
        expires 30d;
        proxy_force_ranges on;
        add_header Cache-Control "public, max-age=2592000, no-transform, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        add_header 'Access-Control-Allow-Origin' '*' always;
        add_header 'Access-Control-Allow-Methods' 'GET, HEAD, OPTIONS' always;
        add_header 'Access-Control-Allow-Headers' 'DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization' always;
        add_header 'Access-Control-Expose-Headers' 'Content-Length,Content-Range,Accept-Ranges' always;
        access_log off;
    }

    location ^~ /media/hero_previews/ {
        alias $APP_DIR/server/media/hero_previews/;
        try_files \$uri @backend_media;
        expires 30d;
        proxy_force_ranges on;
        add_header Cache-Control "public, max-age=2592000, no-transform, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        add_header 'Access-Control-Allow-Origin' '*' always;
        add_header 'Access-Control-Allow-Methods' 'GET, HEAD, OPTIONS' always;
        add_header 'Access-Control-Allow-Headers' 'DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization' always;
        add_header 'Access-Control-Expose-Headers' 'Content-Length,Content-Range,Accept-Ranges' always;
        access_log off;
    }

    location ^~ /media/ {
        alias $APP_DIR/server/media/;
        try_files \$uri @backend_media;
        expires 30d;
        proxy_force_ranges on;
        add_header Cache-Control "public, max-age=2592000, no-transform, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        add_header 'Access-Control-Allow-Origin' '*' always;
        add_header 'Access-Control-Allow-Methods' 'GET, HEAD, OPTIONS' always;
        add_header 'Access-Control-Allow-Headers' 'DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization' always;
        add_header 'Access-Control-Expose-Headers' 'Content-Length,Content-Range,Accept-Ranges' always;
        access_log off;
    }

    location @backend_media {
        proxy_pass http://backend_upstream;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_set_header Range \$http_range;
        proxy_set_header If-Range \$http_if_range;
        proxy_force_ranges on;
        proxy_connect_timeout 5s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, no-transform, stale-while-revalidate=86400" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
        add_header 'Access-Control-Allow-Origin' '*' always;
        add_header 'Access-Control-Allow-Methods' 'GET, HEAD, OPTIONS' always;
        add_header 'Access-Control-Allow-Headers' 'DNT,User-Agent,X-Requested-With,If-Modified-Since,Cache-Control,Content-Type,Range,Authorization' always;
        add_header 'Access-Control-Expose-Headers' 'Content-Length,Content-Range,Accept-Ranges' always;
    }

    location /django-cp-core/ {
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 5s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
        proxy_no_cache 1;
        proxy_cache_bypass 1;
    }

    # Video upload endpoint (allows large movie uploads up to 4GB)
    location ~ ^/api/admin-suite/media/upload/?\$ {
        client_max_body_size 4G;
        proxy_request_buffering off;
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 10s;
        proxy_send_timeout 600s;
        proxy_read_timeout 600s;
        proxy_no_cache 1;
        proxy_cache_bypass 1;
        add_header Cache-Control "no-store, no-cache, must-revalidate, private" always;
        add_header Pragma "no-cache" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "SAMEORIGIN" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com https://www.youtube.com https://www.youtube-nocookie.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; frame-src 'self' https://challenges.cloudflare.com https://www.youtube-nocookie.com https://www.youtube.com https:; connect-src 'self' https://challenges.cloudflare.com blob: https: wss:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self';" always;
    }

    location /api/clean-m3u8/ {
        gzip off;
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 5s;
        proxy_send_timeout 15s;
        proxy_read_timeout 15s;
    }

    location ^~ /api/watch-together/ {
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 5s;
        proxy_send_timeout 30s;
        proxy_read_timeout 30s;
        proxy_no_cache 1;
        proxy_cache_bypass 1;
        add_header Cache-Control "no-store, no-cache, must-revalidate, private" always;
        add_header Pragma "no-cache" always;
    }

    location /api/ {
        proxy_pass http://django_backend;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 5s;
        proxy_send_timeout 30s;
        proxy_read_timeout 30s;
        proxy_no_cache 1;
        proxy_cache_bypass 1;
    }

    location ^~ /ws/watch-together/ {
        proxy_pass http://realtime_upstream;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }

    location / {
        proxy_pass http://nextjs_frontend;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header CF-Connecting-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Client-IP "";
        proxy_connect_timeout 5s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
}
EOF
    fi

    run_root ln -sf "$NGINX_SITE" /etc/nginx/sites-enabled/meophim
    run_root rm -f /etc/nginx/sites-enabled/default
    run_root mkdir -p /var/www/certbot /var/cache/nginx/cdn_images /var/cache/nginx/cdn_hls /var/cache/nginx/api_cache /var/cache/nginx/ssr_cache
    run_root chown -R www-data:www-data /var/cache/nginx
    run_root nginx -t
    run_root systemctl enable nginx >/dev/null 2>&1 || true
    run_root systemctl reload nginx || run_root systemctl restart nginx

    # Flush stale Nginx SSR/API cache & Redis DB 0 (public cache only; preserve DB 1/2/3/4)
    echo "-> Flushing Nginx SSR/API cache and Redis DB 0..."
    run_root sh -c 'rm -rf /var/cache/nginx/ssr_cache/* /var/cache/nginx/api_cache/*' 2>/dev/null || true
    if command -v redis-cli >/dev/null 2>&1; then
        redis-cli -n 0 FLUSHDB >/dev/null 2>&1 || true
    fi

    # Optional Cloudflare Edge Cache Purge (when CF_ZONE_ID & CF_API_TOKEN are present in env)
    CF_ZONE_ID_VAL="${CF_ZONE_ID:-$(get_env_var "$SERVER_ENV" "CF_ZONE_ID")}"
    CF_API_TOKEN_VAL="${CF_API_TOKEN:-$(get_env_var "$SERVER_ENV" "CF_API_TOKEN")}"
    if [ -n "$CF_ZONE_ID_VAL" ] && [ -n "$CF_API_TOKEN_VAL" ]; then
        echo "-> Purging Cloudflare Edge Cache (zone: ${CF_ZONE_ID_VAL})..."
        curl -fsS -X POST "https://api.cloudflare.com/client/v4/zones/${CF_ZONE_ID_VAL}/purge_cache" \
            -H "Authorization: Bearer ${CF_API_TOKEN_VAL}" \
            -H "Content-Type: application/json" \
            --data '{"purge_everything":true}' >/dev/null 2>&1 \
            && echo "✅ Cloudflare Edge Cache purged." \
            || echo "⚠️ Cloudflare Cache purge failed (continuing)."
    fi
fi

# ------------------------------------------------------------------------------
# 7. CRONJOB AUTO-BACKUP ON CORE / ALL
# ------------------------------------------------------------------------------
if [ "$ROLE" = "core" ] || [ "$ROLE" = "all" ]; then
    if [ -f "$APP_DIR/scripts/auto_backup.sh" ]; then
        echo "=== Configuring 6-hour auto-backup cronjob for $APP_USER ==="
        run_root chmod +x "$APP_DIR/scripts/auto_backup.sh"
        run_as_app_user bash -lc '
            APP_DIR="$1"
            ((crontab -l 2>/dev/null | grep -v "auto_backup.sh" || true); echo "0 */6 * * * $APP_DIR/scripts/auto_backup.sh >> $APP_DIR/logs/meophim_backup.log 2>&1") | crontab -
        ' _ "$APP_DIR"
    fi
fi

# ------------------------------------------------------------------------------
# 8. MANDATORY POST-DEPLOY HEALTH CHECKS (FAIL-FAST WITH 30-LINE LOG DUMPS)
# ------------------------------------------------------------------------------
echo "=== [8/8] Running mandatory post-deploy health checks ==="

if ! wait_for_http "http://127.0.0.1:${BIND_PORT}/healthz/?strict=1" "Django Backend (strict)" 25; then
    echo "❌ Backend strict health check FAILED after 25s (http://127.0.0.1:${BIND_PORT}/healthz/?strict=1)"
    curl -s "http://127.0.0.1:${BIND_PORT}/healthz/" || true
    echo "--- Last 30 lines: journalctl -u meophim-backend ---"
    run_root journalctl -u meophim-backend -n 30 --no-pager || true
    exit 1
fi

CELERY_WORKER_STATE="$(run_root systemctl is-active meophim-celery 2>/dev/null || echo inactive)"
CELERY_BEAT_STATE="$(run_root systemctl is-active meophim-celery-beat 2>/dev/null || echo disabled)"
echo "-> Celery status: worker=${CELERY_WORKER_STATE}, beat=${CELERY_BEAT_STATE}"
if [ "$CELERY_WORKER_STATE" != "active" ]; then
    echo "❌ meophim-celery is not active (${CELERY_WORKER_STATE})"
    run_root journalctl -u meophim-celery -n 20 --no-pager || true
    exit 1
fi
if [ "$ROLE" != "edge" ] && [ "$CELERY_BEAT_STATE" != "active" ]; then
    echo "❌ meophim-celery-beat is not active on ROLE=${ROLE} (${CELERY_BEAT_STATE})"
    run_root journalctl -u meophim-celery-beat -n 20 --no-pager || true
    exit 1
fi

if [ "$ROLE" != "core" ]; then
    RT_STATE="$(run_root systemctl is-active meophim-realtime 2>/dev/null || echo inactive)"
    echo "-> Realtime WS status: ${RT_STATE}"
    if [ "$RT_STATE" != "active" ]; then
        echo "❌ meophim-realtime is not active (${RT_STATE})"
        run_root journalctl -u meophim-realtime -n 20 --no-pager || true
        exit 1
    fi
    if ! wait_for_http "http://127.0.0.1:3000/" "Next.js Frontend" 20; then
        echo "❌ Frontend health check FAILED after 20s (http://127.0.0.1:3000/)"
        echo "--- Last 30 lines: pm2 logs meophim-frontend ---"
        run_as_app_user pm2 logs meophim-frontend --nostream --lines 30 || true
        exit 1
    fi

    NGINX_OK=0
    for _ in 1 2 3 4 5; do
        if curl -fsSI --max-time 5 http://127.0.0.1/ >/dev/null 2>&1; then
            NGINX_OK=1
            break
        fi
        sleep 1
    done
    if [ "$NGINX_OK" -ne 1 ]; then
        echo "❌ Nginx reverse proxy health check FAILED (http://127.0.0.1/)"
        echo "--- Last 30 lines: /var/log/nginx/error.log ---"
        run_root tail -n 30 /var/log/nginx/error.log 2>/dev/null || true
        echo "--- Last 30 lines: journalctl -u meophim-backend ---"
        run_root journalctl -u meophim-backend -n 30 --no-pager || true
        echo "--- Last 30 lines: pm2 logs meophim-frontend ---"
        run_as_app_user pm2 logs meophim-frontend --nostream --lines 30 || true
        exit 1
    fi
    echo "✅ Health Check OK: Nginx Proxy (http://127.0.0.1/)"
fi

echo "=========================================================================="
echo "✅ DEPLOYMENT SUCCEEDED | ROLE=${ROLE} | USER=${APP_USER}"
if [ "$ROLE" = "core" ]; then
    echo "   - Core Backend: http://127.0.0.1:${BIND_PORT}/healthz/"
    echo "   - SSH Tunnel:   ssh -L ${BIND_PORT}:127.0.0.1:${BIND_PORT} ${APP_USER}@<CORE_IP>"
else
    echo "   - Backend:  http://127.0.0.1:${BIND_PORT}/healthz/"
    echo "   - Frontend: http://127.0.0.1:3000/ (PM2 user: ${APP_USER})"
    echo "   - Nginx:    http://127.0.0.1/ (SSL: ${DETECTED_SSL_DIR:-HTTP-only fallback})"
fi
echo "=========================================================================="
