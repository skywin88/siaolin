import logging
from datetime import timedelta
from typing import Dict, List

from django.core.management.base import BaseCommand
from django.db.models import Count, F, Q
from django.utils import timezone

from core.management.commands._kkphim_cmd_utils import (
    interpret_sync_result,
    invalidate_caches_safely,
    run_with_sqlite_retry,
)
from core.models import Movie
from core.services.kkphim_sync_service import (
    count_valid_kkphim_episodes,
    sync_movie_detail,
    valid_kkphim_episodes_q,
)

logger = logging.getLogger('core.crawler')

SERIES_TYPES = ('series', 'tvshows', 'hoathinh')


class Command(BaseCommand):
    help = 'Robot đối soát & vá đủ 100% tập phim bị thiếu từ KKPhim'

    def add_arguments(self, parser):
        parser.add_argument(
            '--slug',
            type=str,
            default=None,
            help='Kiểm tra và vá nóng 1 phim cụ thể theo slug',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=50,
            help='Số phim tối đa mỗi lượt chạy (mặc định 50, truyền 0 để chạy hết)',
        )
        parser.add_argument(
            '--only-incomplete',
            action='store_true',
            help="Chỉ quét các phim có sync_status == 'INCOMPLETE'",
        )

    def _build_audit_queryset(self, only_incomplete: bool):
        base_qs = Movie.objects.annotate(
            db_ep_count=Count(
                'episode__number',
                filter=valid_kkphim_episodes_q('episode__'),
                distinct=True,
            )
        )

        if only_incomplete:
            return base_qs.filter(sync_status='INCOMPLETE').order_by('last_synced_at', '-updatedAt')

        stale_cutoff = timezone.now() - timedelta(hours=24)

        cond_missing_series_eps = (
            (Q(type__in=SERIES_TYPES) | Q(isMovie=False))
            & Q(episode_total_num__gt=0)
            & Q(db_ep_count__lt=F('episode_total_num'))
        )

        cond_zero_eps = (
            Q(db_ep_count=0)
            & ~Q(status__iexact='upcoming')
            & ~Q(status__iexact='trailer')
        )

        cond_stale_ongoing = (
            Q(status__iexact='ongoing')
            & (Q(last_synced_at__isnull=True) | Q(last_synced_at__lt=stale_cutoff))
        )

        return (
            base_qs
            .filter(cond_missing_series_eps | cond_zero_eps | cond_stale_ongoing)
            .order_by('db_ep_count', 'last_synced_at', '-updatedAt')
        )

    @staticmethod
    def _classify_audit_status(movie: Movie, after_count: int, sync_ok: bool) -> str:
        if not sync_ok or movie is None:
            return 'LỖI'

        sync_status = str(getattr(movie, 'sync_status', '') or '').upper()
        target_total = int(getattr(movie, 'episode_total_num', 0) or 0)
        movie_status = str(getattr(movie, 'status', '') or '').lower()

        if after_count <= 0:
            if movie_status in ('upcoming', 'trailer') or sync_status == 'TRAILER_ONLY':
                return 'PHIM SẮP CHIẾU / TRAILER'
            return 'NGUỒN CHƯA CÓ ĐỦ'

        if target_total > 0 and after_count < target_total:
            return 'NGUỒN CHƯA CÓ ĐỦ'

        if sync_status == 'INCOMPLETE':
            return 'NGUỒN CHƯA CÓ ĐỦ'

        return 'ĐÃ ĐỦ TẬP'

    def _print_report_table(self, rows: List[Dict]) -> None:
        if not rows:
            self.stdout.write(self.style.SUCCESS("Không có phim nào cần đối soát/vá tập."))
            return

        slug_width = max(12, min(48, max(len(r['slug']) for r in rows)))
        header = (
            f"{'Slug':<{slug_width}} | "
            f"{'Số tập trước':>12} | "
            f"{'Số tập sau':>10} | "
            f"{'Trạng thái'}"
        )
        sep = '-' * (len(header) + 12)
        self.stdout.write('\n' + sep)
        self.stdout.write(header)
        self.stdout.write(sep)

        for r in rows:
            slug_disp = r['slug'][:slug_width]
            line = (
                f"{slug_disp:<{slug_width}} | "
                f"{r['before']:>12} | "
                f"{r['after']:>10} | "
                f"{r['status']}"
            )
            if r['status'] == 'ĐÃ ĐỦ TẬP':
                self.stdout.write(self.style.SUCCESS(line))
            elif r['status'] == 'PHIM SẮP CHIẾU / TRAILER':
                self.stdout.write(self.style.NOTICE(line))
            elif r['status'] == 'NGUỒN CHƯA CÓ ĐỦ':
                self.stdout.write(self.style.WARNING(line))
            else:
                self.stdout.write(self.style.ERROR(line))
        self.stdout.write(sep)

    def handle(self, *args, **options):
        slug_opt = options.get('slug')
        limit = int(options.get('limit') if options.get('limit') is not None else 50)
        only_incomplete = bool(options.get('only_incomplete', False))

        target_movies: List[Movie] = []
        hot_patch_missing_slug = None

        if slug_opt:
            clean_slug = slug_opt.strip().rstrip('/').split('/')[-1].split('?')[0].lower()
            m = Movie.objects.filter(slug=clean_slug).first()
            if m:
                target_movies = [m]
            else:
                hot_patch_missing_slug = clean_slug
        else:
            qs = self._build_audit_queryset(only_incomplete=only_incomplete)
            if limit > 0:
                qs = qs[:limit]
            target_movies = list(qs)

        if not target_movies and not hot_patch_missing_slug:
            self.stdout.write(self.style.SUCCESS("Tất cả phim trong DB đều đã đạt chuẩn đối soát tập."))
            return

        self.stdout.write(self.style.NOTICE(
            f"=== ROBOT ĐỐI SOÁT & VÁ TẬP KKPHIM ===\n"
            f"- Chế độ        : {'--slug ' + (hot_patch_missing_slug or target_movies[0].slug) if slug_opt else ('--only-incomplete' if only_incomplete else '3 điều kiện tự động')}\n"
            f"- Số phim xử lý : {1 if hot_patch_missing_slug else len(target_movies)}"
        ))

        report_rows: List[Dict] = []
        synced_slugs: List[str] = []

        if hot_patch_missing_slug:
            slug = hot_patch_missing_slug
            before_count = 0
            try:
                raw_res = run_with_sqlite_retry(sync_movie_detail, slug)
                parsed = interpret_sync_result(raw_res)
                movie_after = Movie.objects.filter(slug=slug).first()
                after_count = count_valid_kkphim_episodes(movie_after)
                status_label = self._classify_audit_status(movie_after, after_count, parsed.get('ok', False))
                if parsed.get('ok'):
                    synced_slugs.append(slug)
            except Exception as exc:
                logger.exception("Audit sync failed for missing slug=%s: %s", slug, exc)
                after_count = 0
                status_label = 'LỖI'
            report_rows.append({
                'slug': slug,
                'before': before_count,
                'after': after_count,
                'status': status_label,
            })
        else:
            for movie in target_movies:
                slug = movie.slug
                before_count = count_valid_kkphim_episodes(movie)
                try:
                    raw_res = run_with_sqlite_retry(sync_movie_detail, slug)
                    parsed = interpret_sync_result(raw_res)
                    movie_after = Movie.objects.filter(pk=movie.pk).first()
                    after_count = count_valid_kkphim_episodes(movie_after)
                    status_label = self._classify_audit_status(movie_after, after_count, parsed.get('ok', False))
                    if parsed.get('ok'):
                        synced_slugs.append(slug)
                except Exception as exc:
                    logger.exception("Audit sync failed for slug=%s: %s", slug, exc)
                    after_count = before_count
                    status_label = 'LỖI'

                report_rows.append({
                    'slug': slug,
                    'before': before_count,
                    'after': after_count,
                    'status': status_label,
                })

        if synced_slugs:
            invalidate_caches_safely(synced_slugs, tag='kkphim_audit')

        self._print_report_table(report_rows)

        ok_full = sum(1 for r in report_rows if r['status'] == 'ĐÃ ĐỦ TẬP')
        upcoming_trailer = sum(1 for r in report_rows if r['status'] == 'PHIM SẮP CHIẾU / TRAILER')
        incomplete_src = sum(1 for r in report_rows if r['status'] == 'NGUỒN CHƯA CÓ ĐỦ')
        errors = sum(1 for r in report_rows if r['status'] == 'LỖI')
        recovered_eps = sum(max(0, r['after'] - r['before']) for r in report_rows)

        self.stdout.write(self.style.SUCCESS(
            f"\nTổng kết đối soát: {len(report_rows)} phim | "
            f"ĐÃ ĐỦ TẬP: {ok_full} | "
            f"SẮP CHIẾU/TRAILER: {upcoming_trailer} | "
            f"NGUỒN CHƯA CÓ ĐỦ: {incomplete_src} | "
            f"LỖI: {errors} | "
            f"Tập vá thêm: +{recovered_eps}"
        ))
