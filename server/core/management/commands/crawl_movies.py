from django.core.management.base import BaseCommand
from core.models import SystemSetting
from core.services.crawler_service import ZeroCostMovieCrawler
from core.services.kkphim_sync_service import is_valid_slug, sync_movie_detail


class Command(BaseCommand):
    help = 'Cào phim tự động từ KKPhim / PhimAPI vào website qua unified kkphim_sync_service'

    def add_arguments(self, parser):
        parser.add_argument('--slug', type=str, help='Slug hoặc đường dẫn phim cụ thể từ KKPhim (VD: tay-du-ky, dao-hai-tac)')
        parser.add_argument('--all', action='store_true', help='Cào toàn bộ kho phim KKPhim từ trang bắt đầu đến trang cuối cùng')
        parser.add_argument('--from-page', type=int, default=None, help='Trang bắt đầu cào (Mặc định: 1 hoặc từ checkpoint)')
        parser.add_argument('--to-page', type=int, default=None, help='Trang kết thúc cào')
        parser.add_argument('--pages', type=int, default=None, help='Số trang muốn cào (Mỗi trang có 24 phim)')
        parser.add_argument('--resume', action='store_true', help='Tiếp tục cào từ checkpoint gần nhất đã lưu')
        parser.add_argument('--category', type=str, default='all', choices=['all', 'phimapi', 'phim-le', 'phim-bo', 'hoat-hinh', 'tv-shows'], help='Danh mục cào')

    def handle(self, *args, **options):
        slug = options.get('slug')
        crawl_all = options.get('all', False)
        from_page = options.get('from_page')
        to_page = options.get('to_page')
        pages = options.get('pages')
        resume = options.get('resume', False)
        category = options.get('category', 'all')

        crawler = ZeroCostMovieCrawler(source=category)

        # 1. Cào 1 phim cụ thể qua unified kkphim_sync_service.sync_movie_detail
        if slug:
            clean_slug = slug.strip().rstrip('/').split('/')[-1].split('?')[0].lower()
            if not is_valid_slug(clean_slug):
                self.stdout.write(self.style.ERROR(f"Slug không hợp lệ: {slug!r}"))
                return

            self.stdout.write(self.style.WARNING(f"Đang đồng bộ phim từ KKPhim với slug: '{clean_slug}'..."))
            try:
                res = sync_movie_detail(clean_slug)
                if not res.success:
                    self.stdout.write(self.style.ERROR(f"Đồng bộ thất bại cho '{clean_slug}': {res.error}"))
                    return
                try:
                    from core.views.admin_suite_views import _invalidate_movie_cache, _invalidate_taxonomy_cache
                    _invalidate_movie_cache(slug=res.slug)
                    _invalidate_taxonomy_cache()
                except Exception:
                    pass
                status_str = "Thêm mới" if res.created else "Cập nhật"
                self.stdout.write(self.style.SUCCESS(
                    f"Thành công! {status_str} phim '{res.slug}' với {res.episodes_synced} tập phát (status={res.sync_status})."
                ))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"Lỗi: {e}"))
            return

        # 2. Xử lý checkpoint / Resume
        if resume and from_page is None:
            last_cp = SystemSetting.objects.filter(key='crawl_checkpoint_kkphim').first()
            if last_cp and last_cp.value and str(last_cp.value).isdigit():
                from_page = int(last_cp.value) + 1
                self.stdout.write(self.style.NOTICE(f"Tìm thấy checkpoint: Tiếp tục cào từ trang {from_page}..."))

        if from_page is None:
            from_page = 1

        total_pages = crawler.get_kkphim_total_pages(category)

        if crawl_all:
            if to_page is None:
                to_page = total_pages
        elif to_page is None:
            num_pages = pages if pages is not None else 1
            to_page = min(total_pages, from_page + num_pages - 1)

        self.stdout.write(self.style.WARNING(
            f"Bắt đầu cào kho phim KKPhim:\n"
            f"- Danh mục: '{category}'\n"
            f"- Khoảng trang: {from_page} -> {to_page} (Tổng {to_page - from_page + 1} trang, Kho có {total_pages} trang)\n"
            f"- Checkpoint tự động: Ghi nhận từng trang vào CrawlLog & SystemSetting (Ctrl+C để dừng an toàn)"
        ))

        def on_page_done(p, total_p, c, u, ep):
            self.stdout.write(f"  [Trang {p}/{total_p}] +{c} mới | ~{u} cập nhật | {ep} tập")

        stats = crawler.crawl_kkphim_range(
            from_page=from_page,
            to_page=to_page,
            category=category,
            page_callback=on_page_done
        )

        try:
            from core.views.admin_suite_views import _invalidate_movie_cache, _invalidate_taxonomy_cache
            _invalidate_movie_cache()
            _invalidate_taxonomy_cache()
        except Exception:
            pass

        status_text = "Hoàn tất!" if stats.get('status') == 'success' else f"Trạng thái: {stats.get('status')}"
        self.stdout.write(self.style.SUCCESS(
            f"{status_text}\n"
            f"- Trang đã cào: {stats.get('from_page', from_page)} -> {stats.get('last_page', to_page)}\n"
            f"- Tạo mới: {stats.get('created', 0)} phim\n"
            f"- Cập nhật: {stats.get('updated', 0)} phim\n"
            f"- Tổng số tập: {stats.get('episodes', 0)} tập\n"
            f"- Trang lỗi: {len(stats.get('failed_pages', []))}\n"
            f"- Lỗi: {len(stats.get('errors', []))}"
        ))
        if stats.get('status') == 'interrupted':
            self.stdout.write(self.style.NOTICE(
                f"Gợi ý: Chạy lệnh với cờ --resume hoặc --from-page {stats.get('last_page', from_page) + 1} để tiếp tục cào."
            ))
