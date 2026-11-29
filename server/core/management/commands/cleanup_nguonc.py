from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from core.models import CrawlLog, Episode, EpisodeServer, Movie, SystemSetting


class Command(BaseCommand):
    help = 'Dọn dẹp triệt để dữ liệu nguồn NguonC (Episode, EpisodeServer, Movie mồ côi, SystemSetting, CrawlLog) và chuẩn hóa về KKPhim.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Kiểm kê số lượng bản ghi nguonc sẽ bị xóa mà không ghi xuống database',
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get('dry_run', False))

        nguonc_ep_q = (
            Q(server__source_provider__iexact='nguonc')
            | Q(server__server_name__icontains='nguonc')
            | Q(server__server_name__icontains='nguồn c')
            | Q(server_kind__iexact='nguonc')
            | Q(server_name__icontains='nguonc')
            | Q(server_name__icontains='nguồn c')
            | Q(raw_m3u8_url__icontains='nguonc')
            | Q(raw_m3u8_url__icontains='streamc.xyz')
            | Q(hls_url__icontains='nguonc')
            | Q(hls_url__icontains='streamc.xyz')
            | Q(embed_url__icontains='nguonc')
            | Q(embed_url__icontains='streamc.xyz')
            | Q(url__icontains='nguonc')
            | Q(url__icontains='streamc.xyz')
        )

        nguonc_srv_q = (
            Q(source_provider__iexact='nguonc')
            | Q(server_name__icontains='nguonc')
            | Q(server_name__icontains='nguồn c')
        )

        ep_qs = Episode.objects.filter(nguonc_ep_q)
        srv_qs = EpisodeServer.objects.filter(nguonc_srv_q)
        movie_provider_qs = Movie.objects.filter(source_provider__iexact='nguonc')

        ep_count = ep_qs.count()
        srv_count = srv_qs.count()
        movie_provider_count = movie_provider_qs.count()

        ep_movie_ids = set(
            ep_qs.exclude(movie_id__isnull=True).values_list('movie_id', flat=True).distinct()
        )
        srv_movie_ids = set(
            srv_qs.exclude(movie_id__isnull=True).values_list('movie_id', flat=True).distinct()
        )
        prov_movie_ids = set(movie_provider_qs.values_list('_id', flat=True).distinct())

        affected_movie_ids = ep_movie_ids | srv_movie_ids | prov_movie_ids

        valid_ep_movie_ids = set()
        if affected_movie_ids:
            valid_ep_movie_ids = set(
                Episode.objects.filter(movie_id__in=affected_movie_ids)
                .exclude(nguonc_ep_q)
                .values_list('movie_id', flat=True)
                .distinct()
            )

        retained_movie_ids = affected_movie_ids & valid_ep_movie_ids
        orphan_movie_ids = affected_movie_ids - valid_ep_movie_ids

        setting_qs = SystemSetting.objects.filter(value__icontains='nguonc')
        crawl_log_qs = CrawlLog.objects.filter(sources__icontains='nguonc')
        setting_count = setting_qs.count()
        crawl_log_count = crawl_log_qs.count()

        total_kkphim_movies = Movie.objects.exclude(_id__in=orphan_movie_ids).count()
        total_kkphim_episodes = Episode.objects.exclude(nguonc_ep_q).count()

        mode_label = 'DRY-RUN (CHỈ KIỂM KÊ - KHÔNG GHI DB)' if dry_run else 'THỰC THI XÓA DỮ LIỆU (ATOMIC TRANSACTION)'
        self.stdout.write(self.style.WARNING('=' * 72))
        self.stdout.write(self.style.WARNING(f'  BÁO CÁO KIỂM KÊ DỌN DẸP NGUONC - CHẾ ĐỘ: {mode_label}'))
        self.stdout.write(self.style.WARNING('=' * 72))
        self.stdout.write(f'  1. Tập phim (Episode) thuộc nguonc/streamc.xyz cần xóa      : {ep_count}')
        self.stdout.write(f'  2. Máy chủ tập (EpisodeServer) thuộc nguonc cần xóa         : {srv_count}')
        self.stdout.write(f'  3. Phim có source_provider="nguonc"                         : {movie_provider_count}')
        self.stdout.write(f'  4. Tổng số phim bị ảnh hưởng (có tập/server/provider nguonc): {len(affected_movie_ids)}')
        self.stdout.write(f'     - Phim GIỮ LẠI (còn tập KKPhim/Manual hợp lệ)            : {len(retained_movie_ids)}')
        self.stdout.write(f'     - Phim MỒ CÔI cần xóa (chỉ có nguonc, 0 tập hợp lệ)      : {len(orphan_movie_ids)}')
        self.stdout.write(f'  5. Cấu hình SystemSetting chứa "nguonc"                     : {setting_count}')
        self.stdout.write(f'  6. Nhật ký CrawlLog chứa "nguonc"                           : {crawl_log_count}')
        self.stdout.write('-' * 72)
        self.stdout.write(self.style.SUCCESS(f'  * Kho phim KKPhim/Manual được bảo toàn 100%                 : {total_kkphim_movies} phim / {total_kkphim_episodes} tập'))
        self.stdout.write(self.style.WARNING('=' * 72))

        if dry_run:
            self.stdout.write(
                self.style.NOTICE(
                    'Hoàn tất kiểm kê (--dry-run). Không có bất kỳ thay đổi nào được ghi xuống cơ sở dữ liệu.'
                )
            )
            return

        with transaction.atomic():
            deleted_eps, _ = Episode.objects.filter(nguonc_ep_q).delete()
            deleted_srvs, _ = EpisodeServer.objects.filter(nguonc_srv_q).delete()

            updated_movies = 0
            if retained_movie_ids:
                updated_movies = Movie.objects.filter(
                    _id__in=retained_movie_ids,
                    source_provider__iexact='nguonc',
                ).update(source_provider='kkphim')

            deleted_orphan_movies = 0
            if orphan_movie_ids:
                still_has_ep_ids = set(
                    Episode.objects.filter(movie_id__in=orphan_movie_ids)
                    .values_list('movie_id', flat=True)
                    .distinct()
                )
                truly_orphan_ids = orphan_movie_ids - still_has_ep_ids
                if truly_orphan_ids:
                    _, deleted_dict = Movie.objects.filter(_id__in=truly_orphan_ids).delete()
                    deleted_orphan_movies = deleted_dict.get('core.Movie', 0)

            for s_obj in SystemSetting.objects.filter(value__icontains='nguonc'):
                if s_obj.key == 'crawler_sources':
                    s_obj.value = 'kkphim'
                else:
                    parts = [
                        p.strip()
                        for p in (s_obj.value or '').split(',')
                        if p.strip() and 'nguonc' not in p.strip().lower()
                    ]
                    s_obj.value = ','.join(parts) if parts else 'kkphim'
                s_obj.save(update_fields=['value', 'updatedAt'])

            if SystemSetting.objects.filter(key='crawler_sources').exists():
                cs = SystemSetting.objects.get(key='crawler_sources')
                cleaned_parts = [
                    p.strip()
                    for p in (cs.value or '').split(',')
                    if p.strip() and 'nguonc' not in p.strip().lower()
                ]
                new_val = ','.join(cleaned_parts) if cleaned_parts else 'kkphim'
                if cs.value != new_val:
                    cs.value = new_val
                    cs.save(update_fields=['value', 'updatedAt'])

            deleted_logs, _ = CrawlLog.objects.filter(sources__icontains='nguonc').delete()

        try:
            from core.views.admin_suite_views import _invalidate_movie_cache, _invalidate_taxonomy_cache
            _invalidate_movie_cache()
            _invalidate_taxonomy_cache()
        except Exception as e:
            self.stdout.write(self.style.WARNING(f'Cảnh báo khi xóa cache: {e}'))

        self.stdout.write(
            self.style.SUCCESS(
                f'Đã dọn dẹp hoàn tất!\n'
                f'- Đã xóa Episode nguonc       : {deleted_eps}\n'
                f'- Đã xóa EpisodeServer nguonc : {deleted_srvs}\n'
                f'- Đã chuyển Movie sang kkphim : {updated_movies}\n'
                f'- Đã xóa Movie mồ côi nguonc  : {deleted_orphan_movies}\n'
                f'- Đã xóa CrawlLog nguonc      : {deleted_logs}'
            )
        )
