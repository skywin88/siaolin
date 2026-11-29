import ipaddress
from datetime import timedelta, timezone as dt_tz

from django.core.cache import cache
from django.db.models import Avg, Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core.cache_keys import invalidate_movie_caches, set_user_revocation_keys
from core.middleware import get_client_ip
from core.models import AdminAuditLog, Movie, Review, SystemSetting, UserProfile
from core.permissions import (
    ALL_ADMIN_ROLES,
    SUPERADMIN_ONLY_ROLES,
    IsAdminOrSuperAdmin,
    IsModeratorOrAbove,
    IsSuperAdmin,
    resolve_user_role,
)

from ._shared import (
    _facade_attr,
    _get_authenticated_admin,
    _get_superadmin_or_admin_user,
    _invalidate_movie_cache,
    _log_admin_action,
    _parse_uuid_list_safe,
    _parse_uuid_safe,
)


# ==============================================================================
# COMMUNITY MODERATION, IP BLACKLIST & AUDIT LOGS
# ==============================================================================

DEFAULT_BAD_KEYWORDS = [
    'cược', 'casino', 'thabet', 'kubet', 'nhà cái', 'lô đề', 'kèo nhà cái',
    'đụ', 'lồn', 'buồi', 'fuck', 'sex', 'phim sex', 'gái gọi'
]


