"""
Management Command: scan_hero_quality
=====================================
Scan movie backdrops with 3-tier image quality gates for Hero Banner eligibility.
"""

import sys
import time
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from core.models import Movie
from core.services.hero_scanner import run_auto_scan_batch
from core.services.image_quality import scan_single_movie_backdrop


class Command(BaseCommand):
    help = "Quét và kiểm định chất lượng ảnh backdrop phim phục vụ Hero Banner (Resolution, Ratio, Sharpness)"

    def add_arguments(self, parser):
        parser.add_argument(
            '--auto-batch',
            type=int,
            default=40,
            help="Số lượng phim quét trong 1 batch (mặc định: 40)",
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help="Bắt buộc quét lại toàn bộ kể cả các phim đã được kiểm định trước đó",
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help="Quét liên tục theo các batch cho đến khi quét sạch toàn bộ phim trong CSDL",
        )
        parser.add_argument(
            '--movie-id',
            type=str,
            default='',
            help="ID của phim cụ thể cần quét ngay lập tức",
        )

    def handle(self, *args, **options):
        single_movie_id = options.get('movie_id', '').strip()
        force = options.get('force', False)
        batch_size = options.get('auto_batch', 40)
        scan_all = options.get('all', False)

        start_time = time.time()

        # 1. Quét đơn phim
        if single_movie_id:
            self.stdout.write(f"Đang kiểm định backdrop cho phim: {single_movie_id}...")
            res = scan_single_movie_backdrop(single_movie_id)
            if res.get('error'):
                self.stderr.write(self.style.ERROR(f"Lỗi: {res['error']}"))
                sys.exit(1)

            eligible_str = self.style.SUCCESS("ĐẠT CHUẨN HERO") if res.get('is_hero_eligible') else self.style.WARNING("KHÔNG ĐẠT")
            self.stdout.write(
                f"Kết quả: {eligible_str} | Phân giải: {res.get('width')}x{res.get('height')} | "
                f"Tỷ lệ: {res.get('aspect_ratio')} | Điểm nét: {res.get('sharpness')}/100"
            )
            self.stdout.write(f"Lý do: {res.get('reason')}")
            return

        # 2. Fast Exit Check (<50ms): Nếu không có phim nào cần quét
        scan_started_at = timezone.now()
        has_backdrop_q = (
            (Q(hero_backdrop_url__isnull=False) & ~Q(hero_backdrop_url=""))
            | (Q(backdrop_url__isnull=False) & ~Q(backdrop_url=""))
        )
        qs = Movie.objects.filter(has_backdrop_q)
        if not force:
            qs = qs.filter(backdrop_checked_at__isnull=True)

        pending_count = qs.count()
        if pending_count == 0:
            elapsed_ms = (time.time() - start_time) * 1000
            self.stdout.write(self.style.SUCCESS(f"Không có phim nào cần quét (hoàn tất trong {elapsed_ms:.1f}ms)."))
            return

        self.stdout.write(f"Bắt đầu quét chất lượng backdrop ({pending_count} phim đang chờ, batch_size={batch_size})...")

        total_scanned = 0
        total_eligible = 0
        total_rejected = 0

        while True:
            result = run_auto_scan_batch(batch_size=batch_size, force=force, started_at=scan_started_at)
            if result.get('is_running'):
                self.stdout.write(self.style.WARNING("Tiến trình quét khác đang chạy. Hủy tác vụ."))
                break

            scanned = result.get('scanned', 0)
            if scanned == 0:
                break

            total_scanned += scanned
            total_eligible += result.get('eligible', 0)
            total_rejected += result.get('rejected', 0)

            self.stdout.write(
                f"Batch hoàn tất: {scanned} phim ({result.get('eligible')} đạt chuẩn, {result.get('rejected')} loại bỏ)."
            )

            if not scan_all:
                break

            # Kiểm tra xem còn phim không (lọc theo scan_started_at khi force=True để diệt vòng lặp vô hạn)
            remaining = Movie.objects.filter(has_backdrop_q)
            if force:
                remaining = remaining.filter(Q(backdrop_checked_at__isnull=True) | Q(backdrop_checked_at__lt=scan_started_at))
            else:
                remaining = remaining.filter(backdrop_checked_at__isnull=True)
            if not remaining.exists():
                break

        elapsed = time.time() - start_time
        self.stdout.write(
            self.style.SUCCESS(
                f"\nTổng kết: Đã quét {total_scanned} phim trong {elapsed:.2f}s "
                f"({total_eligible} đạt chuẩn Hero, {total_rejected} không đạt)."
            )
        )
