import os
from .base import *
from .base import _clean_env_value

SERVER_ROLE = 'edge'
ROOT_URLCONF = 'server.urls_edge'

# EDGE SERVER: Read-only for movie metadata, restricted user writes
if USE_POSTGRES and not DATABASE_URL:
    _edge_user = _clean_env_value(os.environ.get('POSTGRES_EDGE_USER', ''))
    _edge_pwd = _clean_env_value(os.environ.get('POSTGRES_EDGE_PASSWORD', ''))
    if _edge_user and _edge_pwd:
        DATABASES['default']['USER'] = _edge_user
        DATABASES['default']['PASSWORD'] = _edge_pwd
    if not DEBUG and not IS_TESTING and not (DATABASES['default'].get('PASSWORD') or '').strip():
        raise RuntimeError(
            "Database password (POSTGRES_EDGE_PASSWORD or POSTGRES_APP_PASSWORD) must be configured in production for EDGE server."
        )

# Completely decouple Django Admin from Edge
if 'django.contrib.admin' in INSTALLED_APPS:
    INSTALLED_APPS = [app for app in INSTALLED_APPS if app != 'django.contrib.admin']

# Edge does not run scheduled Celery crawlers
CELERY_BEAT_SCHEDULE = {}