def _recalculate_movie_rating(movie: Movie, *, full_invalidate: bool = False) -> None:
    """Recalculate aggregate rating and review count for a movie and invalidate its cache."""
    agg = movie.review_set.filter(is_hidden=False).aggregate(
        avg_rating=Avg('rating'),
        count_reviews=Count('_id'),
    )
    movie.numReviews = agg['count_reviews'] or 0
    movie.rating = round(agg['avg_rating'] or 0.0, 1)
    movie.save(update_fields=['numReviews', 'rating'])
    if full_invalidate:
        _invalidate_movie_cache(str(movie._id), movie.slug)
    else:
        _facade_attr('invalidate_movie_caches', invalidate_movie_caches)(
            movie_id=str(movie._id), slug=movie.slug, bump_catalog=False
        )


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getCommentsModeration(request):
    """Kiểm duyệt bình luận và đánh giá có bộ lọc từ khóa nhạy cảm."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    kw_obj = SystemSetting.objects.filter(key='comment_bad_keywords').first()
    keywords = [k.strip().lower() for k in kw_obj.value.split(',') if k.strip()] if kw_obj and kw_obj.value else DEFAULT_BAD_KEYWORDS

    qs = Review.objects.select_related('movie', 'user')

    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(comment__icontains=q) | Q(name__icontains=q))

    if request.GET.get('flagged') == '1':
        qs = qs.filter(is_flagged=True)
    if request.GET.get('hidden') == '1':
        qs = qs.filter(is_hidden=True)

    try:
        page = max(1, int(request.GET.get('page', 1)))
        page_size = min(100, max(1, int(request.GET.get('page_size', 25))))
    except ValueError:
        page, page_size = 1, 25

    total = qs.count()
    start = (page - 1) * page_size
    reviews_slice = qs.order_by('-createdAt')[start:start + page_size]

    data = []
    for r in reviews_slice:
        content = (r.comment or '').lower()
        matched = [kw for kw in keywords if kw in content]
        is_flagged = r.is_flagged or len(matched) > 0

        data.append({
            '_id': str(r._id),
            'movie_id': str(r.movie._id) if r.movie else None,
            'movie_name': r.movie.name if r.movie else 'Phim',
            'episode_number': r.episode_number,
            'user_id': r.user.id if r.user else None,
            'user_name': r.name or (r.user.username if r.user else 'Ẩn danh'),
            'rating': r.rating,
            'comment': r.comment,
            'is_flagged': is_flagged,
            'matched_flags': matched,
            'is_hidden': r.is_hidden,
            'createdAt': r.createdAt.isoformat(),
        })

    pages = (total + page_size - 1) // page_size if total > 0 else 1
    return Response({'results': data, 'page': page, 'pages': pages, 'total': total})


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def toggleCommentHide(request, pk):
    """Ẩn hoặc hiện bình luận."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã bình luận không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        r = Review.objects.get(_id=uid)
        r.is_hidden = bool(request.data.get('hidden', not r.is_hidden))
        r.save()
        if r.movie:
            _recalculate_movie_rating(r.movie)
        _log_admin_action(request, user, 'toggle_comment_hide', 'Review', str(pk), f'Ẩn/hiện bình luận: hidden={r.is_hidden}')
        return Response({'detail': 'Đã cập nhật trạng thái hiển thị bình luận!', 'is_hidden': r.is_hidden})
    except Review.DoesNotExist:
        return Response({'detail': 'Bình luận không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['DELETE'])
@permission_classes([IsModeratorOrAbove])
def deleteComment(request, pk):
    """Xóa bình luận vi phạm và cập nhật lại điểm đánh giá phim."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã bình luận không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        r = Review.objects.get(_id=uid)
        m = r.movie
        r.delete()
        if m:
            _recalculate_movie_rating(m)
        _log_admin_action(request, user, 'delete_comment', 'Review', str(pk), 'Xóa bình luận vi phạm')
        return Response({'detail': 'Đã xóa bình luận thành công!'})
    except Review.DoesNotExist:
        return Response({'detail': 'Bình luận không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def bulkDeleteComments(request):
    """Xóa hàng loạt bình luận."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    ids = _parse_uuid_list_safe(request.data.get('ids') or [])
    if not ids:
        return Response({'detail': 'Danh sách ID bình luận không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    movie_ids = list(Review.objects.filter(_id__in=ids).values_list('movie_id', flat=True).distinct())
    deleted, _ = Review.objects.filter(_id__in=ids).delete()
    for mid in movie_ids:
        if mid:
            m = Movie.objects.filter(_id=mid).first()
            if m:
                _recalculate_movie_rating(m)
    _log_admin_action(request, user, 'bulk_delete_comments', 'Review', str([str(i) for i in ids[:10]]), f'Xóa hàng loạt {deleted} bình luận')
    return Response({'detail': f"Đã xóa thành công {deleted} bình luận!", 'deleted': deleted})


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def banCommentAuthor(request, pk):
    """Cấm tác giả bình luận và tùy chọn dọn dẹp sạch mọi bình luận của người đó."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    uid = _parse_uuid_safe(pk)
    if uid is None:
        return Response({'detail': 'Mã bình luận không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        r = Review.objects.get(_id=uid)
    except Review.DoesNotExist:
        return Response({'detail': 'Bình luận không tồn tại.'}, status=status.HTTP_404_NOT_FOUND)

    author = r.user
    if not author:
        return Response({'detail': 'Bình luận của khách vãng lai, không có tài khoản liên kết để cấm.'}, status=status.HTTP_400_BAD_REQUEST)

    actor_role = resolve_user_role(user)
    author_role = resolve_user_role(author)
    if author.is_superuser or (actor_role != 'superadmin' and (author.is_staff or author_role in ALL_ADMIN_ROLES)):
        return Response({'detail': 'Không thể cấm tài khoản Quản trị viên hoặc Nhân sự.'}, status=status.HTTP_403_FORBIDDEN)

    reason = str(request.data.get('reason', 'Spam / Bình luận phản cảm') or '')[:255]
    purge = bool(request.data.get('purge', True))

    prof, _ = UserProfile.objects.get_or_create(user=author)
    prof.is_banned = True
    prof.ban_reason = reason
    prof.session_revoked_at = timezone.now()
    prof.save()

    author.is_active = False
    author.save()
    _facade_attr('set_user_revocation_keys', set_user_revocation_keys)(author.id)
    try:
        from core.cache_keys import sync_user_sec_cache
        from core.authentication import clear_user_online_status
        sync_user_sec_cache(author, prof)
        clear_user_online_status(author.id)
    except Exception:
        pass
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        ch = get_channel_layer()
        if ch is not None:
            async_to_sync(ch.group_send)(
                f"wt_user_{int(author.id)}",
                {
                    'type': 'wt_direct',
                    'payload': {'type': 'FORCE_DISCONNECT', 'reason': prof.ban_reason},
                },
            )
    except Exception:
        pass

    purged_count = 0
    if purge:
        affected_movie_ids = list(
            Review.objects.filter(user=author).values_list('movie_id', flat=True).distinct()
        )
        purged_count, _ = Review.objects.filter(user=author).delete()
        for mid in affected_movie_ids:
            if mid:
                m = Movie.objects.filter(_id=mid).first()
                if m:
                    _recalculate_movie_rating(m, full_invalidate=True)
    elif r.movie:
        _invalidate_movie_cache(str(r.movie._id), r.movie.slug)

    _log_admin_action(request, user, 'ban_comment_author', 'User', str(author.id), f"Cấm '{author.username}' ({reason})")
    return Response({'detail': f"Đã cấm tài khoản '{author.username}' và dọn dẹp {purged_count} bình luận vi phạm!"})


@api_view(['GET'])
@permission_classes([IsModeratorOrAbove])
def getKeywordsFilter(request):
    """Lấy danh sách từ khóa nhạy cảm và chế độ tự động ẩn bình luận."""
    user = _get_authenticated_admin(request)
    if not user:
        return Response({'detail': 'Không có quyền truy cập.'}, status=status.HTTP_401_UNAUTHORIZED)

    kw_obj = SystemSetting.objects.filter(key='comment_bad_keywords').first()
    keywords = [k.strip() for k in kw_obj.value.split(',') if k.strip()] if kw_obj and kw_obj.value else DEFAULT_BAD_KEYWORDS
    auto_hide_obj = SystemSetting.objects.filter(key='comment_auto_hide').first()
    auto_hide = auto_hide_obj.value.lower() == 'true' if auto_hide_obj and auto_hide_obj.value else True

    return Response({'keywords': keywords, 'auto_hide': auto_hide})


@api_view(['POST'])
@permission_classes([IsModeratorOrAbove])
def saveKeywordsFilter(request):
    """Cập nhật từ khóa lọc và chế độ auto-hide."""
    user = _get_authenticated_admin(request, allowed_roles=ALL_ADMIN_ROLES)
    if not user:
        return Response({'detail': 'Không có quyền.'}, status=status.HTTP_403_FORBIDDEN)

    raw_keywords = request.data.get('keywords')
    if raw_keywords is None:
        raw_keywords = []
    if isinstance(raw_keywords, list):
        kw_list = [str(k).strip()[:100] for k in raw_keywords if k is not None and str(k).strip()]
    elif isinstance(raw_keywords, str):
        kw_list = [k.strip()[:100] for k in raw_keywords.replace('\n', ',').split(',') if k.strip()]
    else:
        return Response({'detail': 'Danh sách từ khóa không hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if len(kw_list) > 500:
        return Response({'detail': 'Số lượng từ khóa vượt quá giới hạn tối đa (500 từ khóa).'}, status=status.HTTP_400_BAD_REQUEST)

    kw_str = ','.join(kw_list)
    if len(kw_str) > 10000:
        return Response({'detail': 'Tổng độ dài danh sách từ khóa vượt quá giới hạn 10,000 ký tự.'}, status=status.HTTP_400_BAD_REQUEST)

    raw_auto_hide = request.data.get('auto_hide', True)
    auto_hide_bool = raw_auto_hide if isinstance(raw_auto_hide, bool) else str(raw_auto_hide).strip().lower() not in ('false', '0', 'no', 'off', '')
    auto_hide = 'true' if auto_hide_bool else 'false'

    SystemSetting.objects.update_or_create(key='comment_bad_keywords', defaults={'value': kw_str})
    SystemSetting.objects.update_or_create(key='comment_auto_hide', defaults={'value': auto_hide})

    _log_admin_action(
        request, user, 'save_keywords_filter', 'SystemSetting', 'comment_bad_keywords',
        f'Cập nhật {len(kw_list)} từ khóa kiểm duyệt (auto_hide={auto_hide})',
    )
    return Response({
        'detail': 'Đã cập nhật danh sách từ khóa kiểm duyệt thành công!',
        'keywords': kw_list,
        'auto_hide': auto_hide_bool,
    })


# --- Nhật ký kiểm toán (Audit Logs) ---

@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getAdminAuditLogs(request):
    """Truy xuất nhật ký kiểm toán hành vi của ban quản trị (Audit Trail)."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    logs = AdminAuditLog.objects.order_by('-created_at')[:50]
    data = []
    for l in logs:
        if l.created_at:
            dt_utc = (
                l.created_at.astimezone(dt_tz.utc)
                if timezone.is_aware(l.created_at)
                else l.created_at.replace(tzinfo=dt_tz.utc)
            )
            iso_ts = dt_utc.isoformat()
        else:
            iso_ts = timezone.now().astimezone(dt_tz.utc).isoformat()
        data.append({
            'id': str(l.id),
            'username': l.username,
            'action': l.action,
            'target_model': l.target_model,
            'target_id': l.target_id,
            'ip_address': l.ip_address,
            'details': l.details,
            'created_at': iso_ts,
            'timestamp': iso_ts,
        })
    return Response(data)


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def purgeAdminAuditLogs(request):
    """Super Admin dọn dẹp các bản ghi kiểm toán cũ."""
    admin = _get_authenticated_admin(request, allowed_roles=SUPERADMIN_ONLY_ROLES)
    if not admin:
        return Response({'detail': 'Yêu cầu quyền Super Admin.'}, status=status.HTTP_403_FORBIDDEN)

    raw_days = request.data.get('days', 30) if isinstance(request.data, dict) else 30
    if raw_days is None or str(raw_days).strip() == '':
        days = 30
    else:
        try:
            if isinstance(raw_days, bool):
                raise ValueError('bool is not valid days')
            days = int(raw_days)
        except (TypeError, ValueError):
            return Response({'detail': 'Tham số days phải là số nguyên hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)
    if days < 1:
        return Response({'detail': 'Tham số days phải >= 1 ngày.'}, status=status.HTTP_400_BAD_REQUEST)
    cutoff = timezone.now() - timedelta(days=days)

    count = AdminAuditLog.objects.filter(created_at__lt=cutoff).count()
    AdminAuditLog.objects.filter(created_at__lt=cutoff).delete()

    _log_admin_action(
        request, admin, 'purge_audit_logs', 'AdminAuditLog', '',
        f'Đã dọn dẹp {count} bản ghi kiểm toán cũ hơn {days} ngày'
    )
    return Response({
        'detail': f'Đã dọn dẹp thành công {count} bản ghi kiểm toán cũ hơn {days} ngày!',
        'purged_count': count
    })


# --- Danh sách đen IP (IP Blacklist) ---

@api_view(['GET'])
@permission_classes([IsAdminOrSuperAdmin])
def getBlacklistedIPs(request):
    """Lấy danh sách các địa chỉ IP bị chặn truy cập hệ thống."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    row = SystemSetting.objects.filter(key='security_ip_blacklist').first()
    ips = []
    if row and row.value:
        for item in row.value.replace('\n', ',').split(','):
            clean = item.strip()
            if clean and clean not in ips:
                ips.append(clean)

    return Response({
        'ips': ips,
        'blacklisted_ips': ips,
        'count': len(ips),
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def addBlacklistedIP(request):
    """Thêm một địa chỉ IP vào danh sách đen chặn truy cập."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    raw_ip = str(request.data.get('ip', '')).strip()
    if not raw_ip:
        return Response({'detail': 'Vui lòng cung cấp địa chỉ IP cần chặn.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        ip_obj = ipaddress.ip_address(raw_ip)
        clean_ip = str(ip_obj)
    except ValueError:
        return Response({'detail': 'Địa chỉ IP không đúng định dạng IPv4 hoặc IPv6 hợp lệ.'}, status=status.HTTP_400_BAD_REQUEST)

    if clean_ip in ('127.0.0.1', '::1', '0.0.0.0') or clean_ip.startswith('127.'):
        return Response({'detail': 'Không thể đưa địa chỉ IP localhost/nội bộ vào danh sách đen.'}, status=status.HTTP_400_BAD_REQUEST)

    requesting_ip = _facade_attr('get_client_ip', get_client_ip)(request)
    if clean_ip == requesting_ip:
        return Response(
            {'detail': f'Không thể tự chặn địa chỉ IP hiện tại của bạn ({requesting_ip}) để tránh bị khóa khỏi trang Quản Trị.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    row, _ = SystemSetting.objects.get_or_create(
        key='security_ip_blacklist',
        defaults={'value': '', 'description': 'Danh sách IP bị cấm truy cập hệ thống'}
    )

    current_ips = []
    if row.value:
        current_ips = [i.strip() for i in row.value.replace('\n', ',').split(',') if i.strip()]

    if clean_ip not in current_ips:
        current_ips.append(clean_ip)
        row.value = '\n'.join(current_ips)
        row.save()

    cache.delete('security_ip_blacklist_set_v1')
    _log_admin_action(request, user, 'ADD_IP_BLACKLIST', 'SystemSetting', clean_ip, f'Chặn địa chỉ IP {clean_ip}')

    return Response({
        'detail': f'Đã thêm địa chỉ IP {clean_ip} vào danh sách đen thành công!',
        'ips': current_ips,
        'blacklisted_ips': current_ips,
        'count': len(current_ips),
    })


@api_view(['POST'])
@permission_classes([IsAdminOrSuperAdmin])
def removeBlacklistedIP(request):
    """Gỡ bỏ một địa chỉ IP khỏi danh sách đen."""
    user = _get_superadmin_or_admin_user(request)
    if not user:
        return Response({'detail': 'Yêu cầu quyền Quản Trị Viên.'}, status=status.HTTP_403_FORBIDDEN)

    clean_ip = str(request.data.get('ip', '')).strip()
    if not clean_ip:
        return Response({'detail': 'Vui lòng cung cấp địa chỉ IP cần gỡ chặn.'}, status=status.HTTP_400_BAD_REQUEST)

    row = SystemSetting.objects.filter(key='security_ip_blacklist').first()
    current_ips = []
    if row and row.value:
        current_ips = [i.strip() for i in row.value.replace('\n', ',').split(',') if i.strip()]
        current_ips = [i for i in current_ips if i != clean_ip]
        row.value = '\n'.join(current_ips)
        row.save()

    cache.delete('security_ip_blacklist_set_v1')
    _log_admin_action(request, user, 'REMOVE_IP_BLACKLIST', 'SystemSetting', clean_ip, f'Gỡ chặn địa chỉ IP {clean_ip}')

    return Response({
        'detail': f'Đã gỡ chặn địa chỉ IP {clean_ip} thành công!',
        'ips': current_ips,
        'blacklisted_ips': current_ips,
        'count': len(current_ips),
    })
