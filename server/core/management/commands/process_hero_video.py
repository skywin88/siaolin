import uuid
from django.core.management.base import BaseCommand, CommandError
from core.models import HeroBannerItem, Movie


class Command(BaseCommand):
    help = 'Xử lý video Hero Banner thủ công cho 1 phim/item cụ thể (Tải yt-dlp -> Crop viền -> Encode MP4 -> R2)'

    def add_arguments(self, parser):
        parser.add_argument('--item-id', type=str, help='UUID của HeroBannerItem')
        parser.add_argument('--movie-id', type=str, help='UUID của Movie')
        parser.add_argument('--slug', type=str, help='Slug của Movie')
        parser.add_argument('--url', type=str, help='URL trailer YouTube ghi đè (nếu muốn thử nghiệm trực tiếp)')
        parser.add_argument('--clip-start', type=int, default=None, help='Giây bắt đầu cắt')
        parser.add_argument('--clip-length', type=int, default=None, help='Độ dài đoạn cắt (10-60 giây)')

    def handle(self, *args, **options):
        item_id_str = options.get('item_id')
        movie_id_str = options.get('movie_id')
        slug_str = options.get('slug')
        custom_url = options.get('url')
        clip_start = options.get('clip_start')
        clip_length = options.get('clip_length')

        banner_item = None

        if item_id_str:
            try:
                banner_item = HeroBannerItem.objects.filter(_id=uuid.UUID(item_id_str)).first()
            except (ValueError, TypeError):
                raise CommandError(f"UUID item_id không hợp lệ: {item_id_str}")
            if not banner_item:
                raise CommandError(f"Không tìm thấy HeroBannerItem với _id={item_id_str}")

        elif movie_id_str or slug_str:
            movie = None
            if movie_id_str:
                try:
                    movie = Movie.objects.filter(_id=uuid.UUID(movie_id_str)).first()
                except (ValueError, TypeError):
                    raise CommandError(f"UUID movie_id không hợp lệ: {movie_id_str}")
            elif slug_str:
                movie = Movie.objects.filter(slug=slug_str.strip()).first()

            if not movie:
                raise CommandError(f"Không tìm thấy phim tương ứng ({movie_id_str or slug_str})")

            # Tìm hoặc tạo HeroBannerItem cho phim này
            banner_item = HeroBannerItem.objects.filter(movie=movie).first()
            if not banner_item:
                self.stdout.write(self.style.NOTICE(f"Tạo mới HeroBannerItem cho phim '{movie.name}'..."))
                banner_item = HeroBannerItem.objects.create(
                    movie=movie,
                    title=movie.name or '',
                    hero_video_source_url=movie.trailer_url or '',
                    is_pinned=True,
                )

        if not banner_item:
            # Nếu không truyền gì, lấy item PENDING đầu tiên hoặc item mới nhất có source_url
            banner_item = HeroBannerItem.objects.filter(hero_video_status='PENDING').first()
            if not banner_item:
                banner_item = HeroBannerItem.objects.exclude(hero_video_source_url="").order_by('-updated_at').first()

        if not banner_item:
            raise CommandError("Vui lòng chỉ định --item-id, --movie-id hoặc --slug, hoặc đảm bảo có ít nhất 1 HeroBannerItem với URL trailer.")

        if custom_url:
            banner_item.hero_video_source_url = custom_url.strip()
        elif not banner_item.hero_video_source_url and banner_item.movie and banner_item.movie.trailer_url:
            banner_item.hero_video_source_url = banner_item.movie.trailer_url

        if clip_start is not None:
            banner_item.hero_video_clip_start = max(0, clip_start)
        if clip_length is not None:
            banner_item.hero_video_clip_length = max(10, min(60, clip_length))

        banner_item.save()

        self.stdout.write(self.style.SUCCESS(
            f"=== BẮT ĐẦU XỬ LÝ HERO VIDEO ===\n"
            f"- Hero Item ID : {banner_item._id}\n"
            f"- Phim          : {banner_item.title or (banner_item.movie.name if banner_item.movie else 'N/A')}\n"
            f"- Source URL    : {banner_item.hero_video_source_url}\n"
            f"- Đoạn cắt      : Giây {banner_item.hero_video_clip_start} -> {banner_item.hero_video_clip_start + banner_item.hero_video_clip_length} ({banner_item.hero_video_clip_length}s)\n"
        ))

        from core.services.hero_video_pipeline import process_hero_video_item
        res = process_hero_video_item(str(banner_item._id))

        if res.get('success'):
            video_url = res.get('video_url') or res.get('hero_video_url') or res.get('desktop_url')
            self.stdout.write(self.style.SUCCESS(
                f"\n=== HOÀN TẤT THÀNH CÔNG ===\n"
                f"- Video URL    : {video_url}\n"
                f"- Thời lượng   : {res.get('duration')}s\n"
                f"- Crop Applied : {res.get('crop_applied', False)} ({res.get('crop_box') or 'Gốc'})\n"
                f"- R2 Uploaded  : {res.get('r2_uploaded', False)}\n"
            ))
        else:
            self.stdout.write(self.style.ERROR(
                f"\n=== THẤT BẠI ===\n"
                f"- Lỗi: {res.get('error')}\n"
            ))
