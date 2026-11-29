# -*- coding: utf-8 -*-
import time
from django.core.management.base import BaseCommand
from core.models import Movie, HeroBannerItem
from core.services.tmdb_media import TMDBMediaEnricher
from core.views.hero_banner_views import _invalidate_hero_and_bump_version


class Command(BaseCommand):
    help = 'Làm giàu ảnh Textless 1080p và Title Logo PNG từ PhimApi / KKPhim và TMDB'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=200, help='Giới hạn số lượng phim cần xử lý')
        parser.add_argument('--only-hero', action='store_true', help='Chỉ xử lý các phim Hero Banner và Top thịnh hành')
        parser.add_argument('--force', action='store_true', help='Ép buộc làm giàu lại ngay cả khi đã có ảnh')
        parser.add_argument('--all', action='store_true', help='Xử lý toàn bộ kho phim')

    def handle(self, *args, **options):
        limit = options['limit']
        only_hero = options['only_hero']
        force = options['force']
        process_all = options['all']

        enricher = TMDBMediaEnricher()
        self.stdout.write(self.style.NOTICE(f"=== BẮT ĐẦU PIPELINE LÀM GIÀU ẢNH HERO (Limit: {limit}, Only-Hero: {only_hero}, Force: {force}) ==="))

        if only_hero:
            # Lấy các phim trong HeroBannerItem + Top phim xem nhiều nhất
            hero_movie_ids = list(HeroBannerItem.objects.filter(movie__isnull=False).values_list('movie_id', flat=True))
            top_movie_ids = list(Movie.objects.filter(is_published=True).order_by('-view_total')[:limit].values_list('_id', flat=True))
            target_ids = list(dict.fromkeys(hero_movie_ids + top_movie_ids))[:limit]
            movies_qs = Movie.objects.filter(_id__in=target_ids)
        elif process_all:
            movies_qs = Movie.objects.filter(is_published=True).order_by('-createdAt')[:limit]
        else:
            movies_qs = Movie.objects.filter(is_published=True).order_by('-view_total')[:limit]

        total = movies_qs.count()
        self.stdout.write(f"Tìm thấy {total} phim mục tiêu cần kiểm tra làm giàu.")

        success_count = 0
        skipped_count = 0
        error_count = 0

        for i, movie in enumerate(movies_qs, 1):
            try:
                res = enricher.enrich_movie(movie, force=force)
                status = res.get('status')
                if status == 'success':
                    success_count += 1
                    has_hero = bool(res.get('hero_backdrop_url'))
                    has_logo = bool(res.get('title_logo_url'))
                    dim = f"{res.get('width', 0)}x{res.get('height', 0)}"
                    self.stdout.write(self.style.SUCCESS(
                        f"[{i}/{total}] OK: {movie.name} ({movie.slug}) -> Backdrop {dim} (Hero: {has_hero}, Logo: {has_logo})"
                    ))
                elif status == 'skipped':
                    skipped_count += 1
                    self.stdout.write(f"[{i}/{total}] SKIP: {movie.name} (Đã có ảnh)")
                else:
                    self.stdout.write(self.style.WARNING(f"[{i}/{total}] NO-DATA: {movie.name}"))
            except Exception as e:
                error_count += 1
                self.stdout.write(self.style.ERROR(f"[{i}/{total}] ERROR {movie.slug}: {e}"))

            # Tôn trọng rate limit nhẹ nhàng giữa các request
            time.sleep(0.08)

        # Xóa cache Hero và trang chủ
        _invalidate_hero_and_bump_version()

        self.stdout.write(self.style.SUCCESS(
            f"\n=== HOÀN TẤT PIPELINE: {success_count} thành công, {skipped_count} bỏ qua, {error_count} lỗi. Đã làm mới cache trang chủ! ==="
        ))
