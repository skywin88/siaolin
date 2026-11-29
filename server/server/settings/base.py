import hashlib
import hmac
import logging
import os
import secrets
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

# BASE_DIR points to server/; ROOT_DIR points to project root
BASE_DIR = Path(__file__).resolve().parent.parent.parent
ROOT_DIR = BASE_DIR.parent


def _clean_env_value(val: str) -> str:
    """Strip outer whitespace and one layer of matching surrounding quotes."""
    s = str(val or '').strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    return s


def _load_env_file(env_path: Path):
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_path, override=False)
        return
    except ImportError:
        pass
    except Exception as exc:
        logger.warning("Failed to load env file %s: %s", env_path, exc)
        return

    # Minimal fallback when python-dotenv is absent in local venv (supports inline `#` comments)
    try:
        for raw_line in env_path.read_text(encoding='utf-8').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            key = key.strip()
            val = val.strip()
            if not key or key in os.environ:
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            elif ' #' in val or '\t#' in val:
                for sep in (' #', '\t#'):
                    if sep in val:
                        val = val.split(sep, 1)[0].rstrip()
            os.environ[key] = val
    except Exception as exc:
        logger.warning("Failed to parse env file %s: %s", env_path, exc)


# Load .env files BEFORE resolving storage directories so DATA_DIR_PATH / MEDIA_ROOT_PATH / LOGS_DIR_PATH take effect
_load_env_file(BASE_DIR / '.env')
_load_env_file(ROOT_DIR / '.env')


# Persistent Storage Root (e.g. GCP Persistent Disk mounted at /mnt/disks/db_data)
def _resolve_data_dir() -> Path:
    explicit = os.environ.get('DATA_DIR_PATH', '').strip()
    if explicit:
        p = Path(explicit).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            pass
    gcp_disk = Path('/mnt/disks/db_data')
    try:
        if gcp_disk.exists() and os.access(gcp_disk, os.W_OK):
            return gcp_disk
    except OSError:
        pass
    return BASE_DIR

DATA_DIR = _resolve_data_dir()

def _resolve_storage_path(env_key: str, subfolder: str, fallback: Path) -> Path:
    custom = os.environ.get(env_key, '').strip()
    if custom:
        p = Path(custom).expanduser()
    elif DATA_DIR != BASE_DIR:
        p = DATA_DIR / subfolder
    else:
        p = fallback
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p

TMP_DIR = _resolve_storage_path('TMP_DIR_PATH', 'tmp', Path(tempfile.gettempdir()))
MEDIA_ROOT = _resolve_storage_path('MEDIA_ROOT_PATH', 'media', BASE_DIR / 'static' / 'images')
LOGS_DIR = _resolve_storage_path('LOGS_DIR_PATH', 'logs', BASE_DIR / 'logs')

IS_TESTING = ('test' in sys.argv) or (len(sys.argv) > 0 and 'pytest' in sys.argv[0])
IS_RUNSERVER = any('runserver' in arg for arg in sys.argv)

SERVER_ROLE = os.environ.get('SERVER_ROLE', 'all').strip().lower()
DEBUG = os.environ.get('DEBUG', os.environ.get('DJANGO_DEBUG', 'False')).lower() in ('true', '1', 'yes')


_PLACEHOLDER_SECRET_PREFIXES = (
    'replace_with_',
    'change_me',
    'change-me',
    'your-secret',
    'your_secret',
    'placeholder',
    'changeme',
    'django-insecure-',
)

_PLACEHOLDER_SECRET_EXACT = frozenset({
    'secret',
    'changeme',
    'change-me',
    'change_me',
    'placeholder',
    'your-secret-here',
    'your_secret_here',
    'your-revalidate-secret',
    'your_revalidate_secret',
})


def _is_usable_secret(val: str, min_len: int = 32) -> bool:
    s = (val or '').strip()
    if len(s) < min_len:
        return False
    lower = s.lower()
    if lower in _PLACEHOLDER_SECRET_EXACT:
        return False
    return not any(lower.startswith(prefix) for prefix in _PLACEHOLDER_SECRET_PREFIXES)


