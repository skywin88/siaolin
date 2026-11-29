import time
from datetime import datetime
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Tiến trình tự động cập nhật phim và tập mới liên tục từ KKPhim (Auto-Sync Daemon)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval',
            type=int,
            default=30,
            help='Khoảng thời gian nghỉ giữa mỗi lần quét (tính bằng phút, mặc định 30 phút)',
        )
        parser.add_argument(
            '--pages',
            type=int,
            default=2,
            help='Số trang phim mới cập nhật cần quét mỗi lần (mặc định 2 trang = 48 phim)',
        )
        parser.add_argument(
            '--once',
            action='store_true',
            help='Chỉ chạy 1 chu kỳ duy nhất rồi thoát (phù hợp cron/test)',
        )

    def handle(self, *args, **options):
        interval_minutes = max(1, int(options.get('interval') or 30))
        pages = max(1, min(10, int(options.get('pages') or 2)))
        run_once = bool(options.get('once', False))
        interval_seconds = interval_minutes * 60

        self.stdout.write(self.style.SUCCESS(
            f"=== KHỞI ĐỘNG AUTO-SYNC KKPHIM (PHIMAPI.COM) ===\n"
            f"- Chu kỳ quét: Mỗi {interval_minutes} phút/lần\n"
            f"- Số trang mỗi lần quét: {pages} trang (khoảng {pages * 24} phim mới nhất)\n"
            f"- Nhấn Ctrl + C để dừng tiến trình.\n"
        ))

        while True:
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.stdout.write(self.style.WARNING(f"[{now_str}] Đang kiểm tra phim và tập mới từ KKPhim..."))

            try:
                from core.services.kkphim_sync_service import run_auto_sync_cycle
                stats = run_auto_sync_cycle(pages=pages)
                try:
                    from core.views.admin_suite_views import _invalidate_movie_cache, _invalidate_taxonomy_cache
                    _invalidate_movie_cache()
                    _invalidate_taxonomy_cache()
                except Exception:
                    pass

                created = int(stats.get('created_count', stats.get('created', 0)) or 0)
                updated = int(stats.get('updated_count', stats.get('updated', 0)) or 0)
                episodes = int(stats.get('episodes_count', stats.get('episodes', 0)) or 0)

                self.stdout.write(self.style.SUCCESS(
                    f"[{now_str}] Đồng bộ hoàn tất: "
                    f"+{created} phim mới | {updated} phim cập nhật tập mới | Tổng {episodes} tập phát."
                ))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"[{now_str}] Lỗi khi đồng bộ: {e}"))

            if run_once:
                break

            self.stdout.write(self.style.NOTICE(f"Nghỉ {interval_minutes} phút trước lần quét tiếp theo...\n"))
            try:
                time.sleep(interval_seconds)
            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING("\nĐã dừng tiến trình Auto-Sync KKPhim."))
                break
