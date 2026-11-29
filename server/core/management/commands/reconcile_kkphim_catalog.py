import logging
import time
from collections import deque
from typing import List, Set

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection
from django.db.models import Count, Q

from core.management.commands._kkphim_cmd_utils import (
    dump_checkpoint_json_list,
    fetch_kkphim_list_page_with_meta,
    interpret_sync_result,
    invalidate_caches_safely,
    load_checkpoint_json_list,
    run_with_sqlite_retry,
)
from core.models import CrawlCheckpoint, Movie, SlugRedirect
from core.services.kkphim_sync_service import (
    is_valid_slug,
    normalize_slug,
    sync_movie_detail,
    valid_kkphim_episodes_q,
)

logger = logging.getLogger('core.crawler')


class Command(BaseCommand):
    help = 'Đối soát toàn bộ danh mục KKPhim v3 (quét ngược chống trôi trang), tìm phim thiếu trong DB và đồng bộ phim thiếu + PENDING'

    def add_arguments(self, parser):
        parser.add_argument(
            '--max-pages',
            type=int,
            default=0,
            help='Giới hạn số trang KKPhim v3 cần quét (0 = quét toàn bộ kho)',
        )
        parser.add_argument(
            '--sync-pending-limit',
            type=int,
            default=100,
            help='Số phim PENDING/rỗng tập tối đa cần đồng bộ bổ sung (0 để bỏ qua)',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Chỉ quét và báo cáo chênh lệch mà không ghi/đồng bộ phim vào DB',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=10,
            help='Số phim mỗi lô đồng bộ có throttle (mặc định 10)',
        )
        parser.add_argument(
            '--batch-delay',
            type=float,
            default=0.05,
            help='Thời gian nghỉ giữa các lô đồng bộ tính bằng giây (mặc định 0.05s)',
        )
        parser.add_argument(
            '--retry-failed',
            action='store_true',
            help='Thử lại các trang/slug đã ghi nhận trong Dead-Letter Queue của CrawlCheckpoint(kkphim_reconcile)',
        )

    @staticmethod
    def _save_checkpoint(
        checkpoint: CrawlCheckpoint,
        current_page: int,
        total_pages: int,
        last_slug: str,
        status: str,
        failed_pages: List[int],
        failed_slugs: List[str],
    ) -> None:
        def _persist():
            checkpoint.current_page = max(0, int(current_page))
            checkpoint.total_pages = max(0, int(total_pages))
            if last_slug:
                checkpoint.last_slug = last_slug[:250]
            checkpoint.status = status
            checkpoint.failed_pages_json = dump_checkpoint_json_list(failed_pages)
            checkpoint.failed_slugs_json = dump_checkpoint_json_list(failed_slugs)
            checkpoint.save(update_fields=[
                'current_page',
                'total_pages',
                'last_slug',
                'status',
                'failed_pages_json',
                'failed_slugs_json',
                'updated_at',
            ])

        run_with_sqlite_retry(_persist)

    def handle(self, *args, **options):
        max_pages = max(0, int(options.get('max_pages') or 0))
        sync_pending_limit = max(0, int(options.get('sync_pending_limit') or 0))
        dry_run = bool(options.get('dry_run', False))
        batch_size = max(1, int(options.get('batch_size') or 10))
        batch_delay = max(0.0, float(options.get('batch_delay') or 0.0))
        retry_failed = bool(options.get('retry_failed', False))

        if connection.vendor == 'sqlite' and not getattr(connection, 'in_atomic_block', False):
            try:
                with connection.cursor() as cursor:
                    cursor.execute('PRAGMA journal_mode=WAL;')
                    cursor.execute('PRAGMA synchronous=NORMAL;')
                    cursor.execute('PRAGMA busy_timeout=30000;')
            except Exception:
                pass

        started_ts = time.monotonic()
        checkpoint, _ = CrawlCheckpoint.objects.get_or_create(
            job_name='kkphim_reconcile',
            defaults={'current_page': 0, 'total_pages': 0, 'last_slug': ''},
        )

        failed_pages: List[int] = [int(p) for p in load_checkpoint_json_list(checkpoint.failed_pages_json) if str(p).isdigit()]
        failed_slugs: List[str] = [normalize_slug(s) for s in load_checkpoint_json_list(checkpoint.failed_slugs_json) if normalize_slug(s)]

        # 1. Probe KKPhim v3 page 1
        try:
            first_items, api_total_pages, api_total_items = fetch_kkphim_list_page_with_meta(page=1)
        except Exception as exc:
            raise CommandError(f"Không thể kết nối KKPhim v3 API để đối soát: {exc}")

        end_page = min(api_total_pages, max_pages) if max_pages > 0 else api_total_pages
        end_page = max(1, end_page)

        self.stdout.write(self.style.NOTICE(
            f"=== ĐỐI SOÁT DANH MỤC KKPHIM V3 ({'DRY-RUN' if dry_run else 'LIVE'}) ===\n"
            f"- Tổng kho KKPhim : {api_total_pages:,} trang (~{api_total_items:,} phim)\n"
            f"- Phạm vi quét    : {end_page} -> 1 (quét ngược chống trôi trang)\n"
            f"- Sync PENDING max: {sync_pending_limit}"
        ))

        discovered_slugs: List[str] = []
        discovered_set: Set[str] = set()
        pages_scanned = 0
        last_slug = checkpoint.last_slug or ''

        if retry_failed and failed_pages:
            page_queue = deque(sorted(set(failed_pages), reverse=True))
        else:
            page_queue = deque(range(end_page, 0, -1))

        known_max_page = end_page
        visited_pages: Set[int] = set()

        self._save_checkpoint(
            checkpoint,
            current_page=end_page,
            total_pages=api_total_pages,
            last_slug=last_slug,
            status='running',
            failed_pages=failed_pages,
            failed_slugs=failed_slugs,
        )

        while page_queue:
            page = page_queue.popleft()
            if page in visited_pages:
                continue
            visited_pages.add(page)

            try:
                if page == 1 and first_items is not None:
                    items = first_items
                    first_items = None
                else:
                    items, latest_total_pages, latest_total_items = fetch_kkphim_list_page_with_meta(page=page)
                    if latest_total_pages > api_total_pages:
                        api_total_pages = latest_total_pages
                    if latest_total_items > api_total_items:
                        api_total_items = latest_total_items
                    if max_pages == 0 and not retry_failed and latest_total_pages > known_max_page:
                        for extra_p in range(known_max_page + 1, latest_total_pages + 1):
                            if extra_p not in visited_pages:
                                page_queue.appendleft(extra_p)
                        known_max_page = latest_total_pages
            except Exception as exc:
                logger.error("Reconcile fetch failed on page %d: %s", page, exc)
                if page not in failed_pages:
                    failed_pages.append(page)
                self.stdout.write(self.style.ERROR(f"  [LỖI TRANG {page}] {exc}"))
                self._save_checkpoint(
                    checkpoint,
                    current_page=page,
                    total_pages=api_total_pages,
                    last_slug=last_slug,
                    status='running',
                    failed_pages=failed_pages,
                    failed_slugs=failed_slugs,
                )
                continue

            if page in failed_pages:
                failed_pages.remove(page)
            pages_scanned += 1

            for item in items:
                slug = normalize_slug((item or {}).get('slug'))
                if slug and is_valid_slug(slug) and slug not in discovered_set:
                    discovered_set.add(slug)
                    discovered_slugs.append(slug)
                    last_slug = slug

        # 2. Diff discovered KKPhim slugs against DB movies & redirects
        existing_db_slugs: Set[str] = {
            normalize_slug(s)
            for s in Movie.objects.exclude(slug__isnull=True).exclude(slug='').values_list('slug', flat=True)
        }
        redirect_slugs: Set[str] = {
            normalize_slug(s)
            for s in SlugRedirect.objects.values_list('old_slug', flat=True)
        }
        known_db_slugs = existing_db_slugs | redirect_slugs

        missing_slugs: List[str] = [s for s in discovered_slugs if s not in known_db_slugs]

        # 3. Collect existing PENDING / zero-valid-episode non-upcoming movies
        pending_slugs: List[str] = []
        if sync_pending_limit > 0:
            pending_qs = (
                Movie.objects
                .annotate(valid_ep_count=Count('episode', filter=valid_kkphim_episodes_q('episode__'), distinct=True))
                .filter(
                    Q(sync_status='PENDING')
                    | (
                        Q(valid_ep_count=0)
                        & ~Q(status__iexact='upcoming')
                        & ~Q(status__iexact='trailer')
                        & ~Q(sync_status='TRAILER_ONLY')
                    )
                )
                .exclude(slug__isnull=True)
                .exclude(slug='')
                .order_by('-views', '-createdAt')
                .values_list('slug', flat=True)[:sync_pending_limit]
            )
            for s in pending_qs:
                clean = normalize_slug(s)
                if clean and is_valid_slug(clean) and clean not in missing_slugs:
                    pending_slugs.append(clean)

        # Include previously dead-lettered slugs when --retry-failed is set
        retry_slug_extras: List[str] = []
        if retry_failed and failed_slugs:
            for s in failed_slugs:
                if s not in missing_slugs and s not in pending_slugs:
                    retry_slug_extras.append(s)

        slugs_to_sync = list(dict.fromkeys(missing_slugs + pending_slugs + retry_slug_extras))

        if dry_run:
            self._save_checkpoint(
                checkpoint,
                current_page=1,
                total_pages=api_total_pages,
                last_slug=last_slug,
                status='completed',
                failed_pages=failed_pages,
                failed_slugs=failed_slugs,
            )
            elapsed = time.monotonic() - started_ts
            self.stdout.write(self.style.SUCCESS(
                f"\n=== BÁO CÁO ĐỐI SOÁT KKPHIM (DRY-RUN) ===\n"
                f"- Số trang đã quét     : {pages_scanned:,}/{api_total_pages:,}\n"
                f"- Tổng slug phát hiện  : {len(discovered_slugs):,}\n"
                f"- Thiếu trong DB       : {len(missing_slugs):,}\n"
                f"- Phim PENDING cần sync: {len(pending_slugs):,}\n"
                f"- Trang lỗi (DLQ)      : {len(failed_pages):,}\n"
                f"- Thời gian            : {elapsed:.2f}s"
            ))
            return

        # 4. Sync missing + pending slugs in throttled batches
        created_count = 0
        updated_count = 0
        sync_error_count = 0
        synced_slugs: List[str] = []

        for idx in range(0, len(slugs_to_sync), batch_size):
            batch = slugs_to_sync[idx:idx + batch_size]
            for slug in batch:
                try:
                    raw_res = run_with_sqlite_retry(sync_movie_detail, slug)
                    parsed = interpret_sync_result(raw_res)
                    if parsed.get('ok'):
                        synced_slugs.append(slug)
                        last_slug = slug
                        if slug in failed_slugs:
                            failed_slugs.remove(slug)
                        if parsed.get('created'):
                            created_count += 1
                        else:
                            updated_count += 1
                    else:
                        sync_error_count += 1
                        if slug not in failed_slugs:
                            failed_slugs.append(slug)
                        self.stdout.write(self.style.ERROR(
                            f"  [LỖI SYNC] {slug}: {parsed.get('error') or 'sync failed'}"
                        ))
                except Exception as exc:
                    sync_error_count += 1
                    if slug not in failed_slugs:
                        failed_slugs.append(slug)
                    logger.exception("Reconcile sync failed for slug=%s: %s", slug, exc)
                    self.stdout.write(self.style.ERROR(f"  [LỖI SYNC] {slug}: {exc}"))
                finally:
                    close_old_connections()

            self._save_checkpoint(
                checkpoint,
                current_page=1,
                total_pages=api_total_pages,
                last_slug=last_slug,
                status='running',
                failed_pages=failed_pages,
                failed_slugs=failed_slugs,
            )
            if batch_delay > 0 and idx + batch_size < len(slugs_to_sync):
                time.sleep(batch_delay)

        self._save_checkpoint(
            checkpoint,
            current_page=1,
            total_pages=api_total_pages,
            last_slug=last_slug,
            status='completed',
            failed_pages=failed_pages,
            failed_slugs=failed_slugs,
        )

        if synced_slugs:
            invalidate_caches_safely(synced_slugs, tag='kkphim_reconcile')

        elapsed = time.monotonic() - started_ts
        self.stdout.write(self.style.SUCCESS(
            f"\n=== KẾT THÚC ĐỐI SOÁT KKPHIM ===\n"
            f"- Số trang đã quét     : {pages_scanned:,}/{api_total_pages:,}\n"
            f"- Tổng slug phát hiện  : {len(discovered_slugs):,}\n"
            f"- Thiếu trong DB       : {len(missing_slugs):,}\n"
            f"- Phim PENDING chọn    : {len(pending_slugs):,}\n"
            f"- Đồng bộ thành công   : +{created_count:,} mới | ~{updated_count:,} cập nhật\n"
            f"- Lỗi đồng bộ          : {sync_error_count:,} (DLQ: {len(failed_pages)} trang, {len(failed_slugs)} slug)\n"
            f"- Thời gian            : {elapsed:.2f}s"
        ))
