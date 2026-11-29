#!/usr/bin/env bash
# ==============================================================================
# MEOPHIM ENTERPRISE - SCRIPT CẬP NHẬT NHANH & SỬA LỖI TỨC THÌ TRÊN VPS
# ==============================================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_DIR="${APP_DIR:-$ROOT_DIR}"
DEPLOY_USER="${SUDO_USER:-$USER}"

echo "=========================================================================="
echo "🚀 BẮT ĐẦU CẬP NHẬT & SỬA LỖI HỆ THỐNG: APP_DIR=$APP_DIR, USER=$DEPLOY_USER"
echo "=========================================================================="

# 0. ĐẢM BẢO CÁC GÓI NỀN TẢNG (NGINX, NODEJS, PM2, PYTHON3-VENV, REDIS) ĐÃ ĐƯỢC CÀI ĐẶT
if ! command -v nginx &>/dev/null || ! command -v node &>/dev/null || ! command -v pm2 &>/dev/null || ! command -v redis-server &>/dev/null || ! dpkg -s python3-venv &>/dev/null 2>&1; then
    echo "-> Phát hiện VPS mới thiếu gói nền tảng. Đang tự động cài đặt..."
    sudo apt update -y
    sudo apt install -y python3-pip python3-venv python3-dev build-essential libpq-dev git curl ufw fail2ban nginx redis-server
    if ! command -v node &>/dev/null; then
        curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
        sudo apt install -y nodejs
    fi
    if ! command -v pm2 &>/dev/null; then
        sudo npm install -g pm2
    fi
fi

# CẤU HÌNH & KHỞI CHẠY REDIS TỐI ƯU BỘ NHỚ (VOLATILE-LRU 256MB)
# Chỉ evict các key có TTL (DB 0 public cache), bảo vệ an toàn các key không TTL ở DB 1 (locks/JWT) & DB 2 (Celery queue)
if command -v redis-server &>/dev/null; then
    sudo systemctl enable --now redis-server 2>/dev/null || true
    if [ -f /etc/redis/redis.conf ]; then
        REDIS_CONF_CHANGED="$(sudo python3 - /etc/redis/redis.conf <<'PY'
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
        if [ "$REDIS_CONF_CHANGED" = "1" ]; then
            sudo systemctl restart redis-server 2>/dev/null || true
        fi
    fi
    if command -v redis-cli &>/dev/null; then
        redis-cli CONFIG SET maxmemory-policy volatile-lru >/dev/null 2>&1 || true
    fi
fi

# MỞ QUYỀN THƯ MỤC CHA ĐỂ NGINX (www-data) ĐỌC ĐƯỢC CSS & STATIC ASSETS
chmod 755 "$APP_DIR" 2>/dev/null || sudo chmod 755 "$APP_DIR" 2>/dev/null || true
if [ -d "/home/$DEPLOY_USER" ]; then
    chmod 755 "/home/$DEPLOY_USER" 2>/dev/null || sudo chmod 755 "/home/$DEPLOY_USER" 2>/dev/null || true
fi

# ------------------------------------------------------------------------------
# 1. THIẾT LẬP VIRTUAL ENVIRONMENT & CHẠY BACKEND DJANGO
# ------------------------------------------------------------------------------
echo "=== [1/4] Thiết lập Môi trường ảo Python & Backend Django ==="
mkdir -p "$APP_DIR/server/logs"
mkdir -p "$APP_DIR/server/staticfiles"
mkdir -p "$APP_DIR/server/static/images"
mkdir -p "$APP_DIR/server/static/hls"
mkdir -p "$APP_DIR/server/media"

# Tạo .venv nếu chưa tồn tại
if [ ! -f "$APP_DIR/server/.venv/bin/python" ]; then
    echo "-> Đang tạo mới môi trường ảo .venv cho Backend..."
    python3 -m venv "$APP_DIR/server/.venv"
fi

VENV_PYTHON="$APP_DIR/server/.venv/bin/python"
VENV_PIP="$APP_DIR/server/.venv/bin/pip"

