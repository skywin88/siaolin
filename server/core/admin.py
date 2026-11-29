import secrets
from django.contrib import admin
from django.utils.text import slugify
from django.contrib import messages
from .models import (
    Movie, Category, Actor, Review, Episode, EpisodeServer,
    WatchHistory, TranscodeJob, Advertisement,
    SlugRedirect, BrokenReport, UserProfile,
    SiteAppearanceConfig, HeroBannerItem, SpotlightConfig, CommunitySectionConfig,
    PromoBanner
)


@admin.action(description="Đổi Slug chống DMCA (Tự tạo 301 Redirect)")
def rotate_slug_anti_dmca(modeladmin, request, queryset):
    count = 0
    for movie in queryset:
        old_slug = movie.slug
        rand_suffix = secrets.token_hex(2)
        new_slug = f"{old_slug}-{rand_suffix}"
        SlugRedirect.objects.update_or_create(
            old_slug=old_slug,
            defaults={'new_slug': new_slug}
        )
        movie.slug = new_slug
        movie.save()
        count += 1
    messages.success(request, f"Đã xoay {count} slug và tạo 301 Redirect an toàn.")


@admin.action(description="Cào lại ngay bộ phim này từ nguồn KKPhim")
def resync_movies_action(modeladmin, request, queryset):
    from core.services.crawler_service import ZeroCostMovieCrawler
    crawler = ZeroCostMovieCrawler()
    count = 0
    for movie in queryset:
        crawler.resync_single_movie(movie._id)
        count += 1
    messages.success(request, f"Đã gửi yêu cầu cào lại {count} bộ phim.")


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'origin_name', 'slug', 'release_year', 'episode_current',
        'type', 'quality', 'lang', 'view_total', 'view_day',
        'is_published', 'is_featured', 'createdAt'
    )
    search_fields = ('name', 'origin_name', 'slug', 'genres', 'director')
    list_filter = ('type', 'is_published', 'is_featured', 'status', 'quality', 'lang', 'country')
    actions = [rotate_slug_anti_dmca, resync_movies_action]


@admin.register(EpisodeServer)
class EpisodeServerAdmin(admin.ModelAdmin):
    list_display = ('server_name', 'source_provider', 'movie', 'priority', 'is_active', 'createdAt')
    list_filter = ('source_provider', 'is_active')
    search_fields = ('server_name', 'movie__name')


@admin.action(description="Đánh dấu Link Hỏng (is_broken=True)")
def mark_episode_broken(modeladmin, request, queryset):
    updated = queryset.update(is_broken=True)
    messages.warning(request, f"Đã đánh dấu {updated} tập phim bị hỏng link.")


@admin.action(description="Đánh dấu Link Bình Thường (is_broken=False)")
def mark_episode_working(modeladmin, request, queryset):
    updated = queryset.update(is_broken=False)
    messages.success(request, f"Đã phục hồi trạng thái {updated} tập phim.")


@admin.register(Episode)
class EpisodeAdmin(admin.ModelAdmin):
    list_display = ('movie', 'number', 'name', 'slug', 'server', 'server_name', 'is_broken', 'updated_at')
    search_fields = ('name', 'server_name', 'movie__name', 'slug')
    list_filter = ('is_broken', 'server_name', 'stream_type', 'is_active')
    actions = [mark_episode_broken, mark_episode_working]


@admin.register(SlugRedirect)
class SlugRedirectAdmin(admin.ModelAdmin):
    list_display = ('old_slug', 'new_slug', 'created_at')
    search_fields = ('old_slug', 'new_slug')


@admin.register(BrokenReport)
class BrokenReportAdmin(admin.ModelAdmin):
    list_display = ('movie', 'episode', 'issue_type', 'status', 'reported_server', 'createdAt')
    list_filter = ('issue_type', 'status')
    search_fields = ('movie__name', 'description')