def _get_or_create_secret_key() -> str:
    env_key = (os.environ.get('DJANGO_SECRET_KEY') or os.environ.get('SECRET_KEY') or '').strip()
    if _is_usable_secret(env_key, min_len=32):
        return env_key
    is_local_manage = IS_TESTING or IS_RUNSERVER or (
        len(sys.argv) > 1
        and os.path.basename(sys.argv[0]) == 'manage.py'
        and (
            sys.argv[1] in (
                'check', 'check_storage', 'makemigrations', 'migrate',
                'collectstatic', 'showmigrations', 'normalize_vietnamese_nfc',
                'crawl_movies', 'auto_sync_kkphim', 'run_auto_sync', 'resync_active_servers',
                'backup_database',
                'shell', 'dbshell', 'test', 'repair_movie_sync_status',
            )
            or sys.argv[1].startswith(('cleanup_', 'crawl_', 'audit_', 'repair_', 'backfill_', 'sync_'))
        )
    )
    if not DEBUG and not is_local_manage:
        raise RuntimeError(
            "DJANGO_SECRET_KEY must be configured with a strong non-placeholder value (>= 32 chars) in production."
        )
    secret_file = BASE_DIR / '.secret_key'
    try:
        if secret_file.exists():
            saved = secret_file.read_text(encoding='utf-8').strip()
            if _is_usable_secret(saved, min_len=50):
                return saved
        generated = secrets.token_urlsafe(64)
        secret_file.write_text(generated, encoding='utf-8')
        try:
            os.chmod(secret_file, 0o600)
        except OSError:
            pass
        return generated
    except OSError as exc:
        logger.warning("Unable to persist secret key file %s: %s", secret_file, exc)
        return secrets.token_urlsafe(64)


SECRET_KEY = _get_or_create_secret_key()
ALLOW_ANY_HOST = os.environ.get('ALLOW_ANY_HOST', 'False').lower() in ('true', '1', 'yes') or (
    DEBUG and os.environ.get('ALLOW_ALL_HOSTS', 'False').lower() in ('true', '1', 'yes')
)

# Central SITE_DOMAINS (comma-separated root domains, e.g. "example.com,example.net")
raw_site_domains = os.environ.get('SITE_DOMAINS', '')
SITE_DOMAIN_LIST = [d.strip().lower() for d in raw_site_domains.split(',') if d.strip()]


def _build_allowed_hosts():
    if ALLOW_ANY_HOST:
        return ['*']

    hosts, seen = [], set()

    def _add(h: str):
        h = h.strip().lower()
        if h and h not in seen:
            seen.add(h)
            hosts.append(h)

    # 1. Base localhost / loopback hosts (always safe)
    _add('localhost')
    _add('127.0.0.1')
    _add('testserver')

    # 2. Derive from SITE_DOMAINS (root, www, wildcard/subdomains, cdn)
    for dom in SITE_DOMAIN_LIST:
        _add(dom)
        _add(f"www.{dom}")
        _add(f".{dom}")
        _add(f"cdn.{dom}")

    # 3. Explicit ALLOWED_HOSTS env override (merges with above)
    raw_allowed = os.environ.get('ALLOWED_HOSTS', '')
    if raw_allowed:
        for h in raw_allowed.split(','):
            h_clean = h.strip().lower()
            if h_clean == '*':
                return ['*']
            _add(h_clean)

    return hosts


ALLOWED_HOSTS = _build_allowed_hosts()

_CSRF_AUTO_EXCLUDED_HOSTS = frozenset({
    '*',
    '0.0.0.0',
    'testserver',
    'backend',
})


def _build_csrf_trusted_origins():
    origins, seen = [], set()

    def _add(val: str):
        v = val.strip().rstrip('/')
        if v and v.startswith(('http://', 'https://')) and v not in seen:
            seen.add(v)
            origins.append(v)

    # 1. Derive from SITE_DOMAINS
    for dom in SITE_DOMAIN_LIST:
        _add(f"https://{dom}")
        _add(f"https://www.{dom}")
        _add(f"https://*.{dom}")

    # 2. Explicit CSRF_TRUSTED_ORIGINS env override
    raw_csrf = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
    if raw_csrf:
        for origin in raw_csrf.split(','):
            _add(origin)

    # 3. Derive from ALLOWED_HOSTS if explicit
    for host in ALLOWED_HOSTS:
        h = host.strip().lower()
        if not h or h in _CSRF_AUTO_EXCLUDED_HOSTS or h == '127.0.0.1':
            continue
        if ('.' not in h and h != 'localhost') or h.startswith('cdn.'):
            continue
        if h.startswith('.'):
            h = f"*{h}"
        if not h.startswith(('http://', 'https://')):
            _add(f"https://{h}")
            if DEBUG:
                _add(f"http://{h}")
        else:
            _add(h)

    if DEBUG or IS_TESTING:
        _add('http://localhost:3000')
        _add('http://127.0.0.1:3000')
        _add('http://localhost:8000')
        _add('http://127.0.0.1:8000')

    return origins


CSRF_TRUSTED_ORIGINS = _build_csrf_trusted_origins()

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',
    'storages',
    'channels',
    'core.apps.CoreConfig',
    'watch_together.apps.WatchTogetherConfig',
]

