import time
import logging
from typing import List, Optional

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import Count, Q
from core.models import Movie, Episode
from core.services.kkphim_sync_service import sync_movie_detail
from core.management.commands._kkphim_cmd_utils import (
    run_with_sqlite_retry,
    interpret_sync_result,
    invalidate_caches_safely,
)

logger = logging.getLogger('core.crawler')


class Command(BaseCommand):
    help = "Tự động phát hiện và chữa lành các phim có sync_status='OK' nhưng thực tế có 0 tập phim."

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=50,
            help='Số lượng phim rỗng tập tối đa cần chữa lành mỗi lượt (mặc định: 50, 0 để chạy hết).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            default=False,
            help='Chế độ mô phỏng: Chỉ quét và liệt kê danh sách phim rỗng tập mà không ghi vào CSDL.',
        )
        parser.add_argument(
            '--delay',
            type=float,
            default=0.2,
            help='Độ trễ nghỉ giữa các lượt đồng bộ để tránh đơ SQLite và quá tải API (giây, mặc định: 0.2s).',
        )
        parser.add_argument(
            '--slug',
            type=str,
            default=None,
            help='Chỉ định sửa riêng 1 phim cụ thể theo slug.',
        )

    def handle(self, *args, **options):
        dry_run: bool = options['dry_run']
        limit: int = options['limit']
        delay: float = max(0.05, float(options['delay']))
        specific_slug: Optional[str] = (options.get('slug') or '').strip() or None

        start_time = time.time()

        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))
        self.stdout.write(self.style.MIGRATE_HEADING(" LỆNH CHỮA LÀNH PHIM RỖNG TẬP (REPAIR EMPTY EPISODES)"))
        if dry_run:
            self.stdout.write(self.style.WARNING(" [CHẾ ĐỘ MÔ PHỎNG --dry-run]: KHÔNG có dữ liệu nào bị thay đổi."))
        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))

        # 1. Truy vấn các phim có sync_status='OK' nhưng thực tế có 0 tập phim
        base_qs = (
            Movie.objects
            .annotate(
                db_ep_count=Count('episode', filter=Q(episode__is_active=True))
            )
            .filter(db_ep_count=0)
            .exclude(slug__isnull=True)
            .exclude(slug='')
        )

        if specific_slug:
            candidates_qs = base_qs.filter(slug=specific_slug)
        else:
            candidates_qs = base_qs.filter(sync_status__in=['OK', 'PENDING', 'INCOMPLETE', 'FAILED']).order_by('-views', '-createdAt')

        total_candidates = candidates_qs.count()
        self.stdout.write(f"\n[1] Tìm thấy {total_candidates:,} phim rỗng tập (0 tập khả dụng) có sync_status in ('OK', 'PENDING', 'INCOMPLETE', 'FAILED').")

        if total_candidates == 0:
            self.stdout.write(self.style.SUCCESS("  ✓ Tuyệt vời! Hệ thống không có phim nào bị rỗng tập cần chữa lành."))
            return

        # Giới hạn số lượng xử lý
        if limit > 0:
            movies_to_process = list(candidates_qs[:limit])
            self.stdout.write(f"  • Giới hạn xử lý trong lượt này: {len(movies_to_process)}/{total_candidates:,} phim.")
        else:
            movies_to_process = list(candidates_qs)
            self.stdout.write(f"  • Chế độ toàn phần: Xử lý toàn bộ {len(movies_to_process):,} phim.")

        # 2. Xử lý chế độ DRY-RUN
        if dry_run:
            self.stdout.write("\n[2] DANH SÁCH PHIM SẼ ĐƯỢC CHỮA LÀNH (DRY-RUN):")
            for idx, m in enumerate(movies_to_process, start=1):
                m_type = "Phim Lẻ" if getattr(m, 'isMovie', True) else "Phim Bộ"
                self.stdout.write(
                    f"  {idx:3d}. [{m_type}] {m.name} (slug: {m.slug}) - target: {getattr(m, 'episode_total', 'N/A')}"
                )
            self.stdout.write(self.style.WARNING(
                f"\n[MÔ PHỎNG HOÀN TẤT] Tìm thấy {len(movies_to_process)} phim rỗng tập. Hãy chạy lại mà không có --dry-run để chữa lành thực tế."
            ))
            return

        # 3. THỰC HIỆN CHỮA LÀNH
        self.stdout.write("\n[2] BẮT ĐẦU CHỮA LÀNH HÀNG LOẠT QUA KKPHIM SYNC SERVICE...")
        healed_count = 0
        still_empty_count = 0
        failed_count = 0
        synced_slugs: List[str] = []

        for idx, m in enumerate(movies_to_process, start=1):
            slug = m.slug
            try:
                close_old_connections()
                # Thực hiện đồng bộ với retry an toàn tránh khóa SQLite
                raw_res = run_with_sqlite_retry(sync_movie_detail, slug)
                sync_res = interpret_sync_result(raw_res)

                # Kiểm tra lại số lượng tập thực tế sau khi sync
                new_ep_count = Episode.objects.filter(movie=m, is_active=True).count()
                synced_slugs.append(slug)

                if new_ep_count > 0:
                    healed_count += 1
                    self.stdout.write(self.style.SUCCESS(
                        f"  [{idx}/{len(movies_to_process)}] [VÁ THÀNH CÔNG] {slug}: Đã nạp {new_ep_count} tập phim."
                    ))
                elif sync_res.get('ok'):
                    still_empty_count += 1
                    self.stdout.write(self.style.WARNING(
                        f"  [{idx}/{len(movies_to_process)}] [NGUỒN CHƯA CÓ TẬP] {slug}: Nguồn KKPhim chưa phát hành tập nào."
                    ))
                else:
                    failed_count += 1
                    err_msg = sync_res.get('error') or 'Lỗi đồng bộ'
                    self.stdout.write(self.style.ERROR(
                        f"  [{idx}/{len(movies_to_process)}] [LỖI ĐỒNG BỘ] {slug}: {err_msg}"
                    ))
            except Exception as e:
                failed_count += 1
                logger.exception("Error repairing empty episodes for %s: %s", slug, e)
                self.stdout.write(self.style.ERROR(
                    f"  [{idx}/{len(movies_to_process)}] [EXCEPTION] {slug}: {e}"
                ))
            finally:
                close_old_connections()
                if delay > 0:
                    time.sleep(delay)

        # 4. INVALIDATE CACHES
        if synced_slugs:
            try:
                invalidate_caches_safely(synced_slugs, tag='repair_empty_episodes')
            except Exception as exc:
                logger.debug("Failed to invalidate caches: %s", exc)

        # 5. BÁO CÁO TỔNG KẾT
        elapsed = time.time() - start_time
        self.stdout.write("\n" + "=" * 80)
        self.stdout.write(self.style.MIGRATE_HEADING(" BÁO CÁO TỔNG KẾT CHỮA LÀNH PHIM RỖNG TẬP"))
        self.stdout.write("=" * 80)
        self.stdout.write(f"  • Tổng phim đã xử lý: {len(movies_to_process):,}")
        self.stdout.write(f"  • Vá thành công (>0 tập): {healed_count:,}")
        self.stdout.write(f"  • Nguồn chưa có tập: {still_empty_count:,}")
        self.stdout.write(f"  • Lỗi kết nối/sync: {failed_count:,}")
        self.stdout.write(f"  • Thời gian thực thi: {elapsed:.2f} giây")
        self.stdout.write(self.style.SUCCESS("✓ Hoàn tất phiên chữa lành an toàn."))
