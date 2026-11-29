import logging
import signal
import sys
import time
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger('core.hero_worker')


class Command(BaseCommand):
    help = 'Worker tiến trình nền xử lý video Hero Banner (FFmpeg + yt-dlp + Cloudflare R2)'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._stop_requested = False

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval',
            type=int,
            default=10,
            help='Khoảng thời gian nghỉ giữa các đợt quét hàng đợi (giây, mặc định 10s)',
        )
        parser.add_argument(
            '--once',
            action='store_true',
            help='Chỉ chạy 1 vòng quét rồi thoát (dành cho cron hoặc test)',
        )

    def _handle_signal(self, signum, _frame):
        sig_name = 'SIGINT' if signum == signal.SIGINT else 'SIGTERM'
        self.stdout.write(self.style.WARNING(f"\n[SIGNAL {sig_name}] Đang yêu cầu dừng worker an toàn..."))
        self._stop_requested = True

    def _recover_stale_jobs(self):
        """Khôi phục các tác vụ bị kẹt ở trạng thái PROCESSING quá 15 phút (do worker cũ bị kill/crash)."""
        from core.models import HeroBannerItem
        stale_threshold = timezone.now() - timedelta(minutes=15)
        with transaction.atomic():
            stale_items = HeroBannerItem.objects.select_for_update().filter(
                hero_video_status='PROCESSING',
                hero_video_updated_at__lt=stale_threshold,
            )
            count = 0
            for item in stale_items:
                item.hero_video_status = 'PENDING'
                item.hero_video_error = 'Tác vụ trước đó bị timeout/ngắt đột ngột; tự động hoàn lại hàng đợi.'
                item.hero_video_updated_at = timezone.now()
                item.save(update_fields=['hero_video_status', 'hero_video_error', 'hero_video_updated_at'])
                count += 1
            if count > 0:
                self.stdout.write(self.style.NOTICE(f"[Auto-Recovery] Đã khôi phục {count} tác vụ bị kẹt sang PENDING."))

    def _fetch_next_pending_item(self):
        """Lấy tuần tự 1 item PENDING duy nhất (FIFO) và chuyển ngay sang PROCESSING có khóa DB."""
        from core.models import HeroBannerItem
        with transaction.atomic():
            item = HeroBannerItem.objects.select_for_update().filter(
                hero_video_status='PENDING'
            ).order_by('hero_video_updated_at', 'created_at').first()

            if not item:
                return None

            item.hero_video_status = 'PROCESSING'
            item.hero_video_error = ''
            item.hero_video_updated_at = timezone.now()
            item.save(update_fields=['hero_video_status', 'hero_video_error', 'hero_video_updated_at'])
            return str(item._id)

    def handle(self, *args, **options):
        signal.signal(signal.SIGINT, self._handle_signal)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, self._handle_signal)

        interval = max(3, int(options.get('interval') or 10))
        run_once = bool(options.get('once', False))

        self.stdout.write(self.style.SUCCESS(
            f"=== KHỞI ĐỘNG HERO BANNER VIDEO WORKER ===\n"
            f"- Chế độ        : {'Chạy 1 lần (--once)' if run_once else f'Lặp liên tục (chu kỳ {interval}s)'}\n"
            f"- Concurrency   : 1 tác vụ tại 1 thời điểm (Bảo vệ CPU/RAM VPS)\n"
            f"- Nhấn Ctrl+C hoặc gửi SIGTERM để dừng an toàn.\n"
        ))

        # Khôi phục job kẹt ngay khi khởi động
        try:
            self._recover_stale_jobs()
        except Exception as exc:
            logger.warning("Error recovering stale jobs on startup: %s", exc)

        while not self._stop_requested:
            close_old_connections()
            try:
                self._recover_stale_jobs()
                item_id = self._fetch_next_pending_item()

                if item_id:
                    self.stdout.write(self.style.WARNING(f"[{timezone.now().strftime('%H:%M:%S')}] Bắt đầu xử lý Hero Item: {item_id}"))
                    try:
                        from core.services.hero_video_pipeline import process_hero_video_item
                        res = process_hero_video_item(item_id)
                        if res.get('success'):
                            video_url = res.get('video_url') or res.get('hero_video_url') or res.get('desktop_url')
                            self.stdout.write(self.style.SUCCESS(
                                f"  [THÀNH CÔNG] Video URL: {video_url} ({res.get('duration')}s)"
                            ))
                        else:
                            self.stdout.write(self.style.ERROR(
                                f"  [THẤT BẠI] Lỗi: {res.get('error')}"
                            ))
                    except Exception as exc:
                        logger.exception("Worker failed processing item %s: %s", item_id, exc)
                        self.stdout.write(self.style.ERROR(f"  [NGOẠI LỆ] {exc}"))
                else:
                    if run_once:
                        break
                    # Không có job -> ngủ interval giây
                    for _ in range(interval):
                        if self._stop_requested:
                            break
                        time.sleep(1)

            except Exception as loop_exc:
                logger.exception("Worker main loop exception: %s", loop_exc)
                time.sleep(5)
            finally:
                close_old_connections()

            if run_once:
                break

        self.stdout.write(self.style.NOTICE("Hero Banner Video Worker đã dừng an toàn."))
