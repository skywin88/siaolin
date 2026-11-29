import json
from typing import Any, Dict

from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from core.models import CrawlCheckpoint, Episode, Movie


class Command(BaseCommand):
    help = 'Kiểm tra trạng thái & tiến độ cào kho phim KKPhim và bù tập'

    def add_arguments(self, parser):
        parser.add_argument(
            '--json',
            action='store_true',
            help='Xuất kết quả dưới định dạng JSON cho giám sát tự động',
        )

    def handle(self, *args, **options):
        as_json: bool = options.get('json', False)

        total_movies = Movie.objects.count()
        movies_with_eps = (
            Movie.objects
            .annotate(active_eps=Count('episode', filter=Q(episode__is_active=True)))
            .filter(active_eps__gt=0)
            .count()
        )
        empty_movies = (
            Movie.objects
            .annotate(active_eps=Count('episode', filter=Q(episode__is_active=True)))
            .filter(active_eps=0)
            .count()
        )
        total_episodes = Episode.objects.filter(is_active=True).count()
        completion_pct = round((movies_with_eps / total_movies * 100), 2) if total_movies > 0 else 0.0

        # CrawlCheckpoint
        checkpoints_qs = CrawlCheckpoint.objects.all().order_by('-updated_at')
        checkpoints_list = []
        for cp in checkpoints_qs:
            checkpoints_list.append({
                'job_name': cp.job_name,
                'current_page': cp.current_page,
                'total_pages': cp.total_pages,
                'last_slug': cp.last_slug,
                'status': getattr(cp, 'status', 'unknown'),
                'updated_at': cp.updated_at.isoformat() if hasattr(cp, 'updated_at') and cp.updated_at else None,
            })

        # Breakdown theo sync_status
        status_rows = Movie.objects.values('sync_status').annotate(total=Count('_id')).order_by('-total')
        status_map: Dict[str, int] = {str(r.get('sync_status') or 'UNKNOWN'): r['total'] for r in status_rows}

        primary_cp = checkpoints_list[0] if checkpoints_list else None
        current_page = primary_cp['current_page'] if primary_cp else 0
        total_pages = primary_cp['total_pages'] if primary_cp else 1278

        payload: Dict[str, Any] = {
            'total_movies': total_movies,
            'movies_with_episodes': movies_with_eps,
            'empty_movies_count': empty_movies,
            'total_episodes': total_episodes,
            'completion_percentage': completion_pct,
            'current_crawling_page': current_page,
            'total_pages': total_pages,
            'latest_checkpoint': primary_cp,
            'checkpoints': checkpoints_list,
            'sync_status_breakdown': status_map,
        }

        if as_json:
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))
        self.stdout.write(self.style.MIGRATE_HEADING(" BÁO CÁO TIẾN ĐỘ CÀO & ĐỒNG BỘ KKPHIM (L9 MONITOR)"))
        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))
        self.stdout.write(f"• Tổng số phim trong CSDL        : {total_movies:,} phim")
        self.stdout.write(self.style.SUCCESS(f"• Phim ĐÃ CÓ TẬP (Khả dụng)      : {movies_with_eps:,} phim ({completion_pct}%)"))
        self.stdout.write(self.style.WARNING(f"• Phim RỖNG (0 tập cần bù)       : {empty_movies:,} phim"))
        self.stdout.write(self.style.SUCCESS(f"• Tổng số tập phim đã nạp        : {total_episodes:,} tập"))
        self.stdout.write("")

        self.stdout.write(self.style.MIGRATE_LABEL("[1] PHÂN BỔ THEO SYNC_STATUS:"))
        for st_name, cnt in status_map.items():
            self.stdout.write(f"  - {st_name:<16}: {cnt:,} phim")

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_LABEL("[2] TIẾN ĐỘ CRAWL CHECKPOINT:"))
        if not checkpoints_list:
            self.stdout.write("  (Chưa có checkpoint nào được lưu)")
        else:
            for cp in checkpoints_list:
                status_color = self.style.SUCCESS if cp['status'] == 'completed' else self.style.WARNING
                self.stdout.write(
                    f"  - [{cp['job_name']}] Trang: {cp['current_page']:,}/{cp['total_pages']:,} | "
                    f"Last: {cp['last_slug']} | Status: {status_color(cp['status'])} | Updated: {cp['updated_at']}"
                )

        self.stdout.write(self.style.MIGRATE_HEADING("=" * 80))
