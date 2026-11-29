import logging
import time
from datetime import timedelta
from typing import Any, Dict, List

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from core.management.commands._kkphim_cmd_utils import (
    fetch_kkphim_list_page,
    get_movies_unique_episode_counts,
    interpret_sync_result,
    invalidate_caches_safely,
    parse_source_episode_counts,
    run_with_sqlite_retry,
)
from core.models import Movie
from core.services.kkphim_sync_service import count_valid_kkphim_episodes, sync_movie_detail

logger = logging.getLogger('core.crawler')


class Command(BaseCommand):
    help = 'Đồng bộ định kỳ phim mới & tập mới cho phim đang chiếu từ KKPhim (Incremental Sync)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--pages',
            type=int,
            default=5,
            help='Số trang mới nhất cần quét từ KKPhim (mặc định 5, tối đa 10)',
        )
        parser.add_argument(
            '--stale-ongoing-limit',
            type=int,
            default=20,
            help='Số phim ongoing cũ hơn 6 giờ chưa đồng bộ cần quét thêm ngoài top pages (mặc định 20, 0 để tắt)',
        )

    def handle(self, *args, **options):
        raw_pages = int(options.get('pages') or 5)
        pages = max(1, min(10, raw_pages))
        if raw_pages != pages:
            self.stdout.write(self.style.WARNING(
                f"Đã giới hạn --pages từ {raw_pages} -> {pages} (cho phép 1..10 trang mới nhất)."
            ))

        stale_limit = max(0, int(options.get('stale_ongoing_limit') or 0))
        started_ts = time.monotonic()

        self.stdout.write(self.style.NOTICE(
            f"[{timezone.now().strftime('%Y-%m-%d %H:%M:%S')}] "
            f"Bắt đầu đồng bộ định kỳ KKPhim ({pages} trang mới nhất)..."
        ))

        candidate_items: Dict[str, Dict[str, Any]] = {}
        fetch_errors: List[str] = []

        for page in range(1, pages + 1):
            try:
                items, _ = fetch_kkphim_list_page(page=page)
                for item in items:
                    slug = str(item.get('slug') or '').strip().lower()
                    if slug and slug not in candidate_items:
                        candidate_items[slug] = item
            except Exception as exc:
                msg = f"Trang {page}: {exc}"
                fetch_errors.append(msg)
                logger.error("Incremental fetch error page=%d: %s", page, exc)
                self.stdout.write(self.style.ERROR(f"  [LỖI TẢI DANH SÁCH] {msg}"))

        slugs_in_feed = list(candidate_items.keys())
        existing_movies = {
            m.slug: m
            for m in Movie.objects.filter(slug__in=slugs_in_feed).only(
                '_id', 'slug', 'status', 'sync_status', 'episode_current', 'episode_total_num'
            )
        }
        ep_counts = get_movies_unique_episode_counts([m.pk for m in existing_movies.values()])

        slugs_to_sync: List[str] = []
        for slug, item in candidate_items.items():
            movie = existing_movies.get(slug)
            if movie is None:
                slugs_to_sync.append(slug)
                continue

            src_cur, src_tot = parse_source_episode_counts(item)
            db_ep_count = ep_counts.get(movie.pk, 0)
            src_ep_str = str(item.get('episode_current') or '').strip()
            movie_status = str(getattr(movie, 'status', '') or '').lower()
            sync_status = str(getattr(movie, 'sync_status', '') or '').upper()

            should_sync = (
                movie_status == 'ongoing'
                or sync_status != 'OK'
                or (max(src_cur, src_tot) > 0 and db_ep_count < max(src_cur, src_tot))
                or (src_ep_str and src_ep_str != str(movie.episode_current or '').strip())
                or (db_ep_count == 0 and movie_status not in ('upcoming', 'trailer'))
            )
            if should_sync:
                slugs_to_sync.append(slug)

        if stale_limit > 0:
            stale_cutoff = timezone.now() - timedelta(hours=6)
            stale_qs = (
                Movie.objects
                .filter(status='ongoing')
                .filter(Q(last_synced_at__isnull=True) | Q(last_synced_at__lt=stale_cutoff))
                .exclude(slug__in=slugs_in_feed)
                .order_by('last_synced_at')
                .only('_id', 'slug', 'status', 'sync_status', 'episode_current', 'episode_total_num')[:stale_limit]
            )
            stale_movies = list(stale_qs)
            if stale_movies:
                stale_counts = get_movies_unique_episode_counts([m.pk for m in stale_movies])
                for m in stale_movies:
                    if m.slug:
                        existing_movies[m.slug] = m
                        ep_counts[m.pk] = stale_counts.get(m.pk, 0)
                        slugs_to_sync.append(m.slug)

        new_movies_count = 0
        updated_episodes_movies_count = 0
        new_episodes_added_total = 0
        unchanged_synced_count = 0
        skipped_count = max(0, len(slugs_in_feed) - len([s for s in slugs_to_sync if s in candidate_items]))
        sync_errors: List[str] = list(fetch_errors)
        synced_slugs: List[str] = []

        for slug in slugs_to_sync:
            existed_before = slug in existing_movies
            before_movie = existing_movies.get(slug)
            before_eps = ep_counts.get(before_movie.pk, 0) if before_movie else 0

            try:
                raw_res = run_with_sqlite_retry(sync_movie_detail, slug)
                parsed = interpret_sync_result(raw_res)
                if not parsed.get('ok'):
                    err_msg = f"{slug}: {parsed.get('error') or 'sync failed'}"
                    sync_errors.append(err_msg)
                    self.stdout.write(self.style.ERROR(f"  [LỖI] {err_msg}"))
                    continue

                movie_after = Movie.objects.filter(slug=slug).only('_id', 'slug').first()
                after_eps = count_valid_kkphim_episodes(movie_after)
                synced_slugs.append(slug)

                if not existed_before or parsed.get('created'):
                    new_movies_count += 1
                    new_episodes_added_total += after_eps
                    self.stdout.write(self.style.SUCCESS(
                        f"  [MỚI] {slug} ({after_eps} tập)"
                    ))
                elif after_eps > before_eps:
                    diff = after_eps - before_eps
                    updated_episodes_movies_count += 1
                    new_episodes_added_total += diff
                    self.stdout.write(self.style.SUCCESS(
                        f"  [CẬP NHẬT TẬP] {slug}: {before_eps} -> {after_eps} (+{diff} tập)"
                    ))
                else:
                    unchanged_synced_count += 1
            except Exception as exc:
                err_msg = f"{slug}: {exc}"
                sync_errors.append(err_msg)
                logger.exception("Incremental sync error for slug=%s: %s", slug, exc)
                self.stdout.write(self.style.ERROR(f"  [LỖI] {err_msg}"))

        if synced_slugs:
            invalidate_caches_safely(synced_slugs, tag='kkphim_incremental')

        elapsed = time.monotonic() - started_ts
        report = (
            f"\n=== BÁO CÁO ĐỒNG BỘ ĐỊNH KỲ KKPHIM ===\n"
            f"- Số trang đã quét        : {pages} ({len(slugs_in_feed)} phim trên feed)\n"
            f"- Số phim mới thêm        : {new_movies_count}\n"
            f"- Số phim cập nhật tập    : {updated_episodes_movies_count} (+{new_episodes_added_total} tập mới)\n"
            f"- Số phim giữ nguyên tập  : {unchanged_synced_count} (bỏ qua nhanh: {skipped_count})\n"
            f"- Số lỗi                  : {len(sync_errors)}\n"
            f"- Thời gian thực thi      : {elapsed:.1f}s"
        )
        if sync_errors:
            self.stdout.write(self.style.WARNING(report))
            for err in sync_errors[:10]:
                self.stdout.write(self.style.ERROR(f"  • {err}"))
        else:
            self.stdout.write(self.style.SUCCESS(report))