# Luôn đồng bộ dependencies Python từ requirements.txt
echo "-> Đồng bộ thư viện Python từ requirements.txt..."
"$VENV_PIP" install --upgrade pip -q
"$VENV_PIP" install -r "$APP_DIR/server/requirements.txt" -q

# Phân quyền cho SQLite & Thư mục Server
mkdir -p "$APP_DIR/logs"
sudo chown -R "$DEPLOY_USER:www-data" "$APP_DIR/server" "$APP_DIR/logs"
sudo chmod -R 775 "$APP_DIR/server" "$APP_DIR/logs"
sudo chmod 640 "$APP_DIR/.env" "$APP_DIR/server/.env" "$APP_DIR/server/.secret_key" 2>/dev/null || true
sudo chmod 664 "$APP_DIR/server"/db.sqlite3* 2>/dev/null || true

# Helper đọc/ghi biến môi trường an toàn trong .env (Single Source of Truth: server/.env)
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
        if stripped.split("=", 1)[0].strip() == key:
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

# Resolve SQLITE_PATH theo thứ tự ưu tiên chuẩn (KHÔNG ghi đè đường dẫn tùy chỉnh trong server/.env):
# env -> server/.env -> $APP_DIR/.env -> symlink server/db.sqlite3 -> /var/data/meophim -> /var/data/trumphim -> /mnt/disks/*
SERVER_ENV="$APP_DIR/server/.env"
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
RESOLVED_SQLITE_PATH="${SQLITE_PATH:-}"
SQLITE_FROM_SERVER_ENV="$(get_env_var "$SERVER_ENV" "SQLITE_PATH")"
if [ -z "$RESOLVED_SQLITE_PATH" ] && [ -n "$SQLITE_FROM_SERVER_ENV" ]; then
    RESOLVED_SQLITE_PATH="$SQLITE_FROM_SERVER_ENV"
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