REST_FRAMEWORK = {
    'EXCEPTION_HANDLER': 'core.exceptions.custom_exception_handler',
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'core.authentication.CookieJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_PAGINATION_CLASS': 'core.pagination.SafePageNumberPagination',
    'PAGE_SIZE': 24,
    'DEFAULT_THROTTLE_RATES': {
        'auth_login': os.environ.get('AUTH_LOGIN_THROTTLE_RATE', '15/min'),
        'auth_register': os.environ.get('AUTH_REGISTER_THROTTLE_RATE', '10/min'),
        'telemetry': os.environ.get('TELEMETRY_THROTTLE_RATE', '30/min'),
        'ad_track': os.environ.get('AD_TRACK_THROTTLE_RATE', '60/min'),
        'search': os.environ.get('SEARCH_THROTTLE_RATE', '60/min'),
    },
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    # Token revocation is enforced via dedicated Redis 'security' cache (revoked_jti:{jti})
    # rather than rest_framework_simplejwt.token_blacklist DB migrations.
    # Keep ROTATE_REFRESH_TOKENS=False while token_blacklist is not installed so SimpleJWT
    # never silently rotates refresh tokens without blacklisting the prior JTI.
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    'UPDATE_LAST_LOGIN': False,
    'ALGORITHM': 'HS256',
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
}

MIDDLEWARE = [
    'core.middleware.DynamicIPHostMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.HotlinkProtectionMiddleware',
    'core.middleware.PublicApiCacheControlMiddleware',
]

ROOT_URLCONF = 'server.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'server.wsgi.application'
ASGI_APPLICATION = 'server.asgi.application'

# 1. DATABASE: PostgreSQL 16 + PgBouncer (Transaction Pooling Compatible) or SQLite
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()
USE_POSTGRES = os.environ.get('USE_POSTGRES', 'False').lower() in ('true', '1', 'yes')

DB_NAME = os.environ.get('POSTGRES_DB', 'factory_movie')
DB_USER = os.environ.get('POSTGRES_APP_USER') or os.environ.get('POSTGRES_USER', 'app_user')
DB_PASS = os.environ.get('POSTGRES_APP_PASSWORD') or os.environ.get('POSTGRES_PASSWORD', '')
DB_HOST = os.environ.get('DB_HOST') or os.environ.get('POSTGRES_HOST', 'localhost')
DB_PORT = os.environ.get('DB_PORT') or os.environ.get('POSTGRES_PORT', '6432')

if DATABASE_URL:
    import urllib.parse
    parsed_db = urllib.parse.urlparse(DATABASE_URL)
    if parsed_db.scheme in ('postgres', 'postgresql'):
        USE_POSTGRES = True
        DB_NAME = parsed_db.path.lstrip('/') or DB_NAME
        DB_USER = urllib.parse.unquote(parsed_db.username or '') or DB_USER
        DB_PASS = urllib.parse.unquote(parsed_db.password or '') or DB_PASS
        DB_HOST = parsed_db.hostname or DB_HOST
        DB_PORT = str(parsed_db.port or '5432')
    elif parsed_db.scheme == 'sqlite':
        USE_POSTGRES = False
        sqlite_custom_path = parsed_db.path or parsed_db.netloc

USE_PGBOUNCER = (
    os.environ.get('USE_PGBOUNCER', '').strip().lower() in ('true', '1', 'yes')
    or DB_HOST.strip().lower() == 'pgbouncer'
    or str(DB_PORT).strip() == '6432'
)
_raw_db_conn_max_age = os.environ.get('DB_CONN_MAX_AGE', os.environ.get('CONN_MAX_AGE', ''))
try:
    DB_CONN_MAX_AGE = (
        int(_raw_db_conn_max_age)
        if str(_raw_db_conn_max_age).strip() != ''
        else (0 if USE_PGBOUNCER else 60)
    )
except (TypeError, ValueError):
    DB_CONN_MAX_AGE = 0 if USE_PGBOUNCER else 60

if USE_POSTGRES:
    # NOTE: Never inject `-c statement_timeout=...` into PostgreSQL startup OPTIONS:
    # PgBouncer transaction pooling rejects startup parameter `statement_timeout`, and a
    # hardcoded 10s timeout kills migrations, backfills, and backups.
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': DB_NAME,
            'USER': DB_USER,
            'PASSWORD': DB_PASS,
            'HOST': DB_HOST,
            'PORT': DB_PORT,
            'CONN_MAX_AGE': DB_CONN_MAX_AGE,
            'CONN_HEALTH_CHECKS': True,
            'DISABLE_SERVER_SIDE_CURSORS': (
                True
                if USE_PGBOUNCER
                else os.environ.get('DISABLE_SERVER_SIDE_CURSORS', 'False').lower() in ('true', '1', 'yes')
            ),
            'OPTIONS': {
                'connect_timeout': int(os.environ.get('DB_CONNECT_TIMEOUT', 5)),
            },
        }
    }
