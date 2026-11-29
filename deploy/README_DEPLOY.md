# MeoPhim Zero-Touch Deployment & Operations Guide

> **Target Architecture:** Ubuntu 24.04 LTS (Google Cloud VPS)  
> **Backend:** Django 5.x + Gunicorn on `127.0.0.1:8000` via systemd (`meophim-backend.service`)  
> **Frontend:** Next.js 14+ on `127.0.0.1:3000` via PM2 (`ecosystem.config.js`)  
> **Web Server:** Nginx Reverse Proxy with Dynamic SSL & Rate Limiting  
> **Persistent Disk:** Google Cloud Persistent Disk mounted at `/mnt/disks/db_data`  

---

## 1. Quick Deploy & Domain Switch (1 Command)

To deploy or switch to a completely new domain, simply run from repository root:

```bash
chmod +x deploy/deploy.sh
./deploy/deploy.sh --domain yourdomain.com
```

### What `deploy.sh` automatically does:
1. Detects `/mnt/disks/db_data` and configures `DATA_DIR_PATH`, `MEDIA_ROOT_PATH`, `LOGS_DIR_PATH`, and `TMP_DIR_PATH`.
2. Updates `server/.env` (`SITE_DOMAINS`, `ALLOW_ANY_HOST=true`) and `client/.env` (`NEXT_PUBLIC_SITE_URL`, `NEXT_PUBLIC_CDN_URL`).
3. Updates Python virtualenv, runs latest migrations (`migrate`), and collects static files (`collectstatic`).
4. Builds the Next.js production bundle and reloads PM2 with zero downtime.
5. Populates and activates `/etc/nginx/sites-available/yourdomain.com.conf` from `nginx/site.conf.template` and reloads Nginx.
6. Installs and restarts `meophim-backend.service` via systemd.
7. Executes an automated health check against `http://127.0.0.1:8000/api/health/`.

---

## 2. Google Cloud Persistent Disk Setup (`/mnt/disks/db_data`)

If mounting a separate Persistent Disk for PostgreSQL/SQLite, Media, and Logs:

```bash
# 1. Format disk (first time only)
sudo mkfs.ext4 -m 0 -E lazy_itable_init=0,lazy_journal_init=0,discard /dev/sdb

# 2. Create mount point & mount
sudo mkdir -p /mnt/disks/db_data
sudo mount -o discard,defaults /dev/sdb /mnt/disks/db_data

# 3. Grant ownership to current user
sudo chown -R $USER:$USER /mnt/disks/db_data

# 4. Auto-mount on reboot (add to /etc/fstab)
echo "/dev/sdb /mnt/disks/db_data ext4 discard,defaults,nofail 0 2" | sudo tee -a /etc/fstab
```

The system automatically detects `/mnt/disks/db_data` upon deploy and writes:
- Media files to `/mnt/disks/db_data/media`
- Logs to `/mnt/disks/db_data/logs`
- Temp trims to `/mnt/disks/db_data/tmp`
- SQLite (if used) to `/mnt/disks/db_data/db.sqlite3`

---

## 3. SSL / TLS Certificate (Let's Encrypt)

Run Certbot to generate certificates for your domains:

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d yourdomain.com -d www.yourdomain.com -d cdn.yourdomain.com
```

---

## 4. System Health Check & Diagnostics

Inspect live system health:

```bash
curl -sS http://127.0.0.1:8000/api/health/ | jq .
```

### Response Format:
```json
{
  "status": "ok",
  "database": {
    "ok": true,
    "pending_migrations": 0,
    "latency_ms": 1.2
  },
  "redis_core": {
    "ok": true,
    "latency_ms": 0.8
  },
  "redis_cache": {
    "ok": true,
    "latency_ms": 0.5
  },
  "disk_writable": {
    "ok": true,
    "paths": {
      "data": true,
      "media": true,
      "logs": true,
      "tmp": true
    }
  },
  "time": "2026-11-25T08:55:00.000Z"
}
```

> **Fail-Open Policy:** If Redis times out or is stopped, `status` returns `"degraded"` with HTTP `200` so load balancers do not drop traffic. HTTP `503` is only returned if the primary database is unreachable.

---

## 5. Systemd Service Management

```bash
# View backend status
sudo systemctl status meophim-backend.service

# View live backend logs
sudo journalctl -u meophim-backend.service -f

# View PM2 frontend status
pm2 status
pm2 logs
```
