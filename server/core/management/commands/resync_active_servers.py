"""
Management command `resync_active_servers`:
Safety-hardened (`[B-H7, B-M14, B-L7]`):
1. ALWAYS verifies active crawlable `ServerNode`s exist (and checks adapter reachability
   before modifying/deactivating episodes in resync mode) — NEVER wipes episodes to 0
   when servers are disabled or unreachable!
2. NEVER deactivates manual/local episodes (`is_manual=True`, `server_node__adapter_type='manual'`,
   `source_provider='local'`, or `server_kind='local'`).
3. Preserves active `nguonc_v1` `ServerNode` episodes while scrubbing orphaned legacy
   `nguonc.com` / `streamc.xyz` remnants.
4. Counts exact `EpisodeServer` rows deleted (not Django's cascade total `[B-M14]`).
5. Records a `CrawlLog` entry for every CLI execution (`[B-L7]`).
"""

from __future__ import annotations

import json
import logging

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.db.models import F, Q
from django.utils import timezone

from core.cache_keys import invalidate_hero_caches, invalidate_movie_caches
from core.models import (
    CrawlLog,
    Episode,
    EpisodeServer,
    ExternalMovieMapping,
    HeroBannerItem,
    Movie,
    ServerNode,
)
from core.providers import ProviderAdapterRegistry
from core.services.kkphim_sync_service import (
    get_active_crawlable_server_nodes,
    is_legacy_poison_url,
    normalize_slug,
    scrub_legacy_nguonc_fields,
    sync_movie_detail,
)
from core.services.revalidation_service import trigger_nextjs_revalidation
from core.signals import suppress_backdrop_scan_trigger

logger = logging.getLogger('core.resync_active_servers')