else:
    sqlite_custom_path = _clean_env_value(os.environ.get('SQLITE_PATH', ''))
    if sqlite_custom_path:
        sqlite_file = Path(sqlite_custom_path).expanduser()
    elif DATA_DIR != BASE_DIR:
        sqlite_file = DATA_DIR / 'db.sqlite3'
    else:
        sqlite_file = BASE_DIR / 'db.sqlite3'
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': sqlite_file,
            'OPTIONS': {
                'timeout': 30,
            },
        }
    }

# 2. SPLIT REDIS CACHING (`redis_cache` vs `redis_core`) & RESILIENT CELERY QUEUE
def _normalize_redis_url_for_host(raw_url: str) -> str:
    url = str(raw_url or '').strip()
    if not url:
        return url
    if not Path('/.dockerenv').exists():
        for docker_host in ('redis', 'redis_core', 'redis_cache'):
            url = (
                url.replace(f'@{docker_host}:6379', '@127.0.0.1:6379')
                .replace(f'//{docker_host}:6379', '//127.0.0.1:6379')
            )
    return url


def _redis_url_with_db(raw_url: str, db_index: int) -> str:
    """Return a Redis URL pointing at `db_index` while preserving host/port/auth/scheme."""
    import urllib.parse
    url = str(raw_url or '').strip()
    if not url:
        return ''
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((
        parsed.scheme or 'redis',
        parsed.netloc,
        f'/{db_index}',
        parsed.query,
        parsed.fragment,
    ))


# Dedicated Redis DB index isolation when sharing a single Redis instance:
#   DB 0: REDIS_CACHE_URL (ephemeral API/page/HLS cache)
#   DB 1: REDIS_CORE_URL  (JWT revocations, locks, rate limits, telemetry)
#   DB 2: CELERY_BROKER_URL
#   DB 3: WT_REDIS_URL (Watch Together Channels & state)
#   DB 4: CELERY_RESULT_BACKEND
_env_redis_url = _normalize_redis_url_for_host(os.environ.get('REDIS_URL', '').strip())
REDIS_URL = _env_redis_url or 'redis://127.0.0.1:6379/0'

_env_redis_cache_url = _normalize_redis_url_for_host(os.environ.get('REDIS_CACHE_URL', '').strip())
REDIS_CACHE_URL = _env_redis_cache_url or _redis_url_with_db(REDIS_URL, 0)

_env_redis_core_url = _normalize_redis_url_for_host(os.environ.get('REDIS_CORE_URL', '').strip())
REDIS_CORE_URL = _env_redis_core_url or _redis_url_with_db(REDIS_URL, 1)


def _build_redis_cache_entry(location: str, *, ignore_exceptions: bool = True, timeout: int = 300) -> dict:
    try:
        import django_redis  # noqa: F401
        return {
            'BACKEND': 'django_redis.cache.RedisCache',
            'LOCATION': location,
            'TIMEOUT': timeout,
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                'IGNORE_EXCEPTIONS': ignore_exceptions,
                'SOCKET_CONNECT_TIMEOUT': int(os.environ.get('REDIS_SOCKET_CONNECT_TIMEOUT', 2)),
                'SOCKET_TIMEOUT': int(os.environ.get('REDIS_SOCKET_TIMEOUT', 2)),
                'RETRY_ON_TIMEOUT': True,
                'CONNECTION_POOL_KWARGS': {
                    'max_connections': int(os.environ.get('REDIS_MAX_CONNECTIONS', 100)),
                },
            },
        }
    except ImportError:
        return {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': location,
            'TIMEOUT': timeout,
        }


def _build_locmem_caches() -> dict:
    return {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'factory-movie-local-cache',
            'TIMEOUT': 300,
        },
        'security': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'factory-movie-security-cache',
            'TIMEOUT': 300,
        },
    }


