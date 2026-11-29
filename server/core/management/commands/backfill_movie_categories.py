from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from core.cache_keys import invalidate_movie_caches
from core.models import Movie
from core.services.kkphim_sync_service import (
    build_category_lookup,
    resolve_category_ids_for_movie,
)


class Command(BaseCommand):
    help = 'Backfill Movie.categories M2M links from Movie.genres and Movie.country CSV fields.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--batch-size',
            type=int,
            default=2000,
            help='Number of M2M link rows per bulk_create batch (default: 2000).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Scan movies and report counts without modifying the database.',
        )

    def handle(self, *args, **options):
        batch_size = max(100, min(10000, int(options.get('batch_size') or 2000)))
        dry_run = bool(options.get('dry_run'))

        cat_lookup = build_category_lookup()
        genre_count = len(cat_lookup.get('genre', {}).get('by_slug', {}))
        country_count = len(cat_lookup.get('country', {}).get('by_slug', {}))
        self.stdout.write(
            f"[backfill_movie_categories] Active category keys loaded: genre={genre_count}, country={country_count}"
        )

        through_model = Movie.categories.through
        existing_pairs = set(
            through_model.objects.values_list('movie_id', 'category_id').iterator(chunk_size=5000)
        )

        movies_scanned = 0
        movies_matched = 0
        links_created = 0
        pending_rows = []

        for movie_id, genres_csv, country_csv in Movie.objects.values_list(
            '_id', 'genres', 'country'
        ).iterator(chunk_size=2000):
            movies_scanned += 1
            cat_ids = resolve_category_ids_for_movie(
                genres_csv or '',
                country_csv or '',
                lookup=cat_lookup,
            )
            if cat_ids:
                movies_matched += 1
            for cat_id in cat_ids:
                if (movie_id, cat_id) not in existing_pairs:
                    existing_pairs.add((movie_id, cat_id))
                    links_created += 1
                    if not dry_run:
                        pending_rows.append(
                            through_model(movie_id=movie_id, category_id=cat_id)
                        )
            if not dry_run and len(pending_rows) >= batch_size:
                with transaction.atomic():
                    through_model.objects.bulk_create(pending_rows, ignore_conflicts=True)
                pending_rows.clear()

        if not dry_run and pending_rows:
            with transaction.atomic():
                through_model.objects.bulk_create(pending_rows, ignore_conflicts=True)
            pending_rows.clear()

        if not dry_run and links_created > 0:
            invalidate_movie_caches()

        mode_label = 'DRY-RUN' if dry_run else 'APPLIED'
        self.stdout.write(
            self.style.SUCCESS(
                f"[backfill_movie_categories] {mode_label}: "
                f"movies_scanned={movies_scanned}, movies_matched={movies_matched}, "
                f"links_created={links_created}"
            )
        )