class Command(BaseCommand):
    help = (
        "Safely clean legacy nguonc.com/streamc.xyz remnants, protect manual/local episodes, "
        "verify active crawlable ServerNodes & reachability, and resync movies with CrawlLog tracking."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--all',
            action='store_true',
            help='Resync all published movies (bounded by --limit if supplied).',
        )
        parser.add_argument(
            '--ongoing-only',
            action='store_true',
            help='Resync only ongoing, incomplete, or under-populated movies.',
        )
        parser.add_argument(
            '--slug',
            type=str,
            default='',
            help='Resync a single movie by slug.',
        )
        parser.add_argument(
            '--clean-legacy',
            action='store_true',
            help='Clean orphaned nguonc.com / streamc.xyz image & episode remnants.',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=0,
            help='Optional limit on number of movies to resync (0 = unlimited).',
        )
        parser.add_argument(
            '--skip-probe',
            action='store_true',
            help='Skip pre-flight upstream adapter reachability probe.',
        )

    def _clean_legacy_remnants(self, active_crawl_nodes: list[ServerNode]) -> dict[str, int]:
        stats = {
            'movies_scrubbed': 0,
            'hero_banners_scrubbed': 0,
            'episodes_deleted': 0,
            'servers_deleted': 0,
            'episodes_deactivated': 0,
        }

        # Never wipe anything if no active crawlable nodes exist
        if not active_crawl_nodes:
            return stats

        active_nguonc_node_ids = [
            n._id
            for n in active_crawl_nodes
            if ProviderAdapterRegistry.infer_adapter_for_node(n).adapter_type == 'nguonc_v1'
        ]

        # 1a. Scrub Movie image fields containing nguonc / streamc (unless an active nguonc_v1 node is primary)
        has_active_nguonc_primary = any(
            n._id in active_nguonc_node_ids and getattr(n, 'is_primary_metadata', False)
            for n in active_crawl_nodes
        )
        if not has_active_nguonc_primary:
            poison_movie_q = (
                Q(poster_url__icontains='nguonc') | Q(poster_url__icontains='streamc')
                | Q(thumb_url__icontains='nguonc') | Q(thumb_url__icontains='streamc')
                | Q(backdrop_url__icontains='nguonc') | Q(backdrop_url__icontains='streamc')
                | Q(hero_backdrop_url__icontains='nguonc') | Q(hero_backdrop_url__icontains='streamc')
                | Q(card_backdrop_url__icontains='nguonc') | Q(card_backdrop_url__icontains='streamc')
                | Q(backdrop_checked_url__icontains='nguonc') | Q(backdrop_checked_url__icontains='streamc')
            )
            for movie in Movie.objects.filter(poison_movie_q).iterator(chunk_size=200):
                changed = scrub_legacy_nguonc_fields(movie)
                if changed:
                    movie.save(update_fields=changed)
                    stats['movies_scrubbed'] += 1

            # 1b. Scrub HeroBannerItem image/video fields containing nguonc / streamc
            hero_fields = (
                'image_url', 'custom_backdrop', 'custom_image_url',
                'hero_backdrop_url', 'title_logo_url',
            )
            for banner in HeroBannerItem.objects.all().iterator(chunk_size=100):
                changed_fields = []
                for f in hero_fields:
                    if is_legacy_poison_url(getattr(banner, f, '')):
                        setattr(banner, f, '')
                        changed_fields.append(f)
                if changed_fields:
                    banner.save(update_fields=changed_fields)
                    stats['hero_banners_scrubbed'] += 1

        # 1c. Delete exact target rows in batches, counting ONLY the target model (never cascade total `[B-M14]`)
        def _delete_model_in_chunks(qs, batch_size: int = 500) -> int:
            total = 0
            model_label = qs.model._meta.label
            while True:
                pks = list(qs.values_list('_id', flat=True)[:batch_size])
                if not pks:
                    break
                _, per_model_counts = qs.model.objects.filter(_id__in=pks).delete()
                removed = int(per_model_counts.get(model_label, 0))
                if not removed:
                    break
                total += removed
            return total

        def _deactivate_in_chunks(qs, batch_size: int = 500) -> int:
            total = 0
            while True:
                pks = list(qs.values_list('_id', flat=True)[:batch_size])
                if not pks:
                    break
                updated_cnt = qs.model.objects.filter(_id__in=pks).update(is_active=False)
                if not updated_cnt:
                    break
                total += int(updated_cnt)
            return total

        manual_or_local_ep_q = (
            Q(is_manual=True)
            | Q(server_node__adapter_type='manual')
            | Q(server__source_provider__iexact='local')
            | Q(server_kind__iexact='local')
        )

        poison_ep_qs = (
            Episode.objects.filter(
                Q(raw_m3u8_url__icontains='nguonc') | Q(raw_m3u8_url__icontains='streamc')
                | Q(hls_url__icontains='nguonc') | Q(hls_url__icontains='streamc')
                | Q(embed_url__icontains='nguonc') | Q(embed_url__icontains='streamc')
                | Q(url__icontains='nguonc') | Q(url__icontains='streamc')
                | Q(server_kind__iexact='nguonc')
            )
            .exclude(manual_or_local_ep_q)
        )
        if active_nguonc_node_ids:
            poison_ep_qs = poison_ep_qs.exclude(server_node_id__in=active_nguonc_node_ids)
        stats['episodes_deleted'] = _delete_model_in_chunks(poison_ep_qs, batch_size=500)

        poison_srv_qs = EpisodeServer.objects.filter(
            Q(source_provider__iexact='nguonc')
            | Q(m3u8_url__icontains='nguonc') | Q(m3u8_url__icontains='streamc')
            | Q(embed_url__icontains='nguonc') | Q(embed_url__icontains='streamc')
        ).exclude(source_provider__iexact='local')
        if active_nguonc_node_ids:
            poison_srv_qs = poison_srv_qs.exclude(server_node_id__in=active_nguonc_node_ids)
        stats['servers_deleted'] = _delete_model_in_chunks(poison_srv_qs, batch_size=500)

        # 2. Safely deactivate ONLY non-manual, non-local episodes explicitly tied to an INACTIVE crawl node
        #    (NEVER touches active nodes, NEVER touches manual/local episodes, NEVER wipes completed movies!).
        deact_qs = (
            Episode.objects.filter(
                is_active=True,
                is_manual=False,
                server_node__isnull=False,
                server_node__is_active=False,
            )
            .exclude(manual_or_local_ep_q)
        )
        stats['episodes_deactivated'] = _deactivate_in_chunks(deact_qs, batch_size=500)

        if stats['hero_banners_scrubbed']:
            invalidate_hero_caches()
        return stats

    def _probe_reachable_nodes(self, nodes: list[ServerNode]) -> tuple[list[ServerNode], list[str]]:
        reachable: list[ServerNode] = []
        probe_errors: list[str] = []
        for node in nodes:
            try:
                adapter = ProviderAdapterRegistry.infer_adapter_for_node(node)
                probe = adapter.test_connection(node)
                if probe.get('ok'):
                    reachable.append(node)
                else:
                    probe_errors.append(
                        f"[{node.code or node.name}] Unreachable ({probe.get('adapter_type')}): {probe.get('message')}"
                    )
            except Exception as exc:
                probe_errors.append(f"[{node.code or node.name}] Probe error: {exc}")
        return reachable, probe_errors

    def run_resync(
        self,
        *,
        run_all: bool = False,
        ongoing_only: bool = False,
        single_slug: str = '',
        clean_legacy: bool = False,
        limit: int = 0,
        verify_reachability: bool = True,
    ) -> dict:
        clean_single_slug = normalize_slug(single_slug)
        bounded_limit = max(0, int(limit or 0))
        will_resync_movies = bool(run_all or ongoing_only or clean_single_slug)
        should_clean_legacy = bool(clean_legacy or not will_resync_movies)

        result = {
            'aborted': False,
            'abort_reason': '',
            'clean_stats': None,
            'ok_count': 0,
            'fail_count': 0,
            'episodes_count': 0,
            'total': 0,
            'synced_slugs': [],
            'errors': [],
            'log_id': '',
        }

        # CRITICAL SAFETY CHECK [B-H7]: Verify active crawlable ServerNodes BEFORE touching ANY episodes!
        active_nodes = get_active_crawlable_server_nodes()
        sources_label = ','.join(n.code or n.name for n in active_nodes)[:255] if active_nodes else 'none'
        log = CrawlLog.objects.create(
            trigger='cli_resync',
            sources=sources_label,
            pages=bounded_limit,
            status='running',
        )
        result['log_id'] = str(log._id)

        if not active_nodes:
            msg = (
                "[resync_active_servers] ABORTED: No active crawlable ServerNode found in Admin. "
                "Zero episodes were deactivated or modified."
            )
            self.stdout.write(self.style.ERROR(msg))
            result['aborted'] = True
            result['abort_reason'] = 'no_active_crawlable_nodes'
            result['errors'].append(msg)
            log.status = 'failed'
            log.errors_json = json.dumps([msg], ensure_ascii=False)
            log.finished_at = timezone.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            return result

        # Pre-flight adapter reachability check BEFORE deactivating/modifying anything during resync
        reachable_nodes = list(active_nodes)
        if will_resync_movies and verify_reachability:
            reachable_nodes, probe_errors = self._probe_reachable_nodes(active_nodes)
            if not reachable_nodes:
                msg = (
                    "[resync_active_servers] ABORTED: All active crawlable ServerNodes failed "
                    "reachability probe. Zero episodes were deactivated or modified."
                )
                self.stdout.write(self.style.ERROR(msg))
                all_errs = [msg] + probe_errors
                result['aborted'] = True
                result['abort_reason'] = 'no_reachable_nodes'
                result['errors'].extend(all_errs)
                log.status = 'failed'
                log.errors_json = json.dumps(all_errs[:20], ensure_ascii=False)
                log.finished_at = timezone.now()
                log.save(update_fields=['status', 'errors_json', 'finished_at'])
                return result
            if probe_errors:
                result['errors'].extend(probe_errors)

        try:
            if should_clean_legacy:
                clean_stats = self._clean_legacy_remnants(reachable_nodes)
                result['clean_stats'] = clean_stats
                self.stdout.write(
                    f"[resync_active_servers] Legacy cleanup: "
                    f"movies_scrubbed={clean_stats['movies_scrubbed']}, "
                    f"hero_banners_scrubbed={clean_stats['hero_banners_scrubbed']}, "
                    f"episodes_deleted={clean_stats['episodes_deleted']}, "
                    f"servers_deleted={clean_stats['servers_deleted']}, "
                    f"episodes_deactivated={clean_stats['episodes_deactivated']}"
                )
                if clean_legacy and not will_resync_movies:
                    invalidate_movie_caches(bump_catalog=True)
                    log.status = 'success'
                    log.finished_at = timezone.now()
                    log.save(update_fields=['status', 'finished_at'])
                    return result

            if clean_single_slug:
                slugs = [clean_single_slug]
            elif run_all:
                qs = (
                    Movie.objects.exclude(Q(slug__isnull=True) | Q(slug=''))
                    .exclude(Q(source_provider='local') & Q(external_mappings__isnull=True))
                    .distinct()
                    .order_by(F('last_synced_at').asc(nulls_first=True))
                )
                if bounded_limit > 0:
                    qs = qs[:bounded_limit]
                slugs = list(qs.values_list('slug', flat=True))
            else:
                qs = (
                    Movie.objects.filter(
                        Q(status='ongoing')
                        | Q(sync_status__in=['INCOMPLETE', 'FAILED', 'PENDING'])
                        | (Q(episode_total_num__gt=0) & Q(total_episodes__lt=F('episode_total_num')))
                    )
                    .exclude(Q(slug__isnull=True) | Q(slug=''))
                    .exclude(Q(source_provider='local') & Q(external_mappings__isnull=True))
                    .distinct()
                    .order_by(F('last_synced_at').asc(nulls_first=True))
                )
                if bounded_limit > 0:
                    qs = qs[:bounded_limit]
                slugs = list(qs.values_list('slug', flat=True))

            result['total'] = len(slugs)
            node_names = ', '.join(f"{n.name} ({n.base_url})" for n in reachable_nodes)
            self.stdout.write(
                f"[resync_active_servers] Resyncing {len(slugs)} movies from active server(s): {node_names}..."
            )

            ok_count = 0
            fail_count = 0
            episodes_total = 0
            synced_slugs: list[str] = []
            errors: list[str] = list(result['errors'])

            with suppress_backdrop_scan_trigger():
                for slug in slugs:
                    clean = normalize_slug(slug)
                    if not clean:
                        continue
                    movie_ok = False
                    for node in reachable_nodes:
                        mapping = (
                            ExternalMovieMapping.objects
                            .filter(movie__slug=clean, server_node=node)
                            .values_list('external_slug', flat=True)
                            .first()
                        )
                        target_ext_slug = normalize_slug(mapping) or clean
                        try:
                            close_old_connections()
                            res = sync_movie_detail(target_ext_slug, server_node=node, defer_invalidation=True)
                            if res.success:
                                movie_ok = True
                                episodes_total += int(res.episodes_synced or 0)
                            else:
                                err_msg = f"{target_ext_slug} [{node.code or node.name}]: {res.error}"
                                errors.append(err_msg)
                                logger.warning("Resync failed for %s", err_msg)
                        except Exception as exc:
                            err_msg = f"{target_ext_slug} [{node.code or node.name}]: {exc}"
                            errors.append(err_msg)
                            logger.warning("Resync error for %s", err_msg)
                        finally:
                            close_old_connections()

                    if movie_ok:
                        ok_count += 1
                        synced_slugs.append(clean)
                    else:
                        fail_count += 1

            if synced_slugs:
                invalidate_movie_caches(slugs=synced_slugs, bump_catalog=True)
                trigger_nextjs_revalidation(slugs=synced_slugs)

            result['ok_count'] = ok_count
            result['fail_count'] = fail_count
            result['episodes_count'] = episodes_total
            result['synced_slugs'] = synced_slugs
            result['errors'] = errors

            final_status = 'success' if not errors else ('partial' if (ok_count > 0 or not slugs) else 'failed')
            log.status = final_status
            log.updated_count = ok_count
            log.episodes_count = episodes_total
            log.errors_json = json.dumps(errors[:50], ensure_ascii=False)
            log.finished_at = timezone.now()
            log.save(update_fields=['status', 'updated_count', 'episodes_count', 'errors_json', 'finished_at'])

            self.stdout.write(
                self.style.SUCCESS(
                    f"[resync_active_servers] Completed ({final_status}): ok={ok_count}, failed={fail_count}, "
                    f"episodes={episodes_total}, total={len(slugs)}, log_id={log._id}"
                )
            )
            return result
        except Exception as exc:
            log.status = 'failed'
            log.errors_json = json.dumps([str(exc)], ensure_ascii=False)
            log.finished_at = timezone.now()
            log.save(update_fields=['status', 'errors_json', 'finished_at'])
            raise

    def handle(self, *args, **options):
        self.run_resync(
            run_all=bool(options.get('all')),
            ongoing_only=bool(options.get('ongoing_only')),
            single_slug=options.get('slug') or '',
            clean_legacy=bool(options.get('clean_legacy')),
            limit=max(0, int(options.get('limit') or 0)),
            verify_reachability=not bool(options.get('skip_probe', False)),
        )
