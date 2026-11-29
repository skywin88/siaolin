import logging
import time
from typing import Dict, List

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from core.management.commands._kkphim_cmd_utils import (
    invalidate_caches_safely,
    run_with_sqlite_retry,
)
from core.models import Episode, Movie, resolve_movie_classification
from core.models.movies import _parse_episode_int
from core.services.kkphim_sync_service import (
    strip_html_description,
    valid_kkphim_episodes_q,
)

logger = logging.getLogger('core.crawler')


class Command(BaseCommand):
    help = 'Sửa phân loại (type, isMovie) cho toàn bộ core_movie bằng resolve_movie_classification và lọc sạch HTML trong description'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Chỉ thống kê số bản ghi cần sửa mà không ghi vào cơ sở dữ liệu',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=500,
            help='Kích thước lô bulk_update (mặc định 500)',
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get('dry_run', False))
        batch_size = max(50, min(2000, int(options.get('batch_size') or 500)))
        started_ts = time.monotonic()

        self.stdout.write(self.style.NOTICE(
            f"=== REPAIR MOVIE CLASSIFICATIONS & HTML SANITIZATION ({'DRY-RUN' if dry_run else 'LIVE'}) ==="
        ))

        # 1. Pre-compute actual distinct valid episode counts per movie in a single pass
        ep_counts: Dict = {}
        ep_rows = (
            Episode.objects
            .filter(valid_kkphim_episodes_q())
            .values('movie_id', 'season', 'number')
            .distinct()
        )
        for row in ep_rows.iterator(chunk_size=5000):
            mid = row['movie_id']
            ep_counts[mid] = ep_counts.get(mid, 0) + 1

        scanned = 0
        classification_fixed = 0
        type_fixed = 0
        is_movie_fixed = 0
        descriptions_cleaned = 0
        total_rows_modified = 0
        pending_batch: List[Movie] = []

        def _flush_batch(batch: List[Movie]) -> None:
            if not batch or dry_run:
                return
            run_with_sqlite_retry(
                Movie.objects.bulk_update,
                batch,
                ['type', 'isMovie', 'description'],
                batch_size=batch_size,
            )

        qs = Movie.objects.only(
            '_id',
            'slug',
            'type',
            'isMovie',
            'genres',
            'episode_current',
            'episode_total',
            'episode_total_num',
            'total_episodes',
            'description',
        )

        for movie in qs.iterator(chunk_size=batch_size):
            scanned += 1
            actual_eps = ep_counts.get(movie.pk, 0)
            ep_total_evidence = max(
                _parse_episode_int(movie.episode_total_num),
                _parse_episode_int(movie.total_episodes),
                _parse_episode_int(movie.episode_total),
            )
            raw_type_for_resolve = movie.type
            ep_cur_lower = str(movie.episode_current or '').strip().lower()
            if (
                not bool(movie.isMovie)
                and str(movie.type or '').strip().lower() in ('', 'single', 'movie')
                and 'full' not in ep_cur_lower
            ):
                genres_lower = str(movie.genres or '').lower()
                raw_type_for_resolve = (
                    'hoathinh'
                    if ('hoạt hình' in genres_lower or 'hoat hinh' in genres_lower or 'anime' in genres_lower)
                    else 'series'
                )
            expected_type, expected_is_movie = resolve_movie_classification(
                raw_type_for_resolve,
                movie.episode_current,
                ep_total_evidence,
                actual_eps,
                movie.genres,
            )

            row_changed = False
            class_changed = False
            if movie.type != expected_type:
                movie.type = expected_type
                type_fixed += 1
                class_changed = True
                row_changed = True
            if bool(movie.isMovie) != bool(expected_is_movie):
                movie.isMovie = expected_is_movie
                is_movie_fixed += 1
                class_changed = True
                row_changed = True
            if class_changed:
                classification_fixed += 1

            raw_desc = movie.description or ''
            if raw_desc and ('<' in raw_desc or '&' in raw_desc):
                cleaned_desc = strip_html_description(raw_desc)
                if cleaned_desc != raw_desc:
                    movie.description = cleaned_desc
                    descriptions_cleaned += 1
                    row_changed = True

            if row_changed:
                total_rows_modified += 1
                if not dry_run:
                    pending_batch.append(movie)

        if pending_batch:
            for offset in range(0, len(pending_batch), batch_size):
                _flush_batch(pending_batch[offset:offset + batch_size])
            pending_batch.clear()
        close_old_connections()

        if not dry_run and total_rows_modified > 0:
            invalidate_caches_safely([], tag='repair_movie_classifications')

        elapsed = time.monotonic() - started_ts
        mode_tag = 'DRY-RUN (chưa ghi DB)' if dry_run else 'HOÀN TẤT'
        self.stdout.write(self.style.SUCCESS(
            f"\n=== TỔNG KẾT REPAIR MOVIE CLASSIFICATIONS ({mode_tag}) ===\n"
            f"- Tổng phim đã quét          : {scanned:,}\n"
            f"- Tổng bản ghi cần/đã sửa    : {total_rows_modified:,}\n"
            f"- Phim sửa phân loại         : {classification_fixed:,} (type: {type_fixed:,}, isMovie: {is_movie_fixed:,})\n"
            f"- Mô tả đã lọc sạch HTML     : {descriptions_cleaned:,}\n"
            f"- Thời gian thực thi         : {elapsed:.2f}s"
        ))
