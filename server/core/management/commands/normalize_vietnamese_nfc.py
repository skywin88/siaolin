import re
import unicodedata

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import (
    HeroBannerItem,
    HERO_BANNER_NFC_TEXT_FIELDS,
    Movie,
    MOVIE_NFC_TEXT_FIELDS,
    normalize_vietnamese_nfc,
    remove_accents,
)

BATCH_SIZE = 200


def _compute_movie_search_fields(movie: Movie) -> tuple[str, str]:
    base_name = movie.origin_name or movie.name or ''
    clean_name = remove_accents(base_name).lower().strip()
    clean_name = re.sub(r'[^a-z0-9]+', '_', clean_name).strip('_')
    normalized_key = f"{clean_name}_{movie.release_year or movie.year or 0}"
    unaccent_name = remove_accents(movie.name or '')
    search_text = normalize_vietnamese_nfc(
        f"{movie.name or ''} {unaccent_name} {movie.origin_name or ''} {movie.director or ''} {movie.genres or ''}".strip().lower()
    )
    return normalized_key, search_text


def _iter_pk_chunks(model_cls, text_fields, extra_only=(), batch_size: int = BATCH_SIZE):
    """
    Iterate rows in primary-key (`_id`) slices of `batch_size` IDs using keyset pagination.
    Guarantees O(batch_size) RAM and compatibility with PgBouncer DISABLE_SERVER_SIDE_CURSORS=True.
    """
    last_pk = None
    only_fields = ('_id', *text_fields, *extra_only)
    while True:
        pk_qs = model_cls.objects.all()
        if last_pk is not None:
            pk_qs = pk_qs.filter(_id__gt=last_pk)
        chunk_pks = list(pk_qs.order_by('_id').values_list('_id', flat=True)[:batch_size])
        if not chunk_pks:
            break
        last_pk = chunk_pks[-1]
        rows = list(model_cls.objects.filter(_id__in=chunk_pks).only(*only_fields).order_by('_id'))
        yield rows


def _process_model_nfc(
    model_cls,
    text_fields,
    *,
    extra_only=(),
    dry_run: bool = False,
    recompute_movie_search: bool = False,
    batch_size: int = BATCH_SIZE,
) -> tuple[int, int, int]:
    """
    Scan rows in O(batch_size) PK chunks and (when dry_run=False) bulk_update each
    chunk inside its own short `transaction.atomic()` block to avoid long DB locks.
    Returns (total_rows_scanned, changed_rows_count, non_nfc_fields_count).
    """
    total_rows = 0
    changed_rows_count = 0
    non_nfc_fields_count = 0

    update_fields = list(text_fields)
    if recompute_movie_search:
        update_fields = update_fields + ['normalized_key', 'search_text']

    for chunk in _iter_pk_chunks(model_cls, text_fields, extra_only=extra_only, batch_size=batch_size):
        chunk_changed = []
        for obj in chunk:
            total_rows += 1
            row_changed = False
            for field_name in text_fields:
                val = getattr(obj, field_name, None)
                if val and isinstance(val, str) and not unicodedata.is_normalized('NFC', val):
                    setattr(obj, field_name, normalize_vietnamese_nfc(val))
                    row_changed = True
                    non_nfc_fields_count += 1
            if row_changed:
                if recompute_movie_search and not dry_run:
                    norm_key, search_txt = _compute_movie_search_fields(obj)
                    obj.normalized_key = norm_key
                    obj.search_text = search_txt
                chunk_changed.append(obj)
                changed_rows_count += 1

        if not dry_run and chunk_changed:
            with transaction.atomic():
                model_cls.objects.bulk_update(
                    chunk_changed,
                    fields=update_fields,
                    batch_size=batch_size,
                )

    return total_rows, changed_rows_count, non_nfc_fields_count


class Command(BaseCommand):
    help = (
        "Scan and normalize all Vietnamese text fields on Movie and HeroBannerItem "
        "to Unicode NFC form using O(200) PK-sliced per-chunk atomic bulk_update."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Only inspect and report non-NFC rows without modifying the database.',
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get('dry_run', False))
        mode_label = 'DRY-RUN' if dry_run else 'LIVE'
        self.stdout.write(f"[normalize_vietnamese_nfc] Starting scan ({mode_label})...")

        # 1. Stream-scan (and update per 200-ID chunk if LIVE)
        total_movies, changed_movies_count, movie_non_nfc_fields = _process_model_nfc(
            Movie,
            MOVIE_NFC_TEXT_FIELDS,
            extra_only=('year', 'release_year', 'normalized_key', 'search_text'),
            dry_run=dry_run,
            recompute_movie_search=True,
            batch_size=BATCH_SIZE,
        )
        total_banners, changed_banners_count, banner_non_nfc_fields = _process_model_nfc(
            HeroBannerItem,
            HERO_BANNER_NFC_TEXT_FIELDS,
            dry_run=dry_run,
            recompute_movie_search=False,
            batch_size=BATCH_SIZE,
        )

        self.stdout.write(
            f"[BEFORE] Movies scanned: {total_movies} | non-NFC Movie rows: {changed_movies_count} "
            f"(non-NFC fields: {movie_non_nfc_fields})"
        )
        self.stdout.write(
            f"[BEFORE] HeroBannerItems scanned: {total_banners} | non-NFC HeroBannerItem rows: {changed_banners_count} "
            f"(non-NFC fields: {banner_non_nfc_fields})"
        )

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"[DRY-RUN] Would update {changed_movies_count} Movie rows and "
                    f"{changed_banners_count} HeroBannerItem rows. No DB writes executed."
                )
            )
            return

        # 2. Verify AFTER counts from DB using O(200) read-only PK slices
        _, remaining_movies, remaining_movie_fields = _process_model_nfc(
            Movie,
            MOVIE_NFC_TEXT_FIELDS,
            dry_run=True,
            batch_size=BATCH_SIZE,
        )
        _, remaining_banners, remaining_banner_fields = _process_model_nfc(
            HeroBannerItem,
            HERO_BANNER_NFC_TEXT_FIELDS,
            dry_run=True,
            batch_size=BATCH_SIZE,
        )

        self.stdout.write(
            f"[AFTER]  Movies updated: {changed_movies_count} | remaining non-NFC Movie rows: {remaining_movies} "
            f"(non-NFC fields: {remaining_movie_fields})"
        )
        self.stdout.write(
            f"[AFTER]  HeroBannerItems updated: {changed_banners_count} | remaining non-NFC HeroBannerItem rows: {remaining_banners} "
            f"(non-NFC fields: {remaining_banner_fields})"
        )

        if remaining_movies or remaining_banners:
            raise CommandError(
                f"Verification failed: {remaining_movies} Movie rows and "
                f"{remaining_banners} HeroBannerItem rows still contain non-NFC text!"
            )

        self.stdout.write(
            self.style.SUCCESS(
                "[VERIFIED] Zero non-NFC rows remain across Movie and HeroBannerItem."
            )
        )