@admin.action(description="Khóa tài khoản và thu hồi JWT lập tức (Ban User)")
def ban_user_action(modeladmin, request, queryset):
    from django.utils import timezone
    from core.cache_keys import set_user_revocation_keys
    count = 0
    now = timezone.now()
    for profile in queryset.select_related('user'):
        profile.is_banned = True
        profile.session_revoked_at = now
        profile.save(update_fields=['is_banned', 'session_revoked_at'])
        if profile.user_id:
            profile.user.is_active = False
            profile.user.save(update_fields=['is_active'])
            set_user_revocation_keys(profile.user_id, timeout=86400 * 30)
        count += 1
    messages.error(request, f"Đã khóa {count} tài khoản và bắn tín hiệu thu hồi JWT.")


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'tier', 'tokens', 'is_banned', 'vip_expires_at')
    list_filter = ('role', 'tier', 'is_banned')
    search_fields = ('user__username', 'user__email', 'account_code')
    actions = [ban_user_action]


@admin.register(Actor)
class ActorAdmin(admin.ModelAdmin):
    list_display = ('name', 'birth', 'sex', 'createdAt')
    search_fields = ('name',)


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('movie', 'name', 'rating', 'createdAt')
    search_fields = ('name', 'comment', 'movie__name')


@admin.register(WatchHistory)
class WatchHistoryAdmin(admin.ModelAdmin):
    list_display = ('user', 'movie', 'episode_number', 'current_time', 'duration', 'updatedAt')
    search_fields = ('user__username', 'movie__name')


@admin.register(TranscodeJob)
class TranscodeJobAdmin(admin.ModelAdmin):
    list_display = ('movie', 'episode_number', 'status', 'progress', 'createdAt')
    list_filter = ('status', 'enable_aes128')


@admin.register(Advertisement)
class AdvertisementAdmin(admin.ModelAdmin):
    list_display = ('title', 'position', 'media_type', 'is_active', 'impressions', 'clicks', 'createdAt')
    list_filter = ('position', 'media_type', 'is_active')
    search_fields = ('title', 'target_url', 'media_url')


@admin.register(SiteAppearanceConfig)
class SiteAppearanceConfigAdmin(admin.ModelAdmin):
    list_display = ('theme_preset', 'login_mode', 'bg_base', 'accent', 'is_active', 'updated_at')
    list_filter = ('theme_preset', 'login_mode', 'is_active')


@admin.register(HeroBannerItem)
class HeroBannerItemAdmin(admin.ModelAdmin):
    list_display = ('title', 'movie', 'order', 'preview_video_url', 'is_active', 'created_at', 'updated_at')
    list_filter = ('is_active',)
    search_fields = ('title', 'movie__name', 'preview_file_name')
    ordering = ('order', '-created_at')


@admin.register(SpotlightConfig)
class SpotlightConfigAdmin(admin.ModelAdmin):
    list_display = ('section_title', 'mode', 'selected_genre', 'position_order', 'is_active')
    list_filter = ('mode', 'is_active')


@admin.register(CommunitySectionConfig)
class CommunitySectionConfigAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'is_enabled', 'time_range')
    list_filter = ('is_enabled', 'time_range')


@admin.register(PromoBanner)
class PromoBannerAdmin(admin.ModelAdmin):
    list_display = ('placement_key', 'title', 'is_active', 'starts_at', 'ends_at', 'updated_at')
    list_filter = ('is_active', 'starts_at', 'ends_at')
    search_fields = ('placement_key', 'title', 'description')
    ordering = ('-created_at',)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('slug', 'name', 'kind', 'order', 'is_active', 'show_on_home', 'createdAt')
    list_display_links = ('slug',)
    list_editable = ('name', 'order', 'is_active', 'show_on_home')
    list_filter = ('kind', 'is_active', 'show_on_home')
    search_fields = ('name', 'slug')
    ordering = ('order', 'name')

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from core.cache_keys import invalidate_taxonomy_caches
        invalidate_taxonomy_caches()

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        from core.cache_keys import invalidate_taxonomy_caches
        invalidate_taxonomy_caches()