if [ -n "$RESOLVED_SQLITE_PATH" ]; then
    case "$RESOLVED_SQLITE_PATH" in
        "~/"*) RESOLVED_SQLITE_PATH="${HOME}/${RESOLVED_SQLITE_PATH#~/}" ;;
    esac
    SQLITE_PARENT_DIR="$(dirname "$RESOLVED_SQLITE_PATH")"
    case "$SQLITE_PARENT_DIR" in
        ""|"/"|"/var"|"/var/data"|"/tmp"|"/etc"|"/home"|"/root") ;;
        *)
            sudo mkdir -p "$SQLITE_PARENT_DIR"
            # Đảm bảo quyền traverse (+x) cho thư mục cha nếu nằm dưới /mnt/disks hoặc /var/data
            case "$SQLITE_PARENT_DIR" in
                /mnt/disks/*) sudo chmod a+x /mnt /mnt/disks 2>/dev/null || true ;;
                /var/data/*)  sudo chmod a+x /var/data 2>/dev/null || true ;;
            esac
            sudo chown "$DEPLOY_USER:www-data" "$SQLITE_PARENT_DIR"
            if [ "$SQLITE_PARENT_DIR" = "$APP_DIR/server" ]; then
                sudo chmod 775 "$SQLITE_PARENT_DIR"
            else
                sudo chmod 770 "$SQLITE_PARENT_DIR"
            fi
            for db_f in "$RESOLVED_SQLITE_PATH" "${RESOLVED_SQLITE_PATH}-wal" "${RESOLVED_SQLITE_PATH}-shm" "${RESOLVED_SQLITE_PATH}-journal"; do
                if [ -e "$db_f" ]; then
                    sudo chown "$DEPLOY_USER:www-data" "$db_f"
                    sudo chmod 660 "$db_f"
                fi
            done
            ;;
    esac
    export SQLITE_PATH="$RESOLVED_SQLITE_PATH"
    # Đồng bộ SQLITE_PATH vào server/.env nếu được tự động phát hiện để manage.py & backup script luôn nhất quán
    if [ "$SQLITE_FROM_SERVER_ENV" != "$RESOLVED_SQLITE_PATH" ]; then
        upsert_env_var "$SERVER_ENV" "SQLITE_PATH" "$RESOLVED_SQLITE_PATH"
        sudo chown "$DEPLOY_USER:www-data" "$SERVER_ENV" 2>/dev/null || true
        sudo chmod 640 "$SERVER_ENV" 2>/dev/null || true
    fi
    echo "-> Resolved SQLITE_PATH=$RESOLVED_SQLITE_PATH"
fi

# Đồng bộ REVALIDATE_SECRET & INTERNAL_SYNC_SECRET giữa Backend server/.env và Frontend SSR/PM2
REVALIDATE_SECRET_VAL="$(resolve_or_generate_secret "REVALIDATE_SECRET" 16)"
INTERNAL_SYNC_SECRET_VAL="$(resolve_or_generate_secret "INTERNAL_SYNC_SECRET" 32)"
upsert_env_var "$SERVER_ENV" "REVALIDATE_SECRET" "$REVALIDATE_SECRET_VAL"
upsert_env_var "$SERVER_ENV" "INTERNAL_SYNC_SECRET" "$INTERNAL_SYNC_SECRET_VAL"

# Đảm bảo phân tách Redis DB Index (0=cache, 1=core/security, 2=Celery broker, 3=WT reserved, 4=Celery results)
ensure_local_redis_db_isolation "$SERVER_ENV"

# Đảm bảo mặc định Zero-Proxy cho VPS Google Cloud Singapore (tránh nguồn phim VN chặn/bóp IP GCP)
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_PROXY_HLS")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_PROXY_HLS" "False"
fi
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_PROXY_IMAGES")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_PROXY_IMAGES" "False"
fi
if [ -z "$(get_env_var "$SERVER_ENV" "CDN_HLS_SEGMENT_MODE")" ]; then
    upsert_env_var "$SERVER_ENV" "CDN_HLS_SEGMENT_MODE" "direct"
fi
if [ -f "$SERVER_ENV" ]; then
    sudo chown "$DEPLOY_USER:www-data" "$SERVER_ENV" 2>/dev/null || true
    sudo chmod 640 "$SERVER_ENV" 2>/dev/null || true
fi

cd "$APP_DIR/server"
echo "-> Thực thi migrate & collectstatic..."
"$VENV_PYTHON" manage.py migrate --noinput
"$VENV_PYTHON" manage.py collectstatic --noinput

# Đồng bộ MEDIA_ROOT (Django) <-> $APP_DIR/server/media (Nginx alias) để ảnh/video upload không bao giờ 404
bash "$APP_DIR/deploy/sync_media_root.sh" "$APP_DIR" "$DEPLOY_USER" || echo "⚠️ Đồng bộ MEDIA_ROOT thất bại (tiếp tục deploy)."

# ------------------------------------------------------------------------------
# 2. CẬP NHẬT SYSTEMD SERVICE & NGINX
# ------------------------------------------------------------------------------
echo "=== [2/4] Cập nhật Systemd Service & Nginx ==="

# Tính toán số Gunicorn workers động theo CPU & RAM thực tế để chống OOM Kill
CPU_CORES=$(nproc 2>/dev/null || echo 2)
TOTAL_MEM_MB=$(free -m | awk '/^Mem:/{print $2}')
CPU_WORKERS=$(( (2 * CPU_CORES) + 1 ))
RAM_WORKERS=$(( TOTAL_MEM_MB / 768 ))
[ "$RAM_WORKERS" -lt 2 ] && RAM_WORKERS=2
[ "$RAM_WORKERS" -gt 8 ] && RAM_WORKERS=8
AUTO_WORKERS=$(( CPU_WORKERS < RAM_WORKERS ? CPU_WORKERS : RAM_WORKERS ))
GUNICORN_WORKERS="${GUNICORN_WORKERS:-$AUTO_WORKERS}"
echo "-> Cấu hình Gunicorn tối ưu (CPU=${CPU_CORES}, RAM=${TOTAL_MEM_MB}MB): workers=${GUNICORN_WORKERS}, threads=4"

SQLITE_ENV_LINE=""
REQUIRES_MOUNTS_LINE=""
if [ -n "${SQLITE_PATH:-}" ]; then
    SQLITE_ENV_LINE="Environment=\"SQLITE_PATH=$SQLITE_PATH\""
    case "$SQLITE_PATH" in
        "$APP_DIR"/*) ;;
        *)
            SQLITE_MOUNT_TARGET="$(findmnt -n -o TARGET --target "$(dirname "$SQLITE_PATH")" 2>/dev/null || true)"
            if [ -z "$SQLITE_MOUNT_TARGET" ] || [ "$SQLITE_MOUNT_TARGET" = "/" ]; then
                SQLITE_MOUNT_TARGET="$(dirname "$SQLITE_PATH")"
            fi
            REQUIRES_MOUNTS_LINE="RequiresMountsFor=$SQLITE_MOUNT_TARGET"
            ;;
    esac
fi

SERVER_ROLE_VAL="${SERVER_ROLE:-}"
if [ -z "$SERVER_ROLE_VAL" ]; then
    SERVER_ROLE_VAL="$(get_env_var "$SERVER_ENV" "SERVER_ROLE")"
fi
if [ -z "$SERVER_ROLE_VAL" ] && [ -f "$APP_DIR/.env" ]; then
    SERVER_ROLE_VAL="$(get_env_var "$APP_DIR/.env" "SERVER_ROLE")"
fi
SERVER_ROLE_VAL="${SERVER_ROLE_VAL:-all}"
case "$SERVER_ROLE_VAL" in
    core|edge|all) ;;
    *) echo "⚠️ SERVER_ROLE='$SERVER_ROLE_VAL' không hợp lệ -> dùng 'all'."; SERVER_ROLE_VAL="all" ;;
esac

# Ma trận cổng đồng bộ 100% với gcp_deploy.sh: core -> Backend :8001 (không Realtime); edge|all -> Backend :8000 + Realtime :8001
if [ "$SERVER_ROLE_VAL" = "core" ]; then
    BACKEND_BIND_PORT=8001
else
    BACKEND_BIND_PORT=8000
fi
echo "-> SERVER_ROLE=$SERVER_ROLE_VAL | Backend bind 127.0.0.1:$BACKEND_BIND_PORT"

# Tạo hoặc cập nhật meophim-backend.service chuẩn chỉ
sudo tee /etc/systemd/system/meophim-backend.service > /dev/null <<EOF
[Unit]
Description=MeoPhim Django Gunicorn Backend
After=network.target local-fs.target
${REQUIRES_MOUNTS_LINE}

[Service]
User=$DEPLOY_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="PYTHONIOENCODING=utf-8"
Environment="SERVER_ROLE=$SERVER_ROLE_VAL"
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
    --bind 127.0.0.1:$BACKEND_BIND_PORT \\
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

sudo systemctl daemon-reload
sudo systemctl enable meophim-backend
sudo systemctl reload meophim-backend || sudo systemctl restart meophim-backend

# Tạo hoặc cập nhật meophim-realtime.service (Uvicorn ASGI cổng 8001 cho WebSocket Watch Together) — chỉ trên edge|all
if [ "$SERVER_ROLE_VAL" != "core" ]; then
sudo tee /etc/systemd/system/meophim-realtime.service > /dev/null <<EOF
[Unit]
Description=MeoPhim Realtime WebSocket ASGI (Uvicorn)
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$DEPLOY_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="PYTHONIOENCODING=utf-8"
Environment="SERVER_ROLE=$SERVER_ROLE_VAL"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/uvicorn server.asgi:application --host 127.0.0.1 --port 8001 --ws websockets --workers 2 --timeout-keep-alive 30 --limit-concurrency 10000 --backlog 4096
LimitNOFILE=65535
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable meophim-realtime
sudo systemctl restart meophim-realtime
else
    # Core không phục vụ WebSocket; tránh chiếm cổng 8001 của Backend
    sudo systemctl disable --now meophim-realtime 2>/dev/null || true
fi

# Tạo hoặc cập nhật meophim-celery.service (Worker thuần, KHÔNG nhúng -B tránh trùng lịch trên Edge)
sudo tee /etc/systemd/system/meophim-celery.service > /dev/null <<EOF
[Unit]
Description=MeoPhim Celery Background Worker
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$DEPLOY_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/celery -A server worker -l INFO --concurrency 2 --max-tasks-per-child=200 --max-memory-per-child=400000
MemoryMax=1G
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# Tách riêng meophim-celery-beat.service (chỉ bật trên Core/All, tắt trên Edge)
if [ "$SERVER_ROLE_VAL" != "edge" ]; then
    sudo tee /etc/systemd/system/meophim-celery-beat.service > /dev/null <<EOF
[Unit]
Description=MeoPhim Celery Beat Scheduler
After=network.target local-fs.target redis-server.service
${REQUIRES_MOUNTS_LINE}

[Service]
User=$DEPLOY_USER
Group=www-data
WorkingDirectory=$APP_DIR/server
EnvironmentFile=-$APP_DIR/.env
EnvironmentFile=-$APP_DIR/server/.env
Environment="PYTHONIOENCODING=utf-8"
${SQLITE_ENV_LINE}
ExecStart=$APP_DIR/server/.venv/bin/celery -A server beat -l INFO --schedule=$APP_DIR/server/celerybeat-schedule
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    sudo systemctl enable meophim-celery meophim-celery-beat
    sudo systemctl restart meophim-celery meophim-celery-beat 2>/dev/null || true
else
    sudo systemctl daemon-reload
    sudo systemctl enable meophim-celery
    sudo systemctl restart meophim-celery 2>/dev/null || true
    sudo systemctl disable --now meophim-celery-beat 2>/dev/null || true
fi

# Cấu hình Nginx (tự phát hiện SSL cert tại meophim.net hoặc meophim.vip cho block 443)
DETECTED_SSL_DIR=""
for candidate_dir in "${SSL_CERT_DIR:-}" "/etc/letsencrypt/live/meophim.net" "/etc/letsencrypt/live/meophim.vip"; do
    if [ -n "$candidate_dir" ] && [ -f "$candidate_dir/fullchain.pem" ] && [ -f "$candidate_dir/privkey.pem" ]; then
        DETECTED_SSL_DIR="$candidate_dir"
        break
    fi
done
if [ -f "$APP_DIR/deploy/nginx_meophim.conf" ]; then
    if [ -n "$DETECTED_SSL_DIR" ]; then
        echo "-> Phát hiện SSL cert tại $DETECTED_SSL_DIR; đang cập nhật cấu hình Nginx 443..."
        sudo python3 - "$APP_DIR/deploy/nginx_meophim.conf" /etc/nginx/sites-available/meophim "$APP_DIR" "$DETECTED_SSL_DIR" <<'PY'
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
        sudo ln -sf /etc/nginx/sites-available/meophim /etc/nginx/sites-enabled/meophim
        sudo rm -f /etc/nginx/sites-enabled/default 2>/dev/null || true
        sudo mkdir -p /var/cache/nginx/cdn_images /var/cache/nginx/cdn_hls /var/cache/nginx/api_cache /var/cache/nginx/ssr_cache
        sudo chown -R www-data:www-data /var/cache/nginx
        sudo nginx -t && sudo systemctl reload nginx
    else
        echo "⚠️ CẢNH BÁO: Chưa có SSL cert tại /etc/letsencrypt/live/meophim.net hoặc /etc/letsencrypt/live/meophim.vip. Bỏ qua ghi đè cấu hình Nginx 443."
    fi
fi

# Đợi Backend khởi động và kiểm tra
sleep 2
BE_CHECK=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/api/movies/ || echo "000")
if [ "$BE_CHECK" = "000" ] || [ "$BE_CHECK" = "502" ]; then
    echo "⚠️ CẢNH BÁO: Backend Django chưa phản hồi trên port 8000 (Mã: $BE_CHECK). Log lỗi:"
    sudo journalctl -u meophim-backend --no-pager -n 15
fi

# ------------------------------------------------------------------------------
# 3. BUILD FRONTEND NEXT.JS & CHẠY PM2
# ------------------------------------------------------------------------------
echo "=== [3/4] Build Frontend Next.js Standalone & Khởi động PM2 ==="
cd "$APP_DIR/client"

# Luôn đồng bộ dependencies Frontend an toàn bằng npm ci (fallback npm install nếu thiếu lockfile)
if [ -f "package-lock.json" ]; then
    npm ci --no-audit --no-fund
else
    npm install --no-audit --no-fund
fi

chmod -R +x node_modules/.bin/ 2>/dev/null || true
chmod -R +x "$APP_DIR/client/node_modules/.bin/" 2>/dev/null || true

# Đồng bộ đầy đủ biến SSR/CDN/Revalidate vào client/.env.production TRƯỚC khi build Next.js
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

upsert_env_var "$CLIENT_ENV_PROD" "NODE_ENV" "production"
upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_API_URL" "/api"
upsert_env_var "$CLIENT_ENV_PROD" "INTERNAL_API_URL" "http://127.0.0.1:8000"
upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_SITE_URL" "$SITE_URL_VAL"
upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_URL" "$CDN_URL_VAL"
upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_IMAGES" "$CDN_PROXY_IMAGES_VAL"
upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_CDN_PROXY_HLS" "$CDN_PROXY_HLS_VAL"
upsert_env_var "$CLIENT_ENV_PROD" "REVALIDATE_SECRET" "$REVALIDATE_SECRET_VAL"
upsert_env_var "$CLIENT_ENV_PROD" "INTERNAL_SYNC_SECRET" "$INTERNAL_SYNC_SECRET_VAL"
if [ -n "$TURNSTILE_SITE_KEY_VAL" ]; then
    upsert_env_var "$CLIENT_ENV_PROD" "NEXT_PUBLIC_TURNSTILE_SITE_KEY" "$TURNSTILE_SITE_KEY_VAL"
fi
sudo chown "$DEPLOY_USER:www-data" "$CLIENT_ENV_PROD" 2>/dev/null || true
sudo chmod 640 "$CLIENT_ENV_PROD" 2>/dev/null || true

# Bảo tồn các chunk static của phiên bản cũ để tránh lỗi 404 CSS/JS cho user đang duyệt web
if [ -d "$APP_DIR/client/.next/static" ]; then
    mkdir -p "$APP_DIR/client/.next_static_backup"
    cp -rn "$APP_DIR/client/.next/static"/* "$APP_DIR/client/.next_static_backup/" 2>/dev/null || true
fi

# Xóa cache build Next.js nhưng bảo tồn thư mục
rm -rf "$APP_DIR/client/.next/cache" "$APP_DIR/client/.next/server"

# Next.js Build với biến nội bộ trỏ về Backend
INTERNAL_API_URL="http://127.0.0.1:8000" node node_modules/next/dist/bin/next build

# Khôi phục các static chunk cũ vào thư mục static mới (để các file css cũ vẫn tồn tại cho HTML cached)
if [ -d "$APP_DIR/client/.next_static_backup" ]; then
    cp -rn "$APP_DIR/client/.next_static_backup"/* "$APP_DIR/client/.next/static/" 2>/dev/null || true
    rm -rf "$APP_DIR/client/.next_static_backup"
fi

# Đảm bảo copy static & public vào standalone để phục vụ đầy đủ CSS/Icons
STANDALONE_SERVER=""
if [ -d "$APP_DIR/client/.next/standalone" ]; then
    STANDALONE_SERVER="$(find "$APP_DIR/client/.next/standalone" -maxdepth 4 \
        \( -name node_modules -o -name .next \) -prune -o \
        -type f -name 'server.js' -print -quit 2>/dev/null || true)"
fi
if [ -n "$STANDALONE_SERVER" ]; then
    STANDALONE_DIR="$(dirname "$STANDALONE_SERVER")"
    echo "-> Phát hiện Next.js standalone server: $STANDALONE_SERVER"
    mkdir -p "$STANDALONE_DIR/.next"
    rm -rf "$STANDALONE_DIR/.next/static" "$STANDALONE_DIR/public"
    if [ -d "$APP_DIR/client/.next/static" ]; then
        cp -r "$APP_DIR/client/.next/static" "$STANDALONE_DIR/.next/"
    fi
    if [ -d "$APP_DIR/client/public" ]; then
        cp -r "$APP_DIR/client/public" "$STANDALONE_DIR/"
    fi
fi

# Cấp quyền đọc file tĩnh cho Nginx (GIỮ nguyên quyền sở hữu $DEPLOY_USER cho .next để không bị root-owned EACCES)
sudo mkdir -p /var/www/certbot "$APP_DIR/server/media" "$APP_DIR/server/static/images" "$APP_DIR/server/static/hls"
sudo chown -R "$DEPLOY_USER:www-data" "$APP_DIR/client/.next" 2>/dev/null || true
sudo chmod -R 755 "$APP_DIR/client/.next" 2>/dev/null || true
sudo chmod -R 755 "$APP_DIR/server/staticfiles" 2>/dev/null || true
sudo chmod 755 "$APP_DIR/server/static" 2>/dev/null || true
sudo chown -R "$DEPLOY_USER:www-data" "$APP_DIR/server/media" "$APP_DIR/server/static/images" "$APP_DIR/server/static/hls" 2>/dev/null || true
sudo chmod -R 775 "$APP_DIR/server/media" "$APP_DIR/server/static/images" "$APP_DIR/server/static/hls" 2>/dev/null || true

# Dọn tiến trình PM2 chạy nhầm dưới root nếu có
if [ "$(id -u)" -eq 0 ] && [ "$DEPLOY_USER" != "root" ] && command -v pm2 >/dev/null 2>&1; then
    HOME=/root pm2 delete meophim-frontend >/dev/null 2>&1 || true
    HOME=/root pm2 save --force >/dev/null 2>&1 || true
elif [ "$DEPLOY_USER" != "root" ] && command -v pm2 >/dev/null 2>&1; then
    sudo env HOME=/root pm2 delete meophim-frontend >/dev/null 2>&1 || true
    sudo env HOME=/root pm2 save --force >/dev/null 2>&1 || true
fi

# Khởi động sạch PM2 qua ecosystem.config.js chuẩn Production (tránh giữ tiến trình/chunk cũ)
PM2_INSTANCES=$([ "$TOTAL_MEM_MB" -lt 2500 ] && echo 1 || echo 2)
PM2_ENV_ARGS=(
    PM2_INSTANCES="$PM2_INSTANCES"
    NODE_ENV=production
    PORT=3000
    HOSTNAME=127.0.0.1
    INTERNAL_API_URL="http://127.0.0.1:8000"
    NEXT_PUBLIC_API_URL="/api"
    NEXT_PUBLIC_SITE_URL="$SITE_URL_VAL"
    NEXT_PUBLIC_CDN_URL="$CDN_URL_VAL"
    NEXT_PUBLIC_CDN_PROXY_IMAGES="$CDN_PROXY_IMAGES_VAL"
    NEXT_PUBLIC_CDN_PROXY_HLS="$CDN_PROXY_HLS_VAL"
    REVALIDATE_SECRET="$REVALIDATE_SECRET_VAL"
    INTERNAL_SYNC_SECRET="$INTERNAL_SYNC_SECRET_VAL"
)
if [ -n "$TURNSTILE_SITE_KEY_VAL" ]; then
    PM2_ENV_ARGS+=(NEXT_PUBLIC_TURNSTILE_SITE_KEY="$TURNSTILE_SITE_KEY_VAL")
fi

run_pm2_as_deploy_user() {
    if [ -n "${SUDO_USER:-}" ]; then
        sudo -u "$DEPLOY_USER" -H "$@"
    else
        "$@"
    fi
}

if [ -f "$APP_DIR/ecosystem.config.js" ]; then
    run_pm2_as_deploy_user env "${PM2_ENV_ARGS[@]}" \
        pm2 startOrReload "$APP_DIR/ecosystem.config.js" --only meophim-frontend --env production --update-env
elif [ -n "$STANDALONE_SERVER" ]; then
    run_pm2_as_deploy_user pm2 delete meophim-frontend 2>/dev/null || true
    run_pm2_as_deploy_user env "${PM2_ENV_ARGS[@]}" \
        pm2 start "$STANDALONE_SERVER" --name "meophim-frontend" --max-memory-restart 800M --update-env
else
    run_pm2_as_deploy_user pm2 delete meophim-frontend 2>/dev/null || true
    run_pm2_as_deploy_user env "${PM2_ENV_ARGS[@]}" \
        pm2 start node_modules/next/dist/bin/next --name "meophim-frontend" --max-memory-restart 800M --update-env -- start -H 127.0.0.1 -p 3000
fi
run_pm2_as_deploy_user pm2 save 2>/dev/null || true

# Tự động xóa cache Nginx (SSR/API), Redis DB 0 & Cloudflare Edge Cache (nếu có CF_ZONE_ID + CF_API_TOKEN)
echo "-> Xóa cache Nginx (ssr_cache, api_cache) & Redis DB 0 để giao diện mới hiển thị ngay lập tức..."
sudo sh -c 'rm -rf /var/cache/nginx/ssr_cache/* /var/cache/nginx/api_cache/*' 2>/dev/null || true
if command -v redis-cli &>/dev/null; then
    redis-cli -n 0 FLUSHDB 2>/dev/null || true
fi
CF_ZONE_ID_VAL="${CF_ZONE_ID:-$(get_env_var "$SERVER_ENV" "CF_ZONE_ID")}"
CF_API_TOKEN_VAL="${CF_API_TOKEN:-$(get_env_var "$SERVER_ENV" "CF_API_TOKEN")}"
if [ -n "$CF_ZONE_ID_VAL" ] && [ -n "$CF_API_TOKEN_VAL" ]; then
    echo "-> Xóa Cloudflare Edge Cache (zone: ${CF_ZONE_ID_VAL})..."
    curl -fsS -X POST "https://api.cloudflare.com/client/v4/zones/${CF_ZONE_ID_VAL}/purge_cache" \
        -H "Authorization: Bearer ${CF_API_TOKEN_VAL}" \
        -H "Content-Type: application/json" \
        --data '{"purge_everything":true}' >/dev/null 2>&1 \
        && echo "✅ Đã xóa Cloudflare Edge Cache." \
        || echo "⚠️ Xóa Cloudflare Edge Cache thất bại (tiếp tục)."
fi

# ------------------------------------------------------------------------------
# 4. KIỂM TRA PHẢN HỒI TOÀN DIỆN (FAIL-CLOSED)
# ------------------------------------------------------------------------------
echo "=== [4/4] Kiểm tra phản hồi trực tiếp hệ thống ==="
sleep 3
FE_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:3000/ || echo "000")
BE_CODE=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${BACKEND_BIND_PORT}/healthz/?strict=1" || echo "000")

echo "-> Phản hồi Frontend Next.js (port 3000): $FE_CODE"
echo "-> Phản hồi Backend Django strict healthz (port ${BACKEND_BIND_PORT}): $BE_CODE"

echo "--- Trạng thái Backend Service ---"
sudo systemctl status meophim-backend --no-pager | head -n 8 || true

echo "--- Trạng thái Realtime WebSocket Service ---"
sudo systemctl status meophim-realtime --no-pager | head -n 8 || true

echo "--- Trạng thái Celery Worker & Beat ---"
sudo systemctl status meophim-celery --no-pager | head -n 8 || true
if [ "$SERVER_ROLE_VAL" != "edge" ]; then
    sudo systemctl status meophim-celery-beat --no-pager | head -n 8 || true
fi

echo "--- Trạng thái Frontend PM2 ---"
if [ -n "$SUDO_USER" ]; then
    sudo -u "$DEPLOY_USER" -H pm2 status || true
else
    pm2 status || true
fi

echo "=========================================================================="
if [ "$BE_CODE" = "200" ] && ( [ "$SERVER_ROLE_VAL" = "core" ] || [ "$FE_CODE" = "200" ] ); then
    echo "✅ TOÀN BỘ HỆ THỐNG BACKEND & FRONTEND ĐÃ HOẠT ĐỘNG HOÀN HẢO!"
else
    echo "❌ LỖI KHỞI ĐỘNG: Backend=$BE_CODE | Frontend=$FE_CODE — kiểm tra log phía trên!"
    exit 1
fi
echo "=========================================================================="
