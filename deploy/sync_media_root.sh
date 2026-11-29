#!/usr/bin/env bash
# ==============================================================================
# MEOPHIM - MEDIA_ROOT SINGLE SOURCE OF TRUTH
# Đảm bảo Nginx `alias $APP_DIR/server/media/` LUÔN trỏ đúng thư mục Django ghi file
# upload (settings.MEDIA_ROOT), dù MEDIA_ROOT nằm trên GCP disk (/mnt/disks/db_data/media),
# /var/data/meophim/media, server/static/images (fallback) hay server/media.
#
# Usage: bash deploy/sync_media_root.sh <APP_DIR> <OWNER_USER>
# ==============================================================================
set -uo pipefail

APP_DIR="${1:?APP_DIR required}"
OWNER_USER="${2:-$(stat -c '%U' "$APP_DIR")}"
VENV_PYTHON="$APP_DIR/server/.venv/bin/python"
LINK_PATH="$APP_DIR/server/media"

as_root() {
    if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

if [ ! -x "$VENV_PYTHON" ]; then
    echo "⚠️  [media-sync] Không tìm thấy $VENV_PYTHON — bỏ qua đồng bộ MEDIA_ROOT."
    exit 0
fi

RESOLVED_MEDIA_ROOT="$(
    cd "$APP_DIR/server" && "$VENV_PYTHON" manage.py shell -c \
        "from django.conf import settings; print('MEDIA_ROOT=' + str(settings.MEDIA_ROOT))" 2>/dev/null \
        | grep '^MEDIA_ROOT=' | tail -n1 | cut -d= -f2-
)"

if [ -z "$RESOLVED_MEDIA_ROOT" ]; then
    echo "⚠️  [media-sync] Không đọc được settings.MEDIA_ROOT — giữ nguyên $LINK_PATH."
    exit 0
fi

as_root mkdir -p "$RESOLVED_MEDIA_ROOT"
for sub in hero_banners hero_previews posters uploads ads assets branding subtitles private_uploads; do
    as_root mkdir -p "$RESOLVED_MEDIA_ROOT/$sub"
done
as_root chown -R "$OWNER_USER:www-data" "$RESOLVED_MEDIA_ROOT" 2>/dev/null || true
as_root chmod -R u+rwX,g+rwX,o+rX "$RESOLVED_MEDIA_ROOT" 2>/dev/null || true
as_root chmod 750 "$RESOLVED_MEDIA_ROOT/private_uploads" 2>/dev/null || true

# Cho phép Nginx (www-data) đi xuyên qua các thư mục cha (vd: /mnt/disks/db_data, /home/<user>)
parent="$(dirname "$RESOLVED_MEDIA_ROOT")"
while [ -n "$parent" ] && [ "$parent" != "/" ]; do
    as_root chmod o+x "$parent" 2>/dev/null || true
    parent="$(dirname "$parent")"
done

TARGET_REAL="$(readlink -f "$RESOLVED_MEDIA_ROOT")"
LINK_REAL="$(readlink -f "$LINK_PATH" 2>/dev/null || true)"

if [ "$TARGET_REAL" = "$LINK_REAL" ]; then
    echo "✅ [media-sync] $LINK_PATH đã khớp MEDIA_ROOT ($TARGET_REAL)."
    exit 0
fi

if [ -L "$LINK_PATH" ]; then
    as_root ln -sfn "$TARGET_REAL" "$LINK_PATH"
elif [ -d "$LINK_PATH" ]; then
    # Di chuyển file cũ (không ghi đè) sang MEDIA_ROOT thật rồi thay bằng symlink
    as_root cp -an "$LINK_PATH/." "$TARGET_REAL/" 2>/dev/null || true
    BACKUP="$LINK_PATH.bak.$(date +%Y%m%d%H%M%S)"
    as_root mv "$LINK_PATH" "$BACKUP"
    as_root ln -sfn "$TARGET_REAL" "$LINK_PATH"
    echo "ℹ️  [media-sync] Đã sao lưu thư mục media cũ tại $BACKUP"
else
    as_root ln -sfn "$TARGET_REAL" "$LINK_PATH"
fi
as_root chown -h "$OWNER_USER:www-data" "$LINK_PATH" 2>/dev/null || true
echo "✅ [media-sync] $LINK_PATH -> $TARGET_REAL"
