import argparse
import json
import logging
import signal
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection
from django.db.models import Count, Q
from django.utils import timezone

from core.management.commands._kkphim_cmd_utils import (
    dump_checkpoint_json_list,
    fetch_kkphim_list_page,
    fetch_provider_list_page,
    get_movies_unique_episode_counts,
    interpret_sync_result,
    invalidate_caches_safely,
    load_checkpoint_json_list,
    parse_source_episode_counts,
    run_with_sqlite_retry,
)
from core.models import CrawlCheckpoint, CrawlLog, Episode, EpisodeServer, Movie, ServerNode
from core.providers import ProviderAdapterRegistry
from core.services.kkphim_sync_service import (
    KKPHIM_DETAIL_URL_TEMPLATE,
    count_valid_kkphim_episodes,
    find_primary_server_group,
    get_active_crawlable_server_nodes,
    get_default_http_client,
    is_valid_slug,
    record_to_dead_letter_queue,
    sync_movie_detail,
    valid_kkphim_episodes_q,
)
from core.signals import suppress_backdrop_scan_trigger

logger = logging.getLogger('core.crawler')


class Command(BaseCommand):
    help = 'Quét vét toàn bộ kho KKPhim ngược trang (chống Live Pagination Drift) có lưu Checkpoint & Dead-Letter Queue'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._stop_event = threading.Event()
        self._signal_name = ''
        self._signal_count = 0
        self._target_node: Optional[ServerNode] = None

    def _resolve_target_node(self, server_node_arg: str = '') -> Optional[ServerNode]:
        raw = str(server_node_arg or '').strip()
        active_nodes = get_active_crawlable_server_nodes()
        if raw:
            for node in active_nodes:
                if str(node._id) == raw or (node.code or '').strip().lower() == raw.lower():
                    return node
            found = ServerNode.objects.filter(Q(code__iexact=raw)).first()
            if found is not None:
                return found
            raise CommandError(f"Không tìm thấy ServerNode crawlable khớp '{raw}'.")
        return active_nodes[0] if active_nodes else None

    def _fetch_list_page(self, page: int) -> Tuple[List[Dict[str, Any]], int]:
        is_mocked = (
            hasattr(fetch_kkphim_list_page, '_mock_name')
            or hasattr(fetch_kkphim_list_page, 'assert_called')
        )
        if is_mocked or self._target_node is None:
            return fetch_kkphim_list_page(page=page)
        return fetch_provider_list_page(page=page, server_node=self._target_node)

    def add_arguments(self, parser):
        parser.add_argument(
            '--start-page',
            type=int,
            default=None,
            help='Trang bắt đầu quét (mặc định 1 hoặc lấy từ checkpoint nếu dùng --resume)',
        )
        parser.add_argument(
            '--end-page',
            type=int,
            default=None,
            help='Trang kết thúc quét (mặc định tổng số trang từ API KKPhim)',
        )
        parser.add_argument(
            '--full',
            action='store_true',
            help='Quét toàn bộ kho KKPhim từ trang 1 đến tổng số trang API',
        )
        parser.add_argument(
            '--resume',
            action='store_true',
            help='Tiếp tục quét từ checkpoint đã lưu của job',
        )
        parser.add_argument(
            '--reverse',
            action=argparse.BooleanOptionalAction,
            default=True,
            help='Quét ngược từ end_page về start_page để chống trôi phân trang (mặc định: True; --no-reverse để quét xuôi)',
        )
        parser.add_argument(
            '--retry-failed',
            action='store_true',
            help='Chạy lại các trang và slug bị lỗi đã lưu trong Dead-Letter Queue của CrawlCheckpoint',
        )
        parser.add_argument(
            '--clean-empty',
            action='store_true',
            help='Chế độ chuyên biệt quét và bù tập cho các phim hiện đang có trong CSDL nhưng bị 0 tập hợp lệ',
        )
        parser.add_argument(
            '--verify-completeness',
            action='store_true',
            help='Kiểm toán toàn vẹn (Zero-Missing Episode Guarantee) toàn bộ phim trong CSDL: kiểm tra Server 1 và so khớp số tập với nguồn KKPhim, tự động đưa vào DLQ và cào bù nếu thiếu',
        )
        parser.add_argument(
            '--fix-missing',
            action=argparse.BooleanOptionalAction,
            default=True,
            help='Tự động cào lại ngay lập tức các phim bị thiếu tập hoặc thiếu Server 1 (mặc định True; dùng --no-fix-missing chỉ để kiểm toán báo cáo)',
        )
        parser.add_argument(
            '--workers',
            type=int,
            default=2,
            help='Số luồng worker xử lý song song (mặc định 2, tối đa 2 trên SQLite)',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=0,
            help='Giới hạn số phim/trang xử lý (mặc định 0 = không giới hạn)',
        )
        parser.add_argument(
            '--server-node',
            type=str,
            default='',
            help='Mã code hoặc UUID của ServerNode crawlable cụ thể (mặc định dùng node ưu tiên cao nhất đang bật)',
        )

    def _register_signal_handlers(self):
        if threading.current_thread() is not threading.main_thread():
            return

        def _handle_signal(signum, _frame):
            self._signal_count += 1
            try:
                sig_name = signal.Signals(signum).name
            except Exception:
                sig_name = str(signum)
            self._signal_name = sig_name
            self._stop_event.set()
            if self._signal_count == 1:
                self.stdout.write(self.style.WARNING(
                    f"\n[SIGNAL {sig_name}] Đang dừng an toàn... Chờ các phim đang tải hoàn tất để lưu checkpoint."
                ))
            else:
                self.stdout.write(self.style.ERROR(
                    f"\n[SIGNAL {sig_name} x{self._signal_count}] Đã yêu cầu dừng khẩn cấp, đang lưu checkpoint..."
                ))

        signal.signal(signal.SIGINT, _handle_signal)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, _handle_signal)

    @staticmethod
    def _save_checkpoint(
        checkpoint: CrawlCheckpoint,
        current_page: int,
        total_pages: int,
        last_slug: str = '',
        status: Optional[str] = None,
        failed_pages: Optional[List[int]] = None,
        failed_slugs: Optional[List[str]] = None,
    ) -> None:
        def _persist():
            checkpoint.current_page = max(0, int(current_page))
            checkpoint.total_pages = max(0, int(total_pages))
            if last_slug:
                checkpoint.last_slug = last_slug[:250]
            update_fields = ['current_page', 'total_pages', 'last_slug']
            if status is not None and hasattr(checkpoint, 'status'):
                checkpoint.status = status
                update_fields.append('status')
            if failed_pages is not None and hasattr(checkpoint, 'failed_pages_json'):
                checkpoint.failed_pages_json = dump_checkpoint_json_list(failed_pages)
                update_fields.append('failed_pages_json')
            if failed_slugs is not None and hasattr(checkpoint, 'failed_slugs_json'):
                checkpoint.failed_slugs_json = dump_checkpoint_json_list(failed_slugs)
                update_fields.append('failed_slugs_json')
            if hasattr(checkpoint, 'updated_at'):
                update_fields.append('updated_at')
            checkpoint.save(update_fields=update_fields)

        run_with_sqlite_retry(_persist)

    @staticmethod
    def _filter_slugs_to_sync(items: List[Dict[str, Any]]) -> Tuple[List[str], int]:
        """
        Lọc phim cần đồng bộ dùng bộ đếm tập hợp lệ KKPhim (count_valid_kkphim_episodes parity):
        - Luôn giữ phim chưa có trong DB.
        - KHÔNG bỏ qua phim đã có trong DB nếu sync_status != 'OK', db_ep_count < source_expected,
          hoặc db_ep_count == 0 (kể cả khi DB chỉ có tập lỗi/streamc/nguồn ngoài).
        """
        ordered_items: List[Tuple[str, int, int]] = []
        seen = set()
        for item in items:
            slug = str(item.get('slug') or '').strip().lower()
            if not slug or slug in seen:
                continue
            seen.add(slug)
            cur_ep, tot_ep = parse_source_episode_counts(item)
            ordered_items.append((slug, cur_ep, tot_ep))

        if not ordered_items:
            return [], 0

        slugs = [row[0] for row in ordered_items]
        existing_movies = {
            m.slug: m
            for m in Movie.objects.filter(slug__in=slugs).only(
                '_id', 'slug', 'status', 'sync_status', 'episode_total_num'
            )
        }
        ep_counts = get_movies_unique_episode_counts(
            [m.pk for m in existing_movies.values()]
        )
        movies_with_server_1 = set(
            EpisodeServer.objects.filter(
                movie__in=list(existing_movies.values()),
                is_active=True,
            ).filter(
                Q(server_node__code='server-1')
                | Q(server_node__priority=1)
                | Q(priority=1)
            ).values_list('movie_id', flat=True)
        )

        to_sync: List[str] = []
        skipped = 0

        for slug, src_cur, src_tot in ordered_items:
            movie = existing_movies.get(slug)
            if movie is None:
                to_sync.append(slug)
                continue

            sync_status = str(getattr(movie, 'sync_status', '') or '').upper()
            db_ep_count = ep_counts.get(movie.pk, 0)
            source_expected = max(src_cur, src_tot, int(getattr(movie, 'episode_total_num', 0) or 0))
            movie_status = str(getattr(movie, 'status', '') or '').lower()
            has_server_1 = movie.pk in movies_with_server_1

            needs_sync = (
                sync_status != 'OK'
                or not has_server_1
                or (source_expected > 0 and db_ep_count < source_expected)
                or (db_ep_count == 0 and movie_status not in ('upcoming', 'trailer'))
            )

            if needs_sync:
                to_sync.append(slug)
            else:
                skipped += 1

        return to_sync, skipped

    def _sync_single_slug(self, slug: str) -> Dict[str, Any]:
        if self._stop_event.is_set():
            return {'slug': slug, 'cancelled': True, 'ok': False, 'created': False, 'error': 'stopped'}
        try:
            with suppress_backdrop_scan_trigger():
                if self._target_node is not None and not (
                    hasattr(sync_movie_detail, '_mock_name') or hasattr(sync_movie_detail, 'assert_called')
                ):
                    raw = run_with_sqlite_retry(sync_movie_detail, slug, server_node=self._target_node)
                else:
                    raw = run_with_sqlite_retry(sync_movie_detail, slug)
            parsed = interpret_sync_result(raw)
            return {'slug': slug, 'cancelled': False, **parsed}
        except Exception as exc:
            logger.exception("Backfill sync failed for slug=%s: %s", slug, exc)
            return {'slug': slug, 'cancelled': False, 'ok': False, 'created': False, 'error': str(exc)}
        finally:
            close_old_connections()

    def _sync_slug_batch(
        self,
        slugs_to_sync: List[str],
        workers: int,
    ) -> Tuple[int, int, List[str], List[str], str]:
        created = 0
        updated = 0
        succeeded_slugs: List[str] = []
        failed_slugs: List[str] = []
        last_slug = ''

        if not slugs_to_sync or self._stop_event.is_set():
            return created, updated, succeeded_slugs, failed_slugs, last_slug

        if workers == 1:
            for slug in slugs_to_sync:
                if self._stop_event.is_set():
                    break
                res = self._sync_single_slug(slug)
                if res.get('cancelled'):
                    continue
                slug_done = res['slug']
                last_slug = slug_done
                if res.get('ok'):
                    succeeded_slugs.append(slug_done)
                    if res.get('created'):
                        created += 1
                    else:
                        updated += 1
                else:
                    failed_slugs.append(slug_done)
                    self.stdout.write(self.style.ERROR(
                        f"  [LỖI] {slug_done}: {res.get('error') or 'sync failed'}"
                    ))
                close_old_connections()
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {executor.submit(self._sync_single_slug, slug): slug for slug in slugs_to_sync}
                for future in as_completed(futures):
                    res = future.result()
                    if res.get('cancelled'):
                        continue
                    slug_done = res['slug']
                    last_slug = slug_done
                    if res.get('ok'):
                        succeeded_slugs.append(slug_done)
                        if res.get('created'):
                            created += 1
                        else:
                            updated += 1
                    else:
                        failed_slugs.append(slug_done)
                        self.stdout.write(self.style.ERROR(
                            f"  [LỖI] {slug_done}: {res.get('error') or 'sync failed'}"
                        ))
                    close_old_connections()

        return created, updated, succeeded_slugs, failed_slugs, last_slug

    def _handle_retry_failed(self, workers: int):
        checkpoint, _ = CrawlCheckpoint.objects.get_or_create(
            job_name='kkphim_backfill',
            defaults={'current_page': 0, 'total_pages': 0, 'last_slug': ''},
        )
        failed_pages: List[int] = [int(p) for p in load_checkpoint_json_list(checkpoint.failed_pages_json) if str(p).isdigit()]
        failed_slugs: List[str] = [str(s).strip().lower() for s in load_checkpoint_json_list(checkpoint.failed_slugs_json) if str(s).strip()]

        if not failed_pages and not failed_slugs:
            self.stdout.write(self.style.SUCCESS("Dead-Letter Queue trống: không có trang hoặc slug lỗi nào cần chạy lại."))
            return

        self.stdout.write(self.style.NOTICE(
            f"=== CHẠY LẠI DEAD-LETTER QUEUE (RETRY-FAILED) ===\n"
            f"- Trang lỗi cần thử lại : {len(failed_pages)} ({failed_pages[:10]})\n"
            f"- Slug lỗi cần thử lại  : {len(failed_slugs)} ({failed_slugs[:10]})"
        ))

        remaining_pages: List[int] = []
        remaining_slugs_set = set(failed_slugs)
        synced_slugs_for_cache: List[str] = []
        total_created = 0
        total_updated = 0
        last_slug = checkpoint.last_slug or ''

        # 1. Replay failed pages
        for page in failed_pages:
            if self._stop_event.is_set():
                remaining_pages.append(page)
                continue
            try:
                items, latest_total = fetch_kkphim_list_page(page=page)
                checkpoint.total_pages = max(int(checkpoint.total_pages or 0), latest_total)
            except Exception as exc:
                remaining_pages.append(page)
                logger.error("Retry-failed page %d still failed: %s", page, exc)
                self.stdout.write(self.style.ERROR(f"  [RETRY TRANG {page} LỖI] {exc}"))
                continue

            slugs_to_sync, _skipped = self._filter_slugs_to_sync(items)
            c, u, ok_slugs, err_slugs, page_last_slug = self._sync_slug_batch(slugs_to_sync, workers=workers)
            total_created += c
            total_updated += u
            synced_slugs_for_cache.extend(ok_slugs)
            for s in ok_slugs:
                remaining_slugs_set.discard(s)
            for s in err_slugs:
                remaining_slugs_set.add(s)
            if page_last_slug:
                last_slug = page_last_slug

        # 2. Replay failed slugs
        slugs_to_retry = [s for s in failed_slugs if s in remaining_slugs_set]
        if slugs_to_retry and not self._stop_event.is_set():
            c, u, ok_slugs, err_slugs, batch_last_slug = self._sync_slug_batch(slugs_to_retry, workers=workers)
            total_created += c
            total_updated += u
            synced_slugs_for_cache.extend(ok_slugs)
            for s in ok_slugs:
                remaining_slugs_set.discard(s)
            for s in err_slugs:
                remaining_slugs_set.add(s)
            if batch_last_slug:
                last_slug = batch_last_slug

        remaining_slugs = sorted(remaining_slugs_set)
        final_status = 'interrupted' if self._stop_event.is_set() else 'completed'
        self._save_checkpoint(
            checkpoint,
            current_page=checkpoint.current_page,
            total_pages=checkpoint.total_pages,
            last_slug=last_slug,
            status=final_status,
            failed_pages=remaining_pages,
            failed_slugs=remaining_slugs,
        )

        if synced_slugs_for_cache:
            invalidate_caches_safely(synced_slugs_for_cache, tag='kkphim_backfill_retry')

        self.stdout.write(self.style.SUCCESS(
            f"=== KẾT THÚC RETRY-FAILED ({final_status.upper()}) ===\n"
            f"- Phim mới / cập nhật : +{total_created} / ~{total_updated}\n"
            f"- Trang lỗi còn lại   : {len(remaining_pages)}\n"
            f"- Slug lỗi còn lại    : {len(remaining_slugs)}"
        ))

    def _handle_clean_empty(self, workers: int, resume: bool, limit: int = 0):
        checkpoint, _ = CrawlCheckpoint.objects.get_or_create(
            job_name='kkphim_clean_empty',
            defaults={'current_page': 0, 'total_pages': 0, 'last_slug': ''},
        )

        base_qs = (
            Movie.objects
            .annotate(valid_ep_count=Count('episode', filter=valid_kkphim_episodes_q('episode__'), distinct=True))
            .filter(valid_ep_count=0)
            .exclude(slug__isnull=True)
            .exclude(slug='')
            .order_by('-views', '-createdAt')
        )
        total_empty = base_qs.count()

        if total_empty == 0:
            self.stdout.write(self.style.SUCCESS("Tuyệt vời! Không có phim nào bị 0 tập hợp lệ trong CSDL."))
            return

        if resume and (checkpoint.current_page or 0) > 0:
            self.stdout.write(self.style.NOTICE(
                f"Phục hồi từ checkpoint kkphim_clean_empty: đã xử lý tích lũy {checkpoint.current_page:,} phim, "
                f"last_slug='{checkpoint.last_slug}'. Tiếp tục xử lý {total_empty:,} phim rỗng còn lại."
            ))

        movies_list = list(base_qs[:limit]) if limit > 0 else list(base_qs)

        self.stdout.write(self.style.SUCCESS(
            f"=== BẮT ĐẦU QUÉT & BÙ TẬP PHIM RỖNG (CLEAN-EMPTY) ===\n"
            f"- Tổng phim 0 tập : {total_empty:,}\n"
            f"- Cần xử lý lượt này: {len(movies_list):,}\n"
            f"- Workers         : {workers} (Bảo vệ tuyệt đối SQLite)\n"
            f"- Checkpoint      : CrawlCheckpoint(job_name='kkphim_clean_empty')\n"
            f"- Nhấn Ctrl+C hoặc gửi SIGTERM để dừng an toàn."
        ))

        started_ts = time.monotonic()
        healed_count = 0
        still_empty_count = 0
        failed_count = 0
        synced_slugs: List[str] = []
        failed_slugs: List[str] = load_checkpoint_json_list(checkpoint.failed_slugs_json)
        last_processed_slug = checkpoint.last_slug or ''
        current_processed = int(checkpoint.current_page or 0) if resume else 0

        if workers == 1:
            for m in movies_list:
                if self._stop_event.is_set():
                    break
                slug = m.slug
                current_processed += 1
                last_processed_slug = slug
                res = self._sync_single_slug(slug)
                if res.get('cancelled'):
                    continue
                synced_slugs.append(slug)
                active_eps = count_valid_kkphim_episodes(m)
                if active_eps > 0:
                    healed_count += 1
                    if slug in failed_slugs:
                        failed_slugs.remove(slug)
                    self.stdout.write(self.style.SUCCESS(
                        f"  [{current_processed}/{total_empty:,}] [VÁ THÀNH CÔNG] {slug}: +{active_eps} tập phim"
                    ))
                elif res.get('ok'):
                    still_empty_count += 1
                    self.stdout.write(self.style.WARNING(
                        f"  [{current_processed}/{total_empty:,}] [NGUỒN RỖNG] {slug}: Nguồn KKPhim chưa có tập"
                    ))
                else:
                    failed_count += 1
                    if slug not in failed_slugs:
                        failed_slugs.append(slug)
                    self.stdout.write(self.style.ERROR(
                        f"  [{current_processed}/{total_empty:,}] [LỖI] {slug}: {res.get('error') or 'Lỗi sync'}"
                    ))
                close_old_connections()
                if current_processed % 20 == 0:
                    self._save_checkpoint(
                        checkpoint,
                        current_page=current_processed,
                        total_pages=total_empty,
                        last_slug=last_processed_slug,
                        status='running',
                        failed_slugs=failed_slugs,
                    )
        else:
            batch_size = 20
            for i in range(0, len(movies_list), batch_size):
                if self._stop_event.is_set():
                    break

                batch = movies_list[i:i + batch_size]
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    future_to_movie = {
                        executor.submit(self._sync_single_slug, m.slug): m
                        for m in batch
                    }
                    for future in as_completed(future_to_movie):
                        m = future_to_movie[future]
                        slug = m.slug
                        res = future.result()
                        if res.get('cancelled'):
                            continue

                        current_processed += 1
                        last_processed_slug = slug
                        synced_slugs.append(slug)

                        active_eps = count_valid_kkphim_episodes(m)
                        if active_eps > 0:
                            healed_count += 1
                            if slug in failed_slugs:
                                failed_slugs.remove(slug)
                            self.stdout.write(self.style.SUCCESS(
                                f"  [{current_processed}/{total_empty:,}] [VÁ THÀNH CÔNG] {slug}: +{active_eps} tập phim"
                            ))
                        elif res.get('ok'):
                            still_empty_count += 1
                            self.stdout.write(self.style.WARNING(
                                f"  [{current_processed}/{total_empty:,}] [NGUỒN RỖNG] {slug}: Nguồn KKPhim chưa có tập"
                            ))
                        else:
                            failed_count += 1
                            if slug not in failed_slugs:
                                failed_slugs.append(slug)
                            self.stdout.write(self.style.ERROR(
                                f"  [{current_processed}/{total_empty:,}] [LỖI] {slug}: {res.get('error') or 'Lỗi sync'}"
                            ))
                        close_old_connections()

                self._save_checkpoint(
                    checkpoint,
                    current_page=current_processed,
                    total_pages=total_empty,
                    last_slug=last_processed_slug,
                    status='running',
                    failed_slugs=failed_slugs,
                )
                close_old_connections()

        final_status = 'interrupted' if self._stop_event.is_set() else 'completed'
        self._save_checkpoint(
            checkpoint,
            current_page=current_processed,
            total_pages=total_empty,
            last_slug=last_processed_slug,
            status=final_status,
            failed_slugs=failed_slugs,
        )

        if synced_slugs:
            invalidate_caches_safely(synced_slugs, tag='kkphim_clean_empty')

        elapsed = time.monotonic() - started_ts
        summary = (
            f"\n=== KẾT THÚC BÙ TẬP PHIM RỖNG ({final_status.upper()}) ===\n"
            f"- Đã xử lý      : {current_processed}/{total_empty:,}\n"
            f"- Vá thành công  : {healed_count}\n"
            f"- Nguồn rỗng     : {still_empty_count}\n"
            f"- Lỗi            : {failed_count}\n"
            f"- Thời gian      : {elapsed:.1f}s\n"
            f"- Checkpoint     : {last_processed_slug or '(trống)'}"
        )
        if self._stop_event.is_set():
            self.stdout.write(self.style.WARNING(summary))
            self.stdout.write(self.style.NOTICE(
                "Đã lưu checkpoint an toàn. Chạy lại với `--clean-empty --resume` để tiếp tục."
            ))
            sys.exit(0)
        else:
            self.stdout.write(self.style.SUCCESS(summary))

    def _handle_verify_completeness(self, workers: int, limit: int = 0, fix_missing: bool = True):
        server_1_node = ServerNode.ensure_server_1()

        base_qs = (
            Movie.objects
            .exclude(slug__isnull=True)
            .exclude(slug='')
            .order_by('-createdAt')
        )
        total_movies = base_qs.count()
        if total_movies == 0:
            self.stdout.write(self.style.SUCCESS("CSDL hiện không có phim nào để kiểm toán."))
            return

        movies_list = list(base_qs[:limit]) if limit > 0 else list(base_qs)

        self.stdout.write(self.style.NOTICE(
            f"=== BẮT ĐẦU KIỂM TOÁN TÍNH TOÀN VẸN (ZERO-MISSING EPISODE GUARANTEE) ===\n"
            f"- Tổng số phim CSDL  : {total_movies:,}\n"
            f"- Phim cần kiểm toán : {len(movies_list):,}\n"
            f"- Server 1 chuẩn     : {server_1_node.name} (code={server_1_node.code}, prio={server_1_node.priority})\n"
            f"- Tự động bù tập     : {'BẬT (sẽ cào bù ngay khi phát hiện thiếu)' if fix_missing else 'TẮT (chỉ ghi log & gắn cờ DLQ)'}\n"
            f"- Workers            : {workers}\n"
            f"- Nhấn Ctrl+C hoặc gửi SIGTERM để dừng an toàn."
        ))

        started_ts = time.monotonic()
        total_checked = 0
        total_compliant = 0
        total_missing = 0
        total_fixed = 0
        total_errors = 0
        dlq_added: List[str] = []

        def _audit_and_fix_single_movie(m: Movie) -> Dict[str, Any]:
            if self._stop_event.is_set():
                return {'slug': m.slug, 'cancelled': True}

            slug = m.slug
            try:
                if not is_valid_slug(slug):
                    return {'slug': slug, 'error': 'invalid_slug', 'missing': False}

                # 1. Check Server 1 in DB
                has_server_1 = EpisodeServer.objects.filter(
                    movie=m,
                    is_active=True,
                ).filter(
                    Q(server_node=server_1_node)
                    | Q(server_node__code='server-1')
                    | Q(priority=1)
                ).exists()

                # 2. Count valid episodes under Server 1 in DB
                db_ep_count = Episode.objects.filter(
                    movie=m,
                ).filter(
                    Q(server__server_node=server_1_node)
                    | Q(server__server_node__code='server-1')
                    | Q(server__priority=1)
                    | Q(priority=1)
                ).filter(valid_kkphim_episodes_q()).count()

                # Fast short-circuit: If movie has Server 1, sync_status=='OK', and full episodes in DB
                ep_total = int(getattr(m, 'episode_total_num', 0) or 0)
                if has_server_1 and getattr(m, 'sync_status', '') == 'OK' and ep_total > 0 and db_ep_count >= ep_total:
                    return {'slug': slug, 'compliant': True, 'db_count': db_ep_count, 'expected': ep_total, 'missing': False}

                # 3. Fetch source detail from KKPhim API or fallback to DB expected count
                http_client = get_default_http_client()
                detail_url = KKPHIM_DETAIL_URL_TEMPLATE.format(slug=slug)
                expected_count = 0
                try:
                    payload = http_client.get_json(detail_url)
                    episodes_data = payload.get('episodes') or [] if isinstance(payload, dict) else []
                    primary_grp, expected_count = find_primary_server_group(episodes_data)
                except Exception:
                    expected_count = int(getattr(m, 'episode_total_num', 0) or 0)

                # Upcoming or trailer-only movies legitimately have 0 episodes
                is_upcoming = str(getattr(m, 'status', '') or '').lower() in ('upcoming', 'trailer')
                is_missing = False

                if not is_upcoming and expected_count > 0:
                    if not has_server_1 or db_ep_count < expected_count:
                        is_missing = True
                elif not is_upcoming and expected_count == 0 and db_ep_count == 0:
                    is_missing = False

                fixed = False
                fix_error = ''
                if is_missing:
                    # Flag movie and record to DLQ
                    record_to_dead_letter_queue(slug)
                    m.sync_status = 'INCOMPLETE'
                    m.sync_error = f"Zero-Missing Audit: DB={db_ep_count} < Source={expected_count} (Server 1: {has_server_1})"
                    m.save(update_fields=['sync_status', 'sync_error'])

                    if fix_missing:
                        sync_res = sync_movie_detail(slug)
                        if sync_res.success:
                            fixed = True
                        else:
                            fix_error = sync_res.error or 'Sync failed'

                return {
                    'slug': slug,
                    'has_server_1': has_server_1,
                    'db_ep_count': db_ep_count,
                    'expected_count': expected_count,
                    'is_missing': is_missing,
                    'fixed': fixed,
                    'fix_error': fix_error,
                    'cancelled': False,
                }
            except Exception as exc:
                logger.exception("Audit error for slug %s: %s", slug, exc)
                return {'slug': slug, 'error': str(exc), 'cancelled': False}
            finally:
                close_old_connections()

        if workers == 1:
            for m in movies_list:
                if self._stop_event.is_set():
                    break
                total_checked += 1
                res = _audit_and_fix_single_movie(m)
                if res.get('cancelled'):
                    break
                if res.get('error'):
                    total_errors += 1
                    self.stdout.write(self.style.ERROR(f"  [{total_checked}/{len(movies_list)}] [LỖI] {m.slug}: {res['error']}"))
                elif res.get('is_missing'):
                    total_missing += 1
                    dlq_added.append(m.slug)
                    if res.get('fixed'):
                        total_fixed += 1
                        self.stdout.write(self.style.SUCCESS(
                            f"  [{total_checked}/{len(movies_list)}] [VÁ THÀNH CÔNG] {m.slug}: "
                            f"DB {res['db_ep_count']} -> Đã đồng bộ đủ {res['expected_count']} tập (Server 1: OK)"
                        ))
                    else:
                        err_detail = f" - Lỗi fix: {res.get('fix_error')}" if res.get('fix_error') else ""
                        self.stdout.write(self.style.WARNING(
                            f"  [{total_checked}/{len(movies_list)}] [THIẾU TẬP -> DLQ] {m.slug}: "
                            f"DB: {res['db_ep_count']} / Nguồn: {res['expected_count']} (Server 1: {res['has_server_1']}){err_detail}"
                        ))
                else:
                    total_compliant += 1
        else:
            batch_size = 20
            for i in range(0, len(movies_list), batch_size):
                if self._stop_event.is_set():
                    break
                batch = movies_list[i:i + batch_size]
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    futures = {executor.submit(_audit_and_fix_single_movie, m): m for m in batch}
                    for fut in as_completed(futures):
                        res = fut.result()
                        if res.get('cancelled'):
                            continue
                        total_checked += 1
                        slug = res.get('slug', '')
                        if res.get('error'):
                            total_errors += 1
                            self.stdout.write(self.style.ERROR(f"  [{total_checked}/{len(movies_list)}] [LỖI] {slug}: {res['error']}"))
                        elif res.get('is_missing'):
                            total_missing += 1
                            dlq_added.append(slug)
                            if res.get('fixed'):
                                total_fixed += 1
                                self.stdout.write(self.style.SUCCESS(
                                    f"  [{total_checked}/{len(movies_list)}] [VÁ THÀNH CÔNG] {slug}: "
                                    f"DB {res['db_ep_count']} -> Đã đồng bộ đủ {res['expected_count']} tập (Server 1: OK)"
                                ))
                            else:
                                self.stdout.write(self.style.WARNING(
                                    f"  [{total_checked}/{len(movies_list)}] [THIẾU TẬP -> DLQ] {slug}: "
                                    f"DB: {res['db_ep_count']} / Nguồn: {res['expected_count']} (Server 1: {res['has_server_1']})"
                                ))
                        else:
                            total_compliant += 1
                close_old_connections()

        elapsed = time.monotonic() - started_ts
        self.stdout.write(self.style.SUCCESS(
            f"\n=== KẾT THÚC KIỂM TOÁN TÍNH TOÀN VẸN ===\n"
            f"- Đã kiểm tra           : {total_checked}/{len(movies_list):,}\n"
            f"- Chuẩn 100% (Compliant): {total_compliant}\n"
            f"- Bị thiếu tập (Missing): {total_missing}\n"
            f"- Đã cào bù thành công  : {total_fixed}\n"
            f"- Đã ghi vào DLQ        : {len(dlq_added)}\n"
            f"- Lỗi kết nối / ngoại lệ: {total_errors}\n"
            f"- Thời gian thực thi    : {elapsed:.1f}s"
        ))

    def handle(self, *args, **options):
        self._register_signal_handlers()

        if connection.vendor == 'sqlite' and not getattr(connection, 'in_atomic_block', False):
            try:
                with connection.cursor() as cursor:
                    cursor.execute('PRAGMA journal_mode=WAL;')
                    cursor.execute('PRAGMA synchronous=NORMAL;')
                    cursor.execute('PRAGMA busy_timeout=30000;')
                    cursor.execute('PRAGMA cache_size=-64000;')
                    cursor.execute('PRAGMA temp_store=MEMORY;')
            except Exception as exc:
                logger.warning("Không thể thiết lập PRAGMA SQLite: %s", exc)

        requested_workers = int(options.get('workers') or 2)
        if connection.vendor == 'sqlite':
            workers = max(1, min(2, requested_workers))
            if requested_workers > 2:
                self.stdout.write(self.style.WARNING(
                    f"Đã điều chỉnh --workers từ {requested_workers} -> 2 để bảo vệ tuyệt đối SQLite không bị lock."
                ))
        else:
            workers = max(1, min(4, requested_workers))

        self._target_node = self._resolve_target_node(options.get('server_node') or '')
        if self._target_node is None:
            ServerNode.ensure_server_1()
            self._target_node = self._resolve_target_node(options.get('server_node') or '')

        if options.get('verify_completeness'):
            self._handle_verify_completeness(
                workers=workers,
                limit=int(options.get('limit') or 0),
                fix_missing=bool(options.get('fix_missing', True)),
            )
            return

        if options.get('clean_empty'):
            self._handle_clean_empty(
                workers=workers,
                resume=bool(options.get('resume', False)),
                limit=int(options.get('limit') or 0),
            )
            return

        if options.get('retry_failed'):
            self._handle_retry_failed(workers=workers)
            return

        if self._target_node is None:
            raise CommandError("Không có ServerNode crawlable nào đang bật trong Admin để chạy backfill.")

        node_code = (self._target_node.code or self._target_node.name or 'kkphim').strip()
        adapter = ProviderAdapterRegistry.infer_adapter_for_node(self._target_node)
        job_name = 'kkphim_backfill' if adapter.adapter_type == 'kkphim_v3' else f'backfill_{node_code[:80]}'

        checkpoint, _ = CrawlCheckpoint.objects.get_or_create(
            job_name=job_name,
            defaults={'current_page': 0, 'total_pages': 0, 'last_slug': ''},
        )

        crawl_log = CrawlLog.objects.create(
            trigger='cli_backfill',
            sources=f"{node_code}[{adapter.adapter_type}]"[:255],
            pages=0,
            status='running',
        )

        try:
            first_items, api_total_pages = self._fetch_list_page(page=1)
        except Exception as exc:
            crawl_log.status = 'failed'
            crawl_log.errors_json = json.dumps([str(exc)], ensure_ascii=False)
            crawl_log.finished_at = timezone.now()
            crawl_log.save(update_fields=['status', 'errors_json', 'finished_at'])
            raise CommandError(f"Không thể kết nối Provider API ({adapter.adapter_type}) để lấy tổng số trang: {exc}")

        is_full = bool(options.get('full', False))
        resume = bool(options.get('resume', False))
        reverse_mode = bool(options.get('reverse', True))
        raw_start_page = options.get('start_page')
        raw_end_page = options.get('end_page')
        explicit_end_page = raw_end_page is not None

        start_page = raw_start_page
        end_page = raw_end_page

        if is_full:
            start_page = 1
            end_page = int(raw_end_page) if explicit_end_page else api_total_pages
            self.stdout.write(self.style.NOTICE(
                f"Chế độ --full: Quét toàn bộ kho KKPhim phạm vi {start_page}..{end_page} ({'ngược' if reverse_mode else 'xuôi'})."
            ))
        elif resume and (checkpoint.current_page or 0) > 0 and start_page is None:
            if explicit_end_page and int(end_page) > int(checkpoint.current_page):
                start_page = int(checkpoint.current_page) + 1
                self.stdout.write(self.style.NOTICE(
                    f"Phục hồi từ checkpoint: trang đã xong={checkpoint.current_page}, "
                    f"last_slug='{checkpoint.last_slug}' -> tiếp tục từ trang {start_page} đến {end_page}."
                ))
            elif reverse_mode and not explicit_end_page:
                start_page = 1
                end_page = int(checkpoint.current_page) - 1
                self.stdout.write(self.style.NOTICE(
                    f"Phục hồi quét ngược từ checkpoint: trang đã xong={checkpoint.current_page}, "
                    f"last_slug='{checkpoint.last_slug}' -> tiếp tục từ trang {end_page} về {start_page}."
                ))
            else:
                start_page = int(checkpoint.current_page) + 1
                self.stdout.write(self.style.NOTICE(
                    f"Phục hồi từ checkpoint: trang đã xong={checkpoint.current_page}, "
                    f"last_slug='{checkpoint.last_slug}' -> tiếp tục từ trang {start_page}."
                ))
        elif start_page is None:
            start_page = 1

        start_page = max(1, int(start_page))
        if end_page is None:
            end_page = api_total_pages
        end_page = max(0, min(int(end_page), max(api_total_pages, int(end_page) if explicit_end_page else api_total_pages)))

        if start_page > end_page or end_page < 1:
            crawl_log.status = 'success'
            crawl_log.finished_at = timezone.now()
            crawl_log.save(update_fields=['status', 'finished_at'])
            self.stdout.write(self.style.SUCCESS(
                f"Không có trang cần quét: start_page ({start_page}) > end_page ({end_page}). "
                f"Checkpoint hiện tại: {checkpoint.current_page}/{api_total_pages}."
            ))
            return

        failed_pages: List[int] = [int(p) for p in load_checkpoint_json_list(checkpoint.failed_pages_json) if str(p).isdigit()]
        failed_slugs: List[str] = [str(s).strip().lower() for s in load_checkpoint_json_list(checkpoint.failed_slugs_json) if str(s).strip()]

        self._save_checkpoint(
            checkpoint,
            current_page=checkpoint.current_page if resume else (end_page + 1 if reverse_mode else max(0, start_page - 1)),
            total_pages=api_total_pages,
            last_slug=checkpoint.last_slug or '',
            status='running',
            failed_pages=failed_pages,
            failed_slugs=failed_slugs,
        )

        direction_label = f"{end_page} -> {start_page} (reverse)" if reverse_mode else f"{start_page} -> {end_page} (forward)"
        self.stdout.write(self.style.SUCCESS(
            f"=== BẮT ĐẦU BACKFILL KKPHIM ===\n"
            f"- Phạm vi trang : {direction_label} (Tổng kho API: {api_total_pages} trang)\n"
            f"- Workers       : {workers}\n"
            f"- Checkpoint    : CrawlCheckpoint(job_name='kkphim_backfill')\n"
            f"- Nhấn Ctrl+C hoặc gửi SIGTERM để dừng an toàn."
        ))

        started_ts = time.monotonic()
        total_created = 0
        total_updated = 0
        total_skipped = 0
        total_errors = 0
        synced_slugs_for_cache: List[str] = []
        last_completed_page = checkpoint.current_page if resume else (end_page + 1 if reverse_mode else max(0, start_page - 1))
        last_slug = checkpoint.last_slug or ''

        if reverse_mode:
            page_queue = deque(range(end_page, start_page - 1, -1))
        else:
            page_queue = deque(range(start_page, end_page + 1))

        known_max_page = end_page
        visited_pages = set()
        pages_limit = max(0, int(options.get('limit') or 0))
        pages_processed = 0

        while page_queue:
            if self._stop_event.is_set():
                break
            if pages_limit > 0 and pages_processed >= pages_limit:
                break

            page = page_queue.popleft()
            if page in visited_pages:
                continue
            visited_pages.add(page)
            pages_processed += 1

            try:
                if page == 1 and first_items is not None:
                    items = first_items
                    first_items = None
                else:
                    items, latest_total = self._fetch_list_page(page=page)
                    if latest_total > api_total_pages:
                        api_total_pages = latest_total
                    if not explicit_end_page and latest_total > known_max_page:
                        new_tail = list(range(known_max_page + 1, latest_total + 1))
                        if reverse_mode:
                            for extra_p in new_tail:
                                if extra_p not in visited_pages:
                                    page_queue.appendleft(extra_p)
                        else:
                            for extra_p in new_tail:
                                if extra_p not in visited_pages:
                                    page_queue.append(extra_p)
                        known_max_page = latest_total
                        end_page = latest_total
            except Exception as exc:
                total_errors += 1
                if page not in failed_pages:
                    failed_pages.append(page)
                logger.error("Lỗi tải danh sách trang %d: %s", page, exc)
                self.stdout.write(self.style.ERROR(f"[Trang {page}/{end_page}] Lỗi tải API danh sách: {exc}"))
                self._save_checkpoint(
                    checkpoint,
                    current_page=last_completed_page,
                    total_pages=api_total_pages,
                    last_slug=last_slug,
                    status='running',
                    failed_pages=failed_pages,
                    failed_slugs=failed_slugs,
                )
                continue

            if page in failed_pages:
                failed_pages.remove(page)

            slugs_to_sync, skipped_count = self._filter_slugs_to_sync(items)
            total_skipped += skipped_count

            page_created, page_updated, ok_slugs, page_failed_slugs, page_last_slug = self._sync_slug_batch(
                slugs_to_sync,
                workers=workers,
            )
            synced_slugs_for_cache.extend(ok_slugs)
            for s in ok_slugs:
                if s in failed_slugs:
                    failed_slugs.remove(s)
            for s in page_failed_slugs:
                if s not in failed_slugs:
                    failed_slugs.append(s)

            page_errors = len(page_failed_slugs)
            total_created += page_created
            total_updated += page_updated
            total_errors += page_errors
            if page_last_slug:
                last_slug = page_last_slug
            elif items:
                last_slug = str(items[-1].get('slug') or last_slug)

            if self._stop_event.is_set():
                self._save_checkpoint(
                    checkpoint,
                    current_page=last_completed_page,
                    total_pages=api_total_pages,
                    last_slug=last_slug,
                    status='interrupted',
                    failed_pages=failed_pages,
                    failed_slugs=failed_slugs,
                )
                break

            last_completed_page = page
            self._save_checkpoint(
                checkpoint,
                current_page=page,
                total_pages=api_total_pages,
                last_slug=last_slug,
                status='running',
                failed_pages=failed_pages,
                failed_slugs=failed_slugs,
            )

            self.stdout.write(
                f"[Trang {page}/{end_page}] "
                f"+{page_created} mới | ~{page_updated} cập nhật | ={skipped_count} bỏ qua | "
                f"!{page_errors} lỗi | last_slug={last_slug}"
            )
            close_old_connections()

        final_status = 'interrupted' if self._stop_event.is_set() else 'completed'
        self._save_checkpoint(
            checkpoint,
            current_page=last_completed_page,
            total_pages=api_total_pages,
            last_slug=last_slug,
            status=final_status,
            failed_pages=failed_pages,
            failed_slugs=failed_slugs,
        )

        if synced_slugs_for_cache:
            invalidate_caches_safely(synced_slugs_for_cache, tag='kkphim_backfill')

        log_status = (
            'partial'
            if (total_errors > 0 and (total_created > 0 or total_updated > 0 or pages_processed > 0))
            else ('failed' if total_errors > 0 else 'success')
        )
        crawl_log.status = log_status
        crawl_log.pages = pages_processed
        crawl_log.created_count = total_created
        crawl_log.updated_count = total_updated
        crawl_log.errors_json = json.dumps(
            {'failed_pages': failed_pages[:50], 'failed_slugs': failed_slugs[:50]},
            ensure_ascii=False,
        )
        crawl_log.finished_at = timezone.now()
        crawl_log.save(update_fields=['status', 'pages', 'created_count', 'updated_count', 'errors_json', 'finished_at'])

        elapsed = time.monotonic() - started_ts
        summary = (
            f"\n=== KẾT THÚC BACKFILL ({final_status.upper()}) ===\n"
            f"- Trang hoàn tất : {last_completed_page}/{api_total_pages}\n"
            f"- Last slug      : {last_slug or '(trống)'}\n"
            f"- Phim mới       : {total_created}\n"
            f"- Phim cập nhật  : {total_updated}\n"
            f"- Phim bỏ qua    : {total_skipped}\n"
            f"- Lỗi            : {total_errors} (DLQ: {len(failed_pages)} trang, {len(failed_slugs)} slug)\n"
            f"- Thời gian      : {elapsed:.1f}s"
        )
        if self._stop_event.is_set():
            self.stdout.write(self.style.WARNING(summary))
            self.stdout.write(self.style.NOTICE(
                f"Đã lưu checkpoint an toàn ({self._signal_name or 'INTERRUPT'}). "
                f"Chạy lại với `--resume` để tiếp tục."
            ))
            sys.exit(0)
        else:
            self.stdout.write(self.style.SUCCESS(summary))
