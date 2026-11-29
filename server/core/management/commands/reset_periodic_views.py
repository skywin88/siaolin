import logging
from zoneinfo import ZoneInfo
from django.core.management.base import BaseCommand
from django.utils import timezone
from core.models import Movie

logger = logging.getLogger('core.analytics')
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class Command(BaseCommand):
    help = 'Tự động reset bảng xếp hạng lượt xem định kỳ (view_day, view_week, view_month).'

    def add_arguments(self, parser):
        parser.add_argument('--force-day', action='store_true', help='Bắt buộc reset view_day ngay lập tức.')
        parser.add_argument('--force-week', action='store_true', help='Bắt buộc reset view_week ngay lập tức.')
        parser.add_argument('--force-month', action='store_true', help='Bắt buộc reset view_month ngay lập tức.')
        parser.add_argument('--force-all', action='store_true', help='Bắt buộc reset toàn bộ định kỳ.')

    def handle(self, *args, **options):
        now = timezone.now().astimezone(VN_TZ)
        is_midnight = now.hour == 0 or options.get('force_all') or options.get('force_day')
        is_monday = now.weekday() == 0 or options.get('force_all') or options.get('force_week')
        is_month_start = now.day == 1 or options.get('force_all') or options.get('force_month')

        # 1. Reset Ngày (00:00 hàng ngày)
        if is_midnight:
            day_updated = Movie.objects.filter(view_day__gt=0).update(view_day=0)
            self.stdout.write(self.style.SUCCESS(f"[00:00 Daily Reset] Đã reset view_day = 0 cho {day_updated} phim."))

        # 2. Reset Tuần (00:00 Thứ Hai)
        if is_monday:
            week_updated = Movie.objects.filter(view_week__gt=0).update(view_week=0)
            self.stdout.write(self.style.SUCCESS(f"[Monday Weekly Reset] Đã reset view_week = 0 cho {week_updated} phim."))

        # 3. Reset Tháng (00:00 Ngày 1 đầu tháng)
        if is_month_start:
            month_updated = Movie.objects.filter(view_month__gt=0).update(view_month=0)
            self.stdout.write(self.style.SUCCESS(f"[1st Monthly Reset] Đã reset view_month = 0 cho {month_updated} phim."))

        self.stdout.write(self.style.SUCCESS("Hoàn tất tác vụ reset_periodic_views."))
