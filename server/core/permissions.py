"""
Zero-Trust Fail-Closed RBAC Permissions for MeoPhim Backend.

Role hierarchy:
- superadmin (is_superuser or profile.role == 'superadmin')
- admin      (profile.role == 'admin')
- editor     (profile.role == 'editor' or legacy is_staff without explicit role)
- moderator  (profile.role == 'moderator')
- user       (regular viewer; never allowed on admin endpoints)
"""

from rest_framework.permissions import BasePermission
from core.authentication import CookieJWTAuthentication, is_user_session_revoked
from core.models import UserProfile


ROLE_SUPERADMIN = 'superadmin'
ROLE_ADMIN = 'admin'
ROLE_EDITOR = 'editor'
ROLE_MODERATOR = 'moderator'
ROLE_USER = 'user'

ALL_ADMIN_ROLES = frozenset({ROLE_SUPERADMIN, ROLE_ADMIN, ROLE_EDITOR, ROLE_MODERATOR})
EDITOR_AND_ABOVE_ROLES = frozenset({ROLE_SUPERADMIN, ROLE_ADMIN, ROLE_EDITOR})
ADMIN_AND_ABOVE_ROLES = frozenset({ROLE_SUPERADMIN, ROLE_ADMIN})
SUPERADMIN_ONLY_ROLES = frozenset({ROLE_SUPERADMIN})


def resolve_user_role(user) -> str:
    """Resolve effective RBAC role fail-closed (returns 'user' on any ambiguity or ban)."""
    if not user or not getattr(user, 'is_authenticated', False) or not getattr(user, 'is_active', False):
        return ROLE_USER

    profile = getattr(user, 'profile', None)
    if profile is None:
        try:
            profile, _ = UserProfile.objects.get_or_create(user=user)
        except Exception:
            profile = None

    if profile is not None and getattr(profile, 'is_banned', False):
        return ROLE_USER

    if getattr(user, 'is_superuser', False):
        return ROLE_SUPERADMIN

    raw_role = str(getattr(profile, 'role', '') or '').strip().lower()
    if raw_role in ALL_ADMIN_ROLES:
        return raw_role

    if getattr(user, 'is_staff', False):
        return ROLE_EDITOR

    return ROLE_USER


def authenticate_request_user(request):
    """Ensure CookieJWTAuthentication has resolved (user, token) fail-closed."""
    user = getattr(request, 'user', None)
    token = getattr(request, 'auth', None)
    if not (user and getattr(user, 'is_authenticated', False)):
        try:
            res = CookieJWTAuthentication().authenticate(request)
            if res is not None:
                user, token = res
                request.user = user
                request.auth = token
        except Exception:
            return None, None
    if not user or not getattr(user, 'is_authenticated', False):
        return None, None
    if is_user_session_revoked(user, token):
        return None, None
    return user, token


class RoleRequiredPermission(BasePermission):
    """Base fail-closed DRF permission verifying active non-revoked session and explicit role set."""

    allowed_roles = frozenset()
    message = 'Bạn không có quyền thực hiện thao tác này.'

    def has_permission(self, request, view):
        user, _ = authenticate_request_user(request)
        if not user:
            return False
        role = resolve_user_role(user)
        return role in self.allowed_roles


class IsSuperAdmin(RoleRequiredPermission):
    allowed_roles = SUPERADMIN_ONLY_ROLES
    message = 'Yêu cầu quyền Super Admin.'


class IsAdminOrSuperAdmin(RoleRequiredPermission):
    allowed_roles = ADMIN_AND_ABOVE_ROLES
    message = 'Yêu cầu quyền Quản trị viên (Admin / Super Admin).'


class IsEditorOrAbove(RoleRequiredPermission):
    allowed_roles = EDITOR_AND_ABOVE_ROLES
    message = 'Yêu cầu quyền Biên tập viên (Editor) trở lên.'


class IsModeratorOrAbove(RoleRequiredPermission):
    allowed_roles = ALL_ADMIN_ROLES
    message = 'Yêu cầu quyền Quản trị CMS.'


class IsAuthenticatedStaffRole(IsModeratorOrAbove):
    """Alias for read-only CMS access (Moderator / Editor / Admin / Super Admin)."""
    pass


class IsActiveNonBannedUser(BasePermission):
    """Authenticated viewer whose session is not revoked and account is not banned."""

    message = 'Phiên đăng nhập không hợp lệ hoặc tài khoản đã bị khóa.'

    def has_permission(self, request, view):
        user, _ = authenticate_request_user(request)
        if not user:
            return False
        profile = getattr(user, 'profile', None)
        if profile is not None and getattr(profile, 'is_banned', False):
            return False
        return True
