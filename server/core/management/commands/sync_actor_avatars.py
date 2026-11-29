from django.core.management.base import BaseCommand
from core.services.actor_avatar_sync import sync_actors_batch


class Command(BaseCommand):
    help = 'Đồng bộ ảnh diễn viên thật từ TMDB, nguồn phim, TVMaze và Wikipedia với kiểm tra Zero-Trust SSRF.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--batch',
            type=int,
            default=100,
            help='Số lượng diễn viên xử lý trong mỗi lô (mặc định: 100)',
        )
        parser.add_argument(
            '--workers',
            type=int,
            default=3,
            help='Số luồng xử lý song song (mặc định: 3)',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Quét lại toàn bộ diễn viên kể cả những người đã kiểm tra trước đó',
        )

    def handle(self, *args, **options):
        batch = options.get('batch', 100)
        workers = options.get('workers', 3)
        force = options.get('force', False)

        self.stdout.write(self.style.WARNING(
            f"Bắt đầu đồng bộ ảnh diễn viên (batch={batch}, workers={workers}, force={force})..."
        ))

        result = sync_actors_batch(batch_size=batch, workers=workers, force=force)

        if result.get('is_running'):
            self.stdout.write(self.style.NOTICE(result.get('message', 'Lock active.')))
            return

        self.stdout.write(self.style.SUCCESS(
            f"Hoàn tất đồng bộ ảnh diễn viên:\n"
            f"- Đã xử lý: {result.get('processed', 0)}\n"
            f"- Cập nhật ảnh thật: {result.get('updated', 0)}\n"
            f"- Không tìm thấy ảnh: {result.get('not_found', 0)}\n"
            f"- Lỗi: {result.get('failed', 0)}\n"
            f"- Còn lại chưa quét: {result.get('remaining', 0)}"
        ))
