import functools
import logging
import sys
import threading
import uuid

import requests
from django.core.cache import cache
from rest_framework.permissions import BasePermission

from core.cache_keys import (
    ACTIVE_SERVER_NODES_KEY,
    bump_hero_version,
    bump_movie_catalog_version,
    bump_server_nodes_version,
    bump_site_config_version_cache,
    clear_user_revocation_keys,
    invalidate_ads_caches,
    invalidate_hero_caches,
    invalidate_movie_caches,
    invalidate_site_settings_caches,
    invalidate_taxonomy_caches,
    set_user_revocation_keys,
)
from core.middleware import get_client_ip
from core.models import AdminAuditLog, Movie
from core.permissions import (
    ADMIN_AND_ABOVE_ROLES,
    ALL_ADMIN_ROLES,
    EDITOR_AND_ABOVE_ROLES,
    SUPERADMIN_ONLY_ROLES,
    IsAdminOrSuperAdmin,
    IsAuthenticatedStaffRole,
    IsEditorOrAbove,
    IsModeratorOrAbove,
    IsSuperAdmin,
    authenticate_request_user,
    resolve_user_role,
)
from core.services.security import get_security_cache, is_safe_public_url, ssrf_safe_fetch
from core.tasks import (
    _is_celery_worker_active,
    auto_heal_report_task,
    check_servers_health_task,
    jit_sync_movie_task,
    repair_incomplete_movies_task,
    run_crawler_celery_task,
    transcode_and_upload_hls_task,
)

logger = logging.getLogger('core.views.admin_suite_views')

_FACADE_MODULE_NAME = 'core.views.admin_suite_views'
_FACADE_CALL_STACK = threading.local()


def _facade_attr(name: str, default=None):
    """
    Resolve an attribute from `core.views.admin_suite_views` if loaded so that
    `@patch('core.views.admin_suite_views.XXX')` intercepts calls inside split submodules.
    """
    facade = sys.modules.get(_FACADE_MODULE_NAME)
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


def _facade_callable(name: str, impl_fn):
    """
    Wrap a shared helper so patching its name on `core.views.admin_suite_views`
    transparently intercepts calls from every domain submodule without recursion.
    """
    @functools.wraps(impl_fn)
    def _wrapper(*args, **kwargs):
        active = getattr(_FACADE_CALL_STACK, 'names', None)
        if active is None:
            active = set()
            _FACADE_CALL_STACK.names = active
        if name not in active:
            candidate = _facade_attr(name, None)
            if candidate is not None and candidate is not _wrapper and callable(candidate):
                active.add(name)
                try:
                    return candidate(*args, **kwargs)
                finally:
                    active.discard(name)
        return impl_fn(*args, **kwargs)

    return _wrapper


