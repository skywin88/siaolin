import os
from .base import *
from .base import _clean_env_value

SERVER_ROLE = 'core'
ROOT_URLCONF = 'server.urls_core'

# CORE SERVER: Full administrative & database privileges
if USE_POSTGRES and not DATABASE_URL:
    _core_user = _clean_env_value(os.environ.get('POSTGRES_CORE_USER', ''))
    _core_pwd = _clean_env_value(os.environ.get('POSTGRES_CORE_PASSWORD', ''))
    if _core_user and _core_pwd:
        DATABASES['default']['USER'] = _core_user
        DATABASES['default']['PASSWORD'] = _core_pwd
    if not DEBUG and not IS_TESTING and not (DATABASES['default'].get('PASSWORD') or '').strip():
        raise RuntimeError(
            "Database password (POSTGRES_CORE_PASSWORD or POSTGRES_APP_PASSWORD) must be configured in production for CORE server."
        )

# Keep Admin, Crawler, and Celery beat active
