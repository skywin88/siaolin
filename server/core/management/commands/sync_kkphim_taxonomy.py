from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify
import requests
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

from core.cache_keys import invalidate_taxonomy_caches
from core.models.taxonomy import Category
from core.models import ServerNode

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        'Sync movie taxonomy (categories/genres and optionally countries) from KKPhim API '
        '(https://phimapi.com/the-loai) into the Category model.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--base-url',
            type=str,
            default='',
            help='Override KKPhim API base URL (default: active ServerNode or https://phimapi.com).',
        )
        parser.add_argument(
            '--sync-countries',
            action='store_true',
            help='Also sync countries from KKPhim /quoc-gia endpoint.',
        )
        parser.add_argument(
            '--reset-order',
            action='store_true',
            help='Overwrite existing category orders with the source API order.',
        )
        parser.add_argument(
            '--deactivate-missing',
            action='store_true',
            help='Deactivate categories in DB that are not present in the KKPhim source.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simulate sync without making any changes to the database.',
        )

    def _resolve_base_url(self, override_url: str = '') -> str:
        if override_url:
            clean = override_url.strip().rstrip('/')
            if clean.startswith(('http://', 'https://')):
                return clean

        try:
            node = (
                ServerNode.objects.filter(is_active=True)
                .filter(base_url__icontains='phimapi')
                .order_by('priority')
                .first()
            )
            if node and node.base_url:
                raw = node.base_url.strip().rstrip('/')
                if raw.startswith(('http://', 'https://')):
                    return raw
        except Exception:
            pass
        return 'https://phimapi.com'

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=3,
            connect=3,
            read=3,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({'GET'}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount('https://', adapter)
        session.mount('http://', adapter)
        session.headers.update({
            'User-Agent': 'MeoPhim-TaxonomySync/1.0 (+https://meophim.vip)',
            'Accept': 'application/json',
        })
        return session

    def _fetch_items_from_urls(self, session: requests.Session, candidate_urls: list[str]) -> list[dict[str, str]]:
        for url in candidate_urls:
            try:
                self.stdout.write(f"Fetching taxonomy from: {url}")
                resp = session.get(url, timeout=12)
                if resp.status_code != 200:
                    self.stderr.write(f"Warning: HTTP {resp.status_code} for {url}")
                    continue
                payload = resp.json()
                items = self._parse_items(payload)
                if items:
                    self.stdout.write(f"Successfully retrieved {len(items)} items from {url}")
                    return items
            except Exception as exc:
                self.stderr.write(f"Error fetching from {url}: {exc}")
        return []

    def _parse_items(self, payload: Any) -> list[dict[str, str]]:
        raw_items = None
        if isinstance(payload, list):
            raw_items = payload
        elif isinstance(payload, dict):
            data_block = payload.get('data')
            if isinstance(data_block, dict) and isinstance(data_block.get('items'), list):
                raw_items = data_block.get('items')
            elif isinstance(payload.get('items'), list):
                raw_items = payload.get('items')
            elif isinstance(data_block, list):
                raw_items = data_block

        if not isinstance(raw_items, list):
            return []

        parsed: list[dict[str, str]] = []
        seen_slugs = set()
        for row in raw_items:
            if not isinstance(row, dict):
                continue
            name = str(row.get('name') or '').strip()
            raw_slug = str(row.get('slug') or '').strip()
            slug = raw_slug or slugify(name.replace('đ', 'd').replace('Đ', 'D'))
            if not name or not slug or slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            parsed.append({'name': name[:150], 'slug': slug[:200]})
        return parsed

    def handle(self, *args, **options):
        dry_run = bool(options.get('dry_run'))
        reset_order = bool(options.get('reset_order'))
        deactivate_missing = bool(options.get('deactivate_missing'))
        sync_countries = bool(options.get('sync_countries'))
        base_url = self._resolve_base_url(options.get('base_url') or '')

        self.stdout.write(
            self.style.NOTICE(
                f"[sync_kkphim_taxonomy] Starting sync using base URL: {base_url} (dry_run={dry_run})"
            )
        )

        session = self._build_session()

        # Build candidate URLs for genres/categories
        genre_urls = [
            f"{base_url}/the-loai",
            f"{base_url}/v1/api/the-loai",
        ]
        if base_url != 'https://phimapi.com':
            genre_urls.extend(['https://phimapi.com/the-loai', 'https://phimapi.com/v1/api/the-loai'])

        genre_items = self._fetch_items_from_urls(session, genre_urls)
        if not genre_items:
            self.stderr.write(self.style.ERROR("[sync_kkphim_taxonomy] Failed to fetch any genre categories!"))
            return

        synced_genre_slugs: list[str] = []
        created_genres = 0
        updated_genres = 0

        existing_genres = {c.slug: c for c in Category.objects.filter(kind='genre')}

        for idx, item in enumerate(genre_items, start=1):
            name = item['name']
            slug = item['slug']
            synced_genre_slugs.append(slug)

            existing = existing_genres.get(slug)
            if dry_run:
                action = "UPDATE" if existing else "CREATE"
                self.stdout.write(f"  [DRY-RUN] {action} genre: {name} ({slug}) -> order={idx}")
                if existing:
                    updated_genres += 1
                else:
                    created_genres += 1
                continue

            if existing is not None:
                changed_fields = []
                if existing.name != name:
                    existing.name = name
                    changed_fields.append('name')
                if not existing.is_active:
                    existing.is_active = True
                    changed_fields.append('is_active')
                if not existing.show_on_home:
                    existing.show_on_home = True
                    changed_fields.append('show_on_home')
                if reset_order:
                    if existing.order != idx:
                        existing.order = idx
                        changed_fields.append('order')
                elif existing.order == 0:
                    existing.order = idx
                    changed_fields.append('order')

                if changed_fields:
                    existing.save(update_fields=changed_fields)
                    updated_genres += 1
                    self.stdout.write(f"  ~ Updated genre: {name} ({slug}) -> fields={changed_fields}")
                else:
                    self.stdout.write(f"  = Genre already up-to-date: {name} ({slug})")
            else:
                cat_obj, created = Category.objects.update_or_create(
                    slug=slug,
                    defaults={
                        'name': name,
                        'is_active': True,
                        'kind': 'genre',
                        'order': idx,
                        'show_on_home': True,
                    },
                )
                if created:
                    created_genres += 1
                    self.stdout.write(f"  + Created genre: {name} ({slug}) -> order={idx}")
                else:
                    updated_genres += 1
                    self.stdout.write(f"  ~ Upserted genre: {name} ({slug})")

        # Ensure essential core genre 'hoat-hinh' remains active
        if not dry_run:
            Category.objects.filter(slug='hoat-hinh', kind='genre', is_active=False).update(is_active=True)

        deactivated_count = 0
        if deactivate_missing and not dry_run:
            # Protect core system genres from deactivation
            protected_slugs = set(synced_genre_slugs) | {'hoat-hinh'}
            deactivated_count = Category.objects.filter(
                kind='genre',
                is_active=True,
            ).exclude(slug__in=protected_slugs).update(is_active=False)

        # Optionally sync countries
        created_countries = 0
        updated_countries = 0
        if sync_countries:
            country_urls = [
                f"{base_url}/quoc-gia",
                f"{base_url}/v1/api/quoc-gia",
            ]
            if base_url != 'https://phimapi.com':
                country_urls.extend(['https://phimapi.com/quoc-gia', 'https://phimapi.com/v1/api/quoc-gia'])

            country_items = self._fetch_items_from_urls(session, country_urls)
            with transaction.atomic():
                for idx, item in enumerate(country_items, start=1):
                    name = item['name']
                    slug = item['slug']

                    if dry_run:
                        existing = Category.objects.filter(slug=slug).first()
                        action = "UPDATE" if existing else "CREATE"
                        self.stdout.write(f"  [DRY-RUN] {action} country: {name} ({slug})")
                        if existing:
                            updated_countries += 1
                        else:
                            created_countries += 1
                        continue

                    defaults = {
                        'name': name,
                        'is_active': True,
                        'kind': 'country',
                    }
                    if reset_order:
                        defaults['order'] = idx

                    cat_obj, created = Category.objects.update_or_create(
                        slug=slug,
                        defaults=defaults,
                    )
                    if created and not reset_order:
                        cat_obj.order = idx
                        cat_obj.save(update_fields=['order'])

                    if created:
                        created_countries += 1
                    else:
                        updated_countries += 1

        if not dry_run:
            invalidate_taxonomy_caches()

        mode_str = "DRY-RUN" if dry_run else "COMPLETED"
        self.stdout.write(
            self.style.SUCCESS(
                f"[sync_kkphim_taxonomy] {mode_str}: "
                f"Genres (fetched={len(genre_items)}, created={created_genres}, updated={updated_genres}, deactivated={deactivated_count}). "
                f"Countries (created={created_countries}, updated={updated_countries})."
            )
        )