def _configure_cache():
    """
    Configure split Redis cache aliases:
      - `default`  -> REDIS_CACHE_URL (fallback REDIS_URL): public API/page/HLS cache (ephemeral/LRU)
      - `security` -> REDIS_CORE_URL  (fallback REDIS_URL): JWT revocations, mutex locks, rate limits, telemetry
    In production (`not DEBUG and not IS_TESTING`), NEVER run a one-shot ping that permanently
    downgrades workers to LocMemCache on a transient Redis startup blip; rely on
    `IGNORE_EXCEPTIONS: True` so workers degrade gracefully and auto-recover on the next request.
    """
    if IS_TESTING or os.environ.get('USE_LOCMEM_CACHE', '').strip().lower() in ('true', '1', 'yes'):
        return _build_locmem_caches()

    cache_url = REDIS_CACHE_URL
    core_url = REDIS_CORE_URL or cache_url
    if not cache_url:
        return _build_locmem_caches()

    if DEBUG or IS_RUNSERVER:
        # In local development / runserver, gracefully fall back to LocMemCache if local Redis is not running.
        try:
            import redis
            client = redis.from_url(cache_url, socket_connect_timeout=0.5, socket_timeout=0.5)
            client.ping()
        except Exception as exc:
            logger.info("Local Redis unavailable in dev mode (%s); falling back to LocMemCache.", exc)
            return _build_locmem_caches()

    sec_ignore = os.environ.get('SECURITY_CACHE_IGNORE_EXCEPTIONS', 'True').strip().lower() in ('true', '1', 'yes')
    return {
        'default': _build_redis_cache_entry(cache_url, ignore_exceptions=True, timeout=300),
        'security': _build_redis_cache_entry(core_url, ignore_exceptions=sec_ignore, timeout=300),
    }


CACHES = _configure_cache()