class IsModeratorReadOrEditorWrite(BasePermission):
    """Read-only methods (GET/HEAD/OPTIONS) require Moderator+; write mutations require Editor+."""

    message = 'Yêu cầu quyền Biên tập viên (Editor) trở lên để thực hiện thay đổi.'

    def has_permission(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return IsModeratorOrAbove().has_permission(request, view)
        return IsEditorOrAbove().has_permission(request, view)


def _parse_uuid_safe(val):
    """Safely parse a UUID string without raising ValueError/ValidationError."""
    if not val:
        return None
    try:
        return uuid.UUID(str(val).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def _parse_uuid_list_safe(values) -> list[uuid.UUID]:
    parsed = []
    if not isinstance(values, (list, tuple)):
        return parsed
    for item in values:
        uid = _parse_uuid_safe(item)
        if uid is not None:
            parsed.append(uid)
    return parsed


def _log_admin_action_impl(request, user, action, target_model='', target_id='', details=''):
    """Ghi nhận nhật ký kiểm toán hành vi quản trị (Admin Audit Logging)."""
    try:
        ip = _facade_attr('get_client_ip', get_client_ip)(request)
        AdminAuditLog.objects.create(
            user=user if (user and getattr(user, 'is_authenticated', False)) else None,
            username=getattr(user, 'username', 'system'),
            action=action,
            target_model=target_model,
            target_id=str(target_id) if target_id else '',
            ip_address=ip,
            details=str(details) if details else '',
        )
    except Exception as exc:
        logger.warning("Failed writing AdminAuditLog: %s", exc)


_log_admin_action = _facade_callable('_log_admin_action', _log_admin_action_impl)


# ==============================================================================
# AUTH & RBAC HELPERS
# ==============================================================================

def _invalidate_movie_cache_impl(movie_id=None, slug=None, bump_version: bool = True):
    """Xóa bộ nhớ đệm mục tiêu qua core.cache_keys.invalidate_movie_caches SSOT."""
    if movie_id and not slug:
        try:
            uid = _parse_uuid_safe(movie_id)
            if uid is not None:
                m = Movie.objects.filter(_id=uid).only('slug').first()
                if m and m.slug:
                    slug = m.slug
        except Exception:
            pass
    elif slug and not movie_id:
        try:
            m = Movie.objects.filter(slug=slug).only('_id').first()
            if m:
                movie_id = str(m._id)
        except Exception:
            pass

    _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
        movie_id=movie_id, slug=slug, bump_catalog=True
    )
    _facade_attr('bump_hero_version', bump_hero_version)()
    if bump_version:
        try:
            from core.views.site_config_views import bump_site_config_version
            bump_site_config_version()
        except Exception:
            pass


_invalidate_movie_cache = _facade_callable('_invalidate_movie_cache', _invalidate_movie_cache_impl)


def _invalidate_taxonomy_cache_impl(collection_slug: str | None = None):
    """Xóa cache danh mục và thể loại phim qua core.cache_keys.invalidate_taxonomy_caches."""
    _facade_attr('invalidate_taxonomy_caches', invalidate_taxonomy_caches)(
        collection_slug=collection_slug
    )


_invalidate_taxonomy_cache = _facade_callable('_invalidate_taxonomy_cache', _invalidate_taxonomy_cache_impl)


def _invalidate_ads_cache_impl():
    """Xóa có chọn lọc các cache key của phân hệ Quảng cáo qua core.cache_keys SSOT."""
    try:
        from core.views.ad_views import _invalidate_ads_cache as _ad_views_invalidate
        _ad_views_invalidate()
    except Exception:
        _facade_attr('invalidate_ads_caches', invalidate_ads_caches)()
    try:
        from core.views.site_config_views import bump_site_config_version
        bump_site_config_version()
    except Exception:
        pass


_invalidate_ads_cache = _facade_callable('_invalidate_ads_cache', _invalidate_ads_cache_impl)


def _invalidate_site_settings_cache_impl():
    """Xóa có chọn lọc các cache cấu hình hệ thống, SEO và bảo mật luồng phát qua core.cache_keys SSOT."""
    _facade_attr('invalidate_site_settings_caches', invalidate_site_settings_caches)()
    try:
        from core.views.site_config_views import bump_site_config_version
        bump_site_config_version()
    except Exception:
        pass


_invalidate_site_settings_cache = _facade_callable(
    '_invalidate_site_settings_cache', _invalidate_site_settings_cache_impl
)


def _get_authenticated_admin_impl(request, allowed_roles=None):
    """
    Xác thực JWT Admin fail-closed qua core.permissions (CookieJWTAuthentication + Session Revocation + RBAC).
    """
    try:
        user, _ = _facade_attr('authenticate_request_user', authenticate_request_user)(request)
        if not user:
            return None
        user_role = _facade_attr('resolve_user_role', resolve_user_role)(user)
        if user_role not in ALL_ADMIN_ROLES:
            return None
        if allowed_roles and user_role not in allowed_roles:
            return None
        return user
    except Exception:
        return None


_get_authenticated_admin = _facade_callable('_get_authenticated_admin', _get_authenticated_admin_impl)


def _get_superadmin_or_admin_user_impl(request):
    """Chỉ cho phép superadmin (is_superuser) hoặc role in ('superadmin', 'admin')."""
    return _get_authenticated_admin(request, allowed_roles=ADMIN_AND_ABOVE_ROLES)


_get_superadmin_or_admin_user = _facade_callable(
    '_get_superadmin_or_admin_user', _get_superadmin_or_admin_user_impl
)


def _get_user_role_impl(user):
    return _facade_attr('resolve_user_role', resolve_user_role)(user)


_get_user_role = _facade_callable('_get_user_role', _get_user_role_impl)
