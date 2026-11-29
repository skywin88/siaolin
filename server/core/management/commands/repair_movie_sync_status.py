import time
import logging
from typing import Dict, Any, List

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Q
from core.models import Movie, Episode

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Sửa lỗi kẹt đồng bộ cho các phim rỗng tập và dọn dẹp các tập phim ma (ghost episodes)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            default=False,
            help='Kiểm tra trước số liệu và mô phỏng mà không ghi thay đổi vào CSDL.',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=1000,
            help='Kích thước lô xử lý bulk_update / bulk_delete (mặc định: 1000).',
        )

    def handle(self, *args, **options):
        dry_run: bool = options['dry_run']
        batch_size: int = max(50, options['batch_size'])
        start_time = time.time()

        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))
        self.stdout.write(self.style.MIGRATE_HEADING(" LỆNH SỬA LỖI ĐỒNG BỘ PHIM RỖNG TẬP (REPAIR MOVIE SYNC STATUS)"))
        if dry_run:
            self.stdout.write(self.style.WARNING(" [CHẾ ĐỘ MÔ PHỎNG --dry-run]: KHÔNG có dữ liệu nào bị sửa đổi."))
        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))

        # ----------------------------------------------------------------------
        # 1. THỐNG KÊ TRƯỚC KHI THỰC HIỆN (PRE-RUN STATS)
        # ----------------------------------------------------------------------
        total_movies = Movie.objects.count()
        pre_status_counts: Dict[str, int] = {
            row['sync_status']: row['total']
            for row in Movie.objects.values('sync_status').annotate(total=Count('_id'))
        }
        total_episodes = Episode.objects.count()

        # Định nghĩa bộ lọc Episode ma (tất cả các trường URL đều rỗng hoặc null)
        ghost_episode_filter = (
            (Q(hls_url__isnull=True) | Q(hls_url='')) &
            (Q(embed_url__isnull=True) | Q(embed_url='')) &
            (Q(url__isnull=True) | Q(url=''))
        )
        ghost_episodes_qs = Episode.objects.filter(ghost_episode_filter)
        ghost_episodes_count = ghost_episodes_qs.count()

        # Lấy danh sách movie_id có ít nhất 1 tập phim hợp lệ
        valid_episodes_movie_ids = set(
            Episode.objects.exclude(ghost_episode_filter)
            .values_list('movie_id', flat=True)
            .distinct()
        )

        # Các phim có sync_status = 'OK' nhưng thực tế không có tập phim hợp lệ nào
        stuck_ok_movies_qs = (
            Movie.objects.filter(sync_status='OK')
            .exclude(_id__in=valid_episodes_movie_ids)
            .only('_id', 'slug', 'name', 'trailer_url', 'sync_status')
        )
        stuck_ok_count = stuck_ok_movies_qs.count()

        self.stdout.write("\n[1] THỐNG KÊ HIỆN TRẠNG TRƯỚC KHI XỬ LÝ:")
        self.stdout.write(f"  • Tổng số phim (Movies): {total_movies:,}")
        self.stdout.write(f"  • Phân bổ sync_status hiện tại:")
        for st_name, count in sorted(pre_status_counts.items(), key=lambda x: -x[1]):
            self.stdout.write(f"      - {st_name:15}: {count:,}")
        self.stdout.write(f"  • Tổng số tập phim (Episodes): {total_episodes:,}")
        self.stdout.write(f"  • Số tập phim ma (Ghost Episodes): {ghost_episodes_count:,}")
        self.stdout.write(f"  • Số phim 'OK' nhưng có 0 tập phim hợp lệ: {stuck_ok_count:,}")

        # ----------------------------------------------------------------------
        # 2. BƯỚC 1: DỌN DẸP EPISODE MA (GHOST EPISODES)
        # ----------------------------------------------------------------------
        deleted_ghosts = 0
        if ghost_episodes_count > 0:
            self.stdout.write("\n[2] BƯỚC 1: DỌN DẸP CÁC TẬP PHIM MA...")
            if dry_run:
                deleted_ghosts = ghost_episodes_count
                self.stdout.write(self.style.WARNING(f"  [MÔ PHỎNG] Sẽ xóa {ghost_episodes_count:,} tập phim ma."))
            else:
                with transaction.atomic():
                    deleted_ghosts, _ = ghost_episodes_qs.delete()
                self.stdout.write(self.style.SUCCESS(f"  [THÀNH CÔNG] Đã xóa {deleted_ghosts:,} tập phim ma."))
        else:
            self.stdout.write("\n[2] BƯỚC 1: Không phát hiện tập phim ma nào. Bỏ qua.")

        # ----------------------------------------------------------------------
        # 3. BƯỚC 2: QUÉT VÀ CẬP NHẬT TRẠNG THÁI PHIM RỖNG TẬP
        # ----------------------------------------------------------------------
        self.stdout.write("\n[3] BƯỚC 2: QUÉT VÀ CẬP NHẬT TRẠNG THÁI PHIM RỖNG TẬP...")
        trailer_only_count = 0
        pending_count = 0

        if stuck_ok_count > 0:
            movies_to_trailer_only: List[Movie] = []
            movies_to_pending: List[Movie] = []

            for movie in stuck_ok_movies_qs.iterator(chunk_size=batch_size):
                has_trailer = bool((movie.trailer_url or '').strip())
                if has_trailer:
                    movie.sync_status = 'TRAILER_ONLY'
                    movies_to_trailer_only.append(movie)
                else:
                    movie.sync_status = 'PENDING'
                    movies_to_pending.append(movie)

            trailer_only_count = len(movies_to_trailer_only)
            pending_count = len(movies_to_pending)

            if dry_run:
                self.stdout.write(self.style.WARNING(
                    f"  [MÔ PHỎNG] Sẽ cập nhật {trailer_only_count:,} phim có trailer -> 'TRAILER_ONLY'"
                ))
                self.stdout.write(self.style.WARNING(
                    f"  [MÔ PHỎNG] Sẽ cập nhật {pending_count:,} phim không trailer -> 'PENDING'"
                ))
            else:
                total_to_update = trailer_only_count + pending_count
                processed = 0
                all_updates = movies_to_trailer_only + movies_to_pending

                for i in range(0, total_to_update, batch_size):
                    chunk = all_updates[i:i + batch_size]
                    with transaction.atomic():
                        Movie.objects.bulk_update(chunk, fields=['sync_status'], batch_size=batch_size)
                    processed += len(chunk)
                    pct = (processed / total_to_update) * 100
                    self.stdout.write(f"  -> Đã cập nhật {processed:,}/{total_to_update:,} phim ({pct:.1f}%)...")

                self.stdout.write(self.style.SUCCESS(
                    f"  [THÀNH CÔNG] Đã cập nhật hoàn tất:\n"
                    f"      - {trailer_only_count:,} phim -> 'TRAILER_ONLY'\n"
                    f"      - {pending_count:,} phim -> 'PENDING'"
                ))
        else:
            self.stdout.write(self.style.SUCCESS("  [HOÀN TẤT] Không có phim nào bị kẹt trạng thái 'OK' với 0 tập."))

        # ----------------------------------------------------------------------
        # 4. THỐNG KÊ SAU KHI THỰC HIỆN (POST-RUN STATS)
        # ----------------------------------------------------------------------
        elapsed = time.time() - start_time
        self.stdout.write("\n" + "=" * 80)
        self.stdout.write(self.style.MIGRATE_HEADING(" BÁO CÁO TỔNG KẾT SAU KHI THỰC HIỆN"))
        self.stdout.write("=" * 80)

        if dry_run:
            simulated_ok = pre_status_counts.get('OK', 0) - (trailer_only_count + pending_count)
            simulated_to = pre_status_counts.get('TRAILER_ONLY', 0) + trailer_only_count
            simulated_pd = pre_status_counts.get('PENDING', 0) + pending_count
            self.stdout.write("  • Phân bổ sync_status sau mô phỏng:")
            self.stdout.write(f"      - {'OK':15}: {simulated_ok:,} (-{trailer_only_count + pending_count:,})")
            self.stdout.write(f"      - {'TRAILER_ONLY':15}: {simulated_to:,} (+{trailer_only_count:,})")
            self.stdout.write(f"      - {'PENDING':15}: {simulated_pd:,} (+{pending_count:,})")
            self.stdout.write(f"  • Số tập ma dự kiến xóa: {deleted_ghosts:,}")
            self.stdout.write(f"  • Thời gian chạy mô phỏng: {elapsed:.2f} giây")
            self.stdout.write(self.style.WARNING("\nĐể áp dụng thay đổi vào CSDL, hãy chạy lại lệnh mà không có cờ --dry-run."))
        else:
            post_status_counts: Dict[str, int] = {
                row['sync_status']: row['total']
                for row in Movie.objects.values('sync_status').annotate(total=Count('_id'))
            }
            post_episodes = Episode.objects.count()
            self.stdout.write("  • Phân bổ sync_status thực tế sau khi cập nhật:")
            for st_name, count in sorted(post_status_counts.items(), key=lambda x: -x[1]):
                diff = count - pre_status_counts.get(st_name, 0)
                diff_str = f" (+{diff:,})" if diff > 0 else (f" ({diff:,})" if diff < 0 else "")
                self.stdout.write(f"      - {st_name:15}: {count:,}{diff_str}")
            self.stdout.write(f"  • Tổng số tập phim còn lại: {post_episodes:,} (-{deleted_ghosts:,})")
            self.stdout.write(f"  • Thời gian thực thi: {elapsed:.2f} giây")
            self.stdout.write(self.style.SUCCESS("\nĐã khôi phục hoàn chỉnh trạng thái đồng bộ cho toàn bộ hệ thống!"))