def _configure_channel_layers() -> dict:
    """
    Configure Django Channels layer for Watch Together:
      - RedisChannelLayer on REDIS_CORE_URL DB 3 (prefix 'wt:') when Redis is available.
      - InMemoryChannelLayer fallback during tests or when Redis is unavailable locally.
    """
    in_memory = {
        'default': {
            'BACKEND': 'channels.layers.InMemoryChannelLayer',
        }
    }
    if (
        IS_TESTING
        or os.environ.get('USE_INMEMORY_CHANNEL_LAYER', '').strip().lower() in ('true', '1', 'yes')
        or os.environ.get('USE_LOCMEM_CACHE', '').strip().lower() in ('true', '1', 'yes')
        or not REDIS_CORE_URL
    ):
        return in_memory

    wt_redis_url = _redis_url_with_db(REDIS_CORE_URL, 3)
    if DEBUG or IS_RUNSERVER:
        try:
            import redis
            client = redis.from_url(wt_redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
            client.ping()
        except Exception as exc:
            logger.info("Local Redis unavailable for Channels (%s); falling back to InMemoryChannelLayer.", exc)
            return in_memory

    return {
        'default': {
            'BACKEND': 'channels_redis.core.RedisChannelLayer',
            'CONFIG': {
                'hosts': [wt_redis_url],
                'prefix': 'wt:',
                'capacity': 1500,
                'expiry': 10,
            },
        }
    }


CHANNEL_LAYERS = _configure_channel_layers()
WT_REDIS_URL = _redis_url_with_db(REDIS_CORE_URL, 3) if REDIS_CORE_URL else ''


def _build_wt_ice_servers() -> list:
    import json
    default_servers = [
        {'urls': ['stun:stun.l.google.com:19302', 'stun:stun1.l.google.com:19302']},
    ]
    raw_ice = _clean_env_value(os.environ.get('WT_ICE_SERVERS', ''))
    servers = default_servers
    if raw_ice:
        try:
            parsed = json.loads(raw_ice)
            if isinstance(parsed, list) and parsed:
                servers = parsed
        except (ValueError, TypeError) as exc:
            logger.warning("Invalid WT_ICE_SERVERS JSON (%s); using default STUN servers.", exc)

    turn_url = _clean_env_value(os.environ.get('WT_TURN_URL', ''))
    if turn_url:
        turn_urls = [u.strip() for u in turn_url.split(',') if u.strip()]
        if turn_urls:
            turn_entry = {'urls': turn_urls}
            turn_user = _clean_env_value(os.environ.get('WT_TURN_USERNAME', ''))
            turn_cred = _clean_env_value(os.environ.get('WT_TURN_CREDENTIAL', ''))
            if turn_user:
                turn_entry['username'] = turn_user
            if turn_cred:
                turn_entry['credential'] = turn_cred
            servers = list(servers) + [turn_entry]
    return servers


WT_ICE_SERVERS = _build_wt_ice_servers()

_env_celery_broker = _normalize_redis_url_for_host(os.environ.get('CELERY_BROKER_URL', '').strip())
CELERY_BROKER_URL = _env_celery_broker or _redis_url_with_db(
    REDIS_CORE_URL or REDIS_URL or 'redis://127.0.0.1:6379/2', 2
)
_env_celery_result = _normalize_redis_url_for_host(os.environ.get('CELERY_RESULT_BACKEND', '').strip())
CELERY_RESULT_BACKEND = _env_celery_result or _redis_url_with_db(
    CELERY_BROKER_URL or REDIS_CORE_URL or 'redis://127.0.0.1:6379/4', 4
)
CELERY_BROKER_CONNECTION_RETRY = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_MAX_RETRIES = int(os.environ.get('CELERY_BROKER_CONNECTION_MAX_RETRIES', 10))
CELERY_RESULT_EXPIRES = int(os.environ.get('CELERY_RESULT_EXPIRES', 3600))
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_MAX_TASKS_PER_CHILD = int(os.environ.get('CELERY_WORKER_MAX_TASKS_PER_CHILD', 200))
CELERY_WORKER_MAX_MEMORY_PER_CHILD = int(os.environ.get('CELERY_WORKER_MAX_MEMORY_PER_CHILD', 400000))
CELERY_BROKER_TRANSPORT_OPTIONS = {
    'connect_timeout': int(os.environ.get('CELERY_SOCKET_CONNECT_TIMEOUT', 5)),
    'socket_timeout': int(os.environ.get('CELERY_SOCKET_TIMEOUT', 10)),
    'retry_on_timeout': True,
    'max_retries': 3,
    'visibility_timeout': int(os.environ.get('CELERY_VISIBILITY_TIMEOUT', 7200)),
}

def _derive_namespaced_secret(env_name: str, namespace: str) -> str:
    """
    Read a dedicated secret env var when configured (>= 32 non-placeholder chars),
    otherwise derive a domain-separated key via HKDF-Extract/Expand (HMAC-SHA256)
    from SECRET_KEY so keys across subsystems never reuse raw SECRET_KEY material.
    """
    env_val = _clean_env_value(os.environ.get(env_name, ''))
    if _is_usable_secret(env_val, min_len=32):
        return env_val
    prk = hmac.new(namespace.encode('utf-8'), SECRET_KEY.encode('utf-8'), hashlib.sha256).digest()
    okm = hmac.new(prk, f"{namespace}:v1\x01".encode('utf-8'), hashlib.sha256).hexdigest()
    return okm


# 3. CROSS-VPS SYNCHRONIZATION & ISR REVALIDATION SETTINGS
INTERNAL_SYNC_SECRET = _derive_namespaced_secret('INTERNAL_SYNC_SECRET', 'meophim:dual-vps-sync-hmac')
# Use direct REVALIDATE_SECRET (or direct env INTERNAL_SYNC_SECRET) matching client/pages/api/revalidate.ts;
# NEVER fall back to HKDF-derived INTERNAL_SYNC_SECRET which causes 401 mismatch with Next.js.
REVALIDATE_SECRET = (
    _clean_env_value(os.environ.get('REVALIDATE_SECRET', ''))
    or _clean_env_value(os.environ.get('INTERNAL_SYNC_SECRET', ''))
)
CHAT_ENCRYPTION_KEY = _derive_namespaced_secret('CHAT_ENCRYPTION_KEY', 'meophim:chat-fernet-encryption')
EDGE_INTERNAL_URL = os.environ.get('EDGE_INTERNAL_URL', 'http://127.0.0.1:8000').rstrip('/')
CORE_INTERNAL_URL = os.environ.get('CORE_INTERNAL_URL', 'http://127.0.0.1:8001').rstrip('/')
FRONTEND_INTERNAL_URL = os.environ.get('FRONTEND_INTERNAL_URL', 'http://127.0.0.1:3000').rstrip('/')
NEXTJS_REVALIDATE_URL = (
    os.environ.get('NEXTJS_REVALIDATE_URL', '').strip()
    or f"{FRONTEND_INTERNAL_URL.rstrip('/')}/api/revalidate"
)
TMDB_API_KEY = os.getenv('TMDB_API_KEY', '').strip()

# 4. OBJECT STORAGE (Cloudflare R2 / AWS S3 / MinIO)
USE_S3_STORAGE = os.environ.get('USE_S3_STORAGE', 'False').lower() in ('true', '1', 'yes')
S3_ENDPOINT_URL = os.environ.get('S3_ENDPOINT_URL', 'https://<account_id>.r2.cloudflarestorage.com')
S3_ACCESS_KEY_ID = os.environ.get('S3_ACCESS_KEY_ID', '')
S3_SECRET_ACCESS_KEY = os.environ.get('S3_SECRET_ACCESS_KEY', '')
S3_BUCKET_NAME = os.environ.get('S3_BUCKET_NAME', 'movie-hls-bucket')
S3_REGION_NAME = os.environ.get('S3_REGION_NAME', 'auto')
_cdn_domain_env = os.environ.get('CDN_PUBLIC_DOMAIN', '').strip()
if _cdn_domain_env:
    CDN_PUBLIC_DOMAIN = _cdn_domain_env
elif SITE_DOMAIN_LIST:
    CDN_PUBLIC_DOMAIN = f"https://cdn.{SITE_DOMAIN_LIST[0]}"
else:
    CDN_PUBLIC_DOMAIN = ''

# 5. STREAMING SECURITY (Signed URL, AES-128, Hotlink)
ENABLE_BACKEND_STREAM_PROXY = os.getenv("ENABLE_BACKEND_STREAM_PROXY", "true").lower() in ("true", "1", "yes")
STREAM_TOKEN_SECRET = _derive_namespaced_secret('STREAM_TOKEN_SECRET', 'meophim:stream-token-fernet')
STREAM_SIGNING_SECRET = _derive_namespaced_secret('STREAM_SIGNING_SECRET', 'meophim:stream-signing-hmac')
STREAM_URL_TTL_SECONDS = int(os.environ.get('STREAM_URL_TTL_SECONDS', 10800))  # 3 hours default
ENABLE_HOTLINK_PROTECTION = os.environ.get('ENABLE_HOTLINK_PROTECTION', 'False').lower() in ('true', '1', 'yes')
ENFORCE_STRICT_HLS_REFERER = os.environ.get('ENFORCE_STRICT_HLS_REFERER', 'False').lower() in ('true', '1', 'yes')
HLS_MANIFEST_RATE_LIMIT_PER_10S = int(os.environ.get('HLS_MANIFEST_RATE_LIMIT_PER_10S', 60))
HLS_SEGMENT_RATE_LIMIT_PER_10S = int(os.environ.get('HLS_SEGMENT_RATE_LIMIT_PER_10S', 180))
ALLOWED_STREAM_DOMAINS = [d.strip() for d in os.environ.get('ALLOWED_STREAM_DOMAINS', '').split(',') if d.strip()]
USE_STREAM_OBFUSCATION = os.environ.get('USE_STREAM_OBFUSCATION', 'True').lower() in ('true', '1', 'yes')

_hls_output_custom_path = _clean_env_value(os.environ.get('HLS_OUTPUT_ROOT_PATH', ''))
HLS_OUTPUT_ROOT = (
    Path(_hls_output_custom_path).expanduser()
    if _hls_output_custom_path
    else BASE_DIR / 'static' / 'hls'
)
try:
    os.makedirs(HLS_OUTPUT_ROOT, exist_ok=True)
except OSError as exc:
    logger.warning("Unable to ensure HLS_OUTPUT_ROOT %s: %s", HLS_OUTPUT_ROOT, exc)

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.BCryptSHA256PasswordHasher',
    'django.contrib.auth.hashers.ScryptPasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
MEDIA_URL = '/images/'
STATICFILES_DIRS = [BASE_DIR / 'static']
# MEDIA_ROOT is resolved above using DATA_DIR / MEDIA_ROOT_PATH
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Strict Zero-Trust CORS Configuration (never wildcard in production)
CORS_ALLOW_ALL_ORIGINS = (
    DEBUG
    and os.environ.get('CORS_ALLOW_ALL_ORIGINS', 'False').lower() in ('true', '1', 'yes')
)


def _build_cors_origins():
    configured = os.environ.get('CORS_ALLOWED_ORIGINS', '')
    res, seen = [], set()

    def add(origin):
        o = origin.strip().rstrip('/')
        if o and o.startswith(('http://', 'https://')) and o not in seen:
            seen.add(o)
            res.append(o)

    if configured:
        for item in configured.split(','):
            add(item)
    if DEBUG:
        add('http://localhost:3000')
        add('http://127.0.0.1:3000')
    return res


CORS_ALLOWED_ORIGINS = _build_cors_origins()
CORS_ALLOW_CREDENTIALS = True

# Cookie, Session & Transport Security Hardening
_cookie_domain = os.environ.get('COOKIE_DOMAIN', os.environ.get('SESSION_COOKIE_DOMAIN', '')).strip()
SESSION_COOKIE_DOMAIN = _cookie_domain if _cookie_domain else None
CSRF_COOKIE_DOMAIN = _cookie_domain if _cookie_domain else None
SESSION_ENGINE = 'django.contrib.sessions.backends.cache'
SESSION_CACHE_ALIAS = 'security'
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'SAMEORIGIN'
# SAMEORIGIN is intentionally required for same-origin embedded player frames
SILENCED_SYSTEM_CHECKS = ['security.W019', 'security.W008']
# security.W008 silenced: SSL redirect is offloaded to Nginx reverse proxy to allow internal loopback calls
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_SSL_REDIRECT = (
    (not DEBUG)
    and (not IS_TESTING)
    and (not IS_RUNSERVER)
    and (os.environ.get('SECURE_SSL_REDIRECT', 'False').lower() in ('true', '1', 'yes'))
)
SECURE_REDIRECT_EXEMPT = [
    r'^api/healthz/?$',
    r'^/?api/healthz/?$',
    r'^healthz/?$',
    r'^/?healthz/?$',
    r'^/?api/internal/',
    r'^/?api/movies/dashboard-curated/?$',
    r'^/?api/hero-banners/?$',
]

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# 6. EMAIL SMTP GATEWAY
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'in-v3.mailjet.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('true', '1', 'yes')
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get(
    'DEFAULT_FROM_EMAIL',
    f"MeoPhim <noreply@{SITE_DOMAIN_LIST[0] if SITE_DOMAIN_LIST else 'localhost'}>"
)
EMAIL_TIMEOUT = 12

# 6b. CLOUDFLARE TURNSTILE CAPTCHA (ZERO-TRUST AUTH)
TURNSTILE_ENABLED = (
    False
    if IS_TESTING
    else _clean_env_value(os.environ.get('TURNSTILE_ENABLED', 'True')).lower() in ('true', '1', 'yes')
)
TURNSTILE_SECRET_KEY = _clean_env_value(os.environ.get('TURNSTILE_SECRET_KEY', ''))
TURNSTILE_ALLOWED_HOSTNAMES = [
    cleaned_h.lower()
    for h in _clean_env_value(os.environ.get('TURNSTILE_ALLOWED_HOSTNAMES', '')).split(',')
    if (cleaned_h := _clean_env_value(h))
]

# CELERY BEAT AUTO-SYNC SCHEDULE & REALTIME ANALYTICS ROLLUP
from celery.schedules import crontab

CELERY_TIMEZONE = 'Asia/Ho_Chi_Minh'
CELERY_ENABLE_UTC = False

CELERY_BEAT_SCHEDULE = {
    'auto_sync_fast_feed_5m': {
        'task': 'core.tasks.auto_sync_fast_feed_task',
        'schedule': 300.0,
        'args': (3,),
    },
    'auto_sync_ongoing_sweep_90m': {
        'task': 'core.tasks.auto_sync_ongoing_sweep_task',
        'schedule': 5400.0,
        'args': (120,),
    },
    'flush_redis_view_buffer_10m': {
        'task': 'core.tasks.flush_redis_views_buffer_task',
        'schedule': 600.0,
    },
    'rollup_realtime_analytics_5m': {
        'task': 'core.tasks.rollup_realtime_analytics_task',
        'schedule': 300.0,
    },
    'archive_daily_analytics_midnight': {
        'task': 'core.tasks.archive_daily_analytics_task',
        'schedule': crontab(hour=0, minute=5),
    },
    'reset_daily_views_midnight': {
        'task': 'core.tasks.reset_periodic_views_task',
        'schedule': crontab(hour=0, minute=0),
    },
    'retry_sync_outbox_2m': {
        'task': 'core.tasks.retry_sync_outbox_task',
        'schedule': 120.0,
    },
    'shred_expired_chat_messages_10m': {
        'task': 'core.tasks.shred_expired_chat_messages_task',
        'schedule': 600.0,
    },
    'flush_ad_metrics_60s': {
        'task': 'core.tasks.flush_ad_metrics_task',
        'schedule': 60.0,
    },
    'flush_watch_progress_buffer_30s': {
        'task': 'core.tasks.flush_watch_progress_buffer_task',
        'schedule': 30.0,
    },
    'flush_user_watch_time_60s': {
        'task': 'core.tasks.flush_user_watch_time_task',
        'schedule': 60.0,
    },
    'cleanup_stale_watch_rooms_5m': {
        'task': 'watch_together.tasks.cleanup_stale_watch_rooms',
        'schedule': 300.0,
    },
}

# 7. PRODUCTION LOGGING & ANTI-ENOSPC ROTATION
# LOGS_DIR is resolved above using DATA_DIR / LOGS_DIR_PATH
try:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

_USE_WATCHED_FILE_HANDLER = os.name != 'nt' and not DEBUG
_LOG_FILE_HANDLER = {
    'level': 'WARNING',
    'class': 'logging.handlers.WatchedFileHandler' if _USE_WATCHED_FILE_HANDLER else 'logging.handlers.RotatingFileHandler',
    'filename': str(LOGS_DIR / 'django.log'),
    'formatter': 'standard',
    'encoding': 'utf-8',
}
if not _USE_WATCHED_FILE_HANDLER:
    _LOG_FILE_HANDLER['maxBytes'] = 10 * 1024 * 1024
    _LOG_FILE_HANDLER['backupCount'] = 3

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'standard': {
            'format': '[%(asctime)s] [%(levelname)s] [%(name)s:%(lineno)d]: %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'simple': {
            'format': '[%(levelname)s] %(message)s',
        },
    },
    'handlers': {
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'formatter': 'standard',
        },
        'file': _LOG_FILE_HANDLER,
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'core': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}
