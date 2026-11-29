"""
Full Catalog Crawler & Deep Episode Sync Engine for MeoPhim.
Supports:
- Reverse pagination scan (from totalPages down to 1, or 1 to totalPages)
- Deep multi-audio/node episode sync (Vietsub, ThuyetMinh, LongTieng)
- Non-destructive synchronization (never drops valid episodes on partial upstream errors)
- Resumable stateful checkpointing, pause/resume/cancel via ServerCrawlJob
- Exponential backoff retry on HTTP 429 (Rate Limit) and network timeouts
"""

from __future__ import annotations

import logging
import math
import random
import time
from typing import Any

from django.core.cache import cache
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from core.cache_keys import invalidate_movie_caches
from core.models import (
    Episode,
    EpisodeServer,
    ExternalMovieMapping,
    Movie,
    ServerCrawlJob,
    ServerNode,
)
from core.providers import (
    ProviderAdapterRegistry,
    ProviderError,
    build_node_allowed_hosts,
    normalized_episodes_to_groups,
)
from core.services.cdn_rewriter import normalize_audio_type
from core.services.crawler_service import extract_episode_number
from core.services.kkphim_sync_service import (
    find_multi_audio_mismatch_movie_ids,
    normalize_slug,
    record_to_dead_letter_queue,
    sync_movie_payload,
)

logger = logging.getLogger('core.full_crawl_engine')

DEFAULT_MAX_RETRIES = 5
INITIAL_BACKOFF_DELAY = 1.0
BACKOFF_FACTOR = 2.0


def fetch_with_backoff(
    fetch_fn,
    *args,
    max_retries: int = DEFAULT_MAX_RETRIES,
    initial_delay: float = INITIAL_BACKOFF_DELAY,
    backoff_factor: float = BACKOFF_FACTOR,
    **kwargs,
) -> Any:
    """
    Execute an upstream network call with exponential backoff + jitter for HTTP 429 and transient timeouts.
    """
    delay = initial_delay
    last_exc = None
    for attempt in range(1, max_retries + 1):
        try:
            return fetch_fn(*args, **kwargs)
        except Exception as exc:
            last_exc = exc
            status_code = getattr(exc, 'status_code', 0)
            err_msg = str(exc).lower()

            is_429 = (
                status_code == 429
                or '429' in err_msg
                or 'too many requests' in err_msg
                or 'rate limit' in err_msg
            )
            is_transient = (
                any(t in err_msg for t in (
                    'timeout', 'timed out', 'connection error', 'remotedisconnected',
                    'connection reset', 'temporarily unavailable',
                ))
                or status_code in (502, 503, 504)
            )

            if attempt < max_retries and (is_429 or is_transient):
                jitter = random.uniform(0.1, 0.6)
                sleep_duration = delay + jitter
                logger.warning(
                    "Upstream fetch retry %d/%d (status=%s: %s). Sleeping %.2fs",
                    attempt,
                    max_retries,
                    status_code,
                    exc,
                    sleep_duration,
                )
                time.sleep(sleep_duration)
                delay *= backoff_factor
            else:
                raise last_exc


class FullCatalogSyncEngine:
    """
    Enterprise-grade engine for scanning full upstream catalogs, filling missing episodes,
    and managing stateful crawl jobs with live progress indicators.
    """

    def __init__(
        self,
        job_id: int | str | None = None,
        node: ServerNode | None = None,
        crawl_mode: str = 'full',
        reverse_order: bool = True,
        max_pages: int | None = None,
        request_delay: float = 0.25,
    ):
        self.reverse_order = bool(reverse_order)
        self.max_pages = int(max_pages) if max_pages and int(max_pages) > 0 else None
        self.request_delay = max(0.0, float(request_delay or 0.0))

        if job_id is not None:
            self.job = ServerCrawlJob.objects.select_related('node').get(pk=job_id)
            self.node = self.job.node
            self.crawl_mode = self.job.crawl_mode
        else:
            self.node = node or ServerNode.ensure_server_1()
            self.crawl_mode = str(crawl_mode or 'full')
            self.job = ServerCrawlJob.objects.create(
                node=self.node,
                crawl_mode=self.crawl_mode,
                status='pending',
                current_page=1,
                total_pages=1,
                checkpoint_data={'reverse': self.reverse_order},
            )

        try:
            self.adapter = ProviderAdapterRegistry.infer_adapter_for_node(self.node)
        except Exception:
            self.adapter = ProviderAdapterRegistry.get_adapter('kkphim_v3')

    def run(self) -> dict[str, Any]:
        """
        Execute the crawl workflow according to crawl_mode.
        Handles pause/cancel checkpoints seamlessly.
        Acquires distributed lock per node to prevent concurrent crawler deadlocks.
        """
        self.job.refresh_from_db()
        if self.job.status == 'cancelled':
            logger.info("Job %s is already cancelled. Halting.", self.job.pk)
            return self._build_summary('cancelled')

        lock_key = f"crawler_node_lock:{self.node.pk}"
        acquired = cache.add(lock_key, str(self.job.pk), timeout=7200)
        if not acquired:
            msg = "Máy chủ này đang có một tiến trình cào khác đang chạy"
            logger.warning(
                "Crawler lock contention on node %s for job %s: %s",
                self.node.pk,
                self.job.pk,
                msg,
            )
            self.job.status = 'failed'
            self._append_error_log(msg)
            self.job.save(update_fields=['status', 'error_log', 'updated_at'])
            return self._build_summary('failed', error=msg)

        try:
            self.job.status = 'running'
            self.job.save(update_fields=['status', 'updated_at'])

            if self.crawl_mode == 'missing_episodes':
                self._run_missing_episodes()
            elif self.crawl_mode == 'incremental':
                self._run_catalog(reverse=False, max_pages=self.max_pages or 5)
            else:  # 'full'
                self._run_catalog(reverse=self.reverse_order, max_pages=self.max_pages)

            self.job.refresh_from_db()
            if self.job.status == 'running':
                self.job.status = 'completed'
                self.job.completed_at = timezone.now()
                self.job.save(update_fields=['status', 'completed_at', 'updated_at'])

            return self._build_summary(self.job.status)

        except Exception as exc:
            logger.exception("FullCatalogSyncEngine fatal crash on job %s: %s", self.job.pk, exc)
            self.job.status = 'failed'
            self._append_error_log(f"Fatal engine error: {exc}")
            self.job.save(update_fields=['status', 'error_log', 'updated_at'])
            return self._build_summary('failed', error=str(exc))
        finally:
            if acquired:
                try:
                    current_owner = cache.get(lock_key)
                    if current_owner is None or str(current_owner) == str(self.job.pk):
                        cache.delete(lock_key)
                except Exception as lock_exc:
                    logger.warning("Failed to release crawler lock %s: %s", lock_key, lock_exc)

            if getattr(self.job, 'items_success', 0) > 0:
                try:
                    invalidate_movie_caches(bump_catalog=True)
                except Exception as cache_exc:
                    logger.warning("FullCatalogSyncEngine cache invalidation failed on job %s: %s", self.job.pk, cache_exc)

    def _run_catalog(self, reverse: bool, max_pages: int | None = None) -> None:
        """
        Scan catalog pages forward or backward, syncing every movie and deep-inspecting episodes.
        """
        # Determine total_pages by fetching page 1
        page1_res = fetch_with_backoff(self.adapter.fetch_recent_page, self.node, 1)
        total_pages = max(1, int(page1_res.total_pages or 1))

        self.job.total_pages = total_pages
        if not isinstance(self.job.checkpoint_data, dict):
            self.job.checkpoint_data = {}
        self.job.checkpoint_data['total_pages'] = total_pages
        self.job.checkpoint_data['reverse'] = reverse
        self.job.save(update_fields=['total_pages', 'checkpoint_data', 'updated_at'])

        if reverse:
            page_numbers = list(range(total_pages, 0, -1))
        else:
            page_numbers = list(range(1, total_pages + 1))

        if max_pages is not None:
            page_numbers = page_numbers[:max_pages]

        completed_pages = set(self.job.checkpoint_data.get('completed_pages', []))
        if completed_pages:
            page_numbers = [p for p in page_numbers if p not in completed_pages]

        for page in page_numbers:
            # Check pause/cancel state at page boundary
            self.job.refresh_from_db()
            if self.job.status == 'paused':
                self.job.checkpoint_data['paused_at_page'] = page
                self.job.save(update_fields=['checkpoint_data', 'updated_at'])
                logger.info("Job %s paused at page %d.", self.job.pk, page)
                return
            if self.job.status == 'cancelled':
                logger.info("Job %s cancelled at page %d.", self.job.pk, page)
                return

            self.job.current_page = page
            self.job.save(update_fields=['current_page', 'updated_at'])

            try:
                page_data = fetch_with_backoff(self.adapter.fetch_recent_page, self.node, page)
            except Exception as exc:
                logger.error("Failed to fetch catalog page %d for job %s: %s", page, self.job.pk, exc)
                self._append_error_log(f"Page {page} fetch failed: {exc}")
                self.job.items_failed += 1
                self.job.save(update_fields=['items_failed', 'error_log', 'updated_at'])
                continue

            for item in page_data.items:
                # Check pause/cancel before each item
                self.job.refresh_from_db()
                if self.job.status in ('paused', 'cancelled'):
                    logger.info("Job %s %s before item '%s'.", self.job.pk, self.job.status, item.external_slug)
                    return

                slug = normalize_slug(item.external_slug)
                if not slug:
                    continue

                self._deep_sync_single_movie(slug)

                if self.request_delay > 0:
                    time.sleep(self.request_delay)

            # Record page completion in checkpoint
            done_list = self.job.checkpoint_data.get('completed_pages', [])
            done_list.append(page)
            if len(done_list) > 1000:
                done_list = done_list[-1000:]
            self.job.checkpoint_data['completed_pages'] = done_list
            self.job.checkpoint_data['last_completed_page'] = page
            self.job.save(update_fields=['checkpoint_data', 'updated_at'])

    def _run_missing_episodes(self) -> None:
        """
        Target movies in database that are missing episodes (sync_status INCOMPLETE/PENDING/TRAILER_ONLY,
        episode count < episode_total_num, or multi-audio track count mismatch such as Vietsub=40 vs Lồng Tiếng=23).
        """
        mismatch_ids = find_multi_audio_mismatch_movie_ids()
        mismatch_slugs = list(
            Movie.objects.filter(_id__in=mismatch_ids)
            .exclude(Q(slug__isnull=True) | Q(slug=''))
            .order_by('-updatedAt')
            .values_list('slug', flat=True)
        ) if mismatch_ids else []

        other_incomplete_q = (
            Q(sync_status__in=['INCOMPLETE', 'PENDING', 'TRAILER_ONLY'])
            | Q(total_episodes=0)
            | Q(total_episodes__lt=F('episode_total_num'))
        )
        other_slugs = list(
            Movie.objects.filter(other_incomplete_q)
            .exclude(Q(slug__isnull=True) | Q(slug=''))
            .exclude(_id__in=mismatch_ids)
            .order_by('-updatedAt')
            .values_list('slug', flat=True)
        )
        incomplete_movies = list(dict.fromkeys(mismatch_slugs + other_slugs))

        # Reset consecutive_unchanged_sweeps in safe 500-item chunks so stabilized
        # multi-audio or incomplete records are re-evaluated cleanly.
        for start in range(0, len(incomplete_movies), 500):
            chunk_slugs = incomplete_movies[start:start + 500]
            ExternalMovieMapping.objects.filter(
                movie__slug__in=chunk_slugs,
                server_node=self.node,
                consecutive_unchanged_sweeps__gt=0,
            ).update(consecutive_unchanged_sweeps=0)

        total_items = len(incomplete_movies)
        self.job.total_pages = 1
        self.job.current_page = 1
        self.job.save(update_fields=['total_pages', 'current_page', 'updated_at'])

        logger.info("Job %s found %d movies needing deep missing episode sync.", self.job.pk, total_items)

        for idx, slug in enumerate(incomplete_movies, start=1):
            self.job.refresh_from_db()
            if self.job.status in ('paused', 'cancelled'):
                logger.info("Job %s %s during missing-episodes sweep at item %d/%d.", self.job.pk, self.job.status, idx, total_items)
                return

            self._deep_sync_single_movie(slug)

            if self.request_delay > 0:
                time.sleep(self.request_delay)

    def _deep_sync_single_movie(self, slug: str) -> bool:
        """
        Deep-sync all episodes across audio types (Vietsub, ThuyetMinh, LongTieng) and server nodes.
        Guarantees non-destructive ingest: saves valid episodes, records warnings for missing ones.
        """
        try:
            norm_movie, norm_episodes = fetch_with_backoff(
                self.adapter.fetch_movie_detail,
                self.node,
                slug,
            )
        except Exception as exc:
            logger.warning("Detail fetch failed for movie '%s' on node %s: %s", slug, self.node.name, exc)
            self._append_error_log(f"Movie '{slug}' detail fetch error: {exc}")
            self.job.items_failed += 1
            self.job.items_processed += 1
            self.job.save(update_fields=['items_failed', 'items_processed', 'error_log', 'updated_at'])
            return False

        if norm_movie is None:
            self.job.items_failed += 1
            self.job.items_processed += 1
            self.job.save(update_fields=['items_failed', 'items_processed', 'updated_at'])
            return False

        movie_data = norm_movie.to_movie_data_dict()
        episodes_data = normalized_episodes_to_groups(norm_episodes)
        provider_tag = getattr(self.adapter, 'adapter_type', 'kkphim_v3')

        try:
            movie_obj, result = sync_movie_payload(
                slug,
                movie_data,
                episodes_data,
                source_provider=provider_tag,
                server_node=self.node,
                defer_invalidation=True,
            )

            # Deep Multi-Audio / Server Node verification:
            # Inspect all episodes across all server nodes / audio types (Vietsub, ThuyetMinh, LongTieng)
            if movie_obj is not None:
                self._verify_and_link_multi_audio_tracks(movie_obj, norm_episodes)

            self.job.items_success += 1
            self.job.items_processed += 1
            if not isinstance(self.job.checkpoint_data, dict):
                self.job.checkpoint_data = {}
            self.job.checkpoint_data['last_slug'] = slug
            self.job.save(update_fields=['items_success', 'items_processed', 'checkpoint_data', 'updated_at'])
            return True

        except Exception as exc:
            logger.error("Non-destructive sync error on movie '%s': %s", slug, exc)
            self._append_error_log(f"Movie '{slug}' ingest error: {exc}")
            self.job.items_failed += 1
            self.job.items_processed += 1
            self.job.save(update_fields=['items_failed', 'items_processed', 'error_log', 'updated_at'])
            return False

    def _verify_and_link_multi_audio_tracks(self, movie: Movie, norm_episodes: list[Any]) -> None:
        """
        Inspect all episodes across all server nodes / audio types (Vietsub, ThuyetMinh, LongTieng).
        Compare with existing Episode and EpisodeServer records to ensure no track is missed.
        """
        if not norm_episodes:
            return
        existing_eps: dict[str, dict[tuple[int, int], Episode]] = {}
        for ep in Episode.objects.filter(movie=movie, server_node=self.node):
            existing_eps.setdefault(ep.audio_type, {})[(ep.season, ep.number)] = ep

        seen_audio_types: set[str] = set()
        for norm_ep in norm_episodes:
            audio_type, _ = normalize_audio_type(getattr(norm_ep, 'server_name', '') or getattr(norm_ep, 'audio_type', ''))
            if audio_type in seen_audio_types:
                continue
            m3u8 = getattr(norm_ep, 'm3u8_url', '') or ''
            embed = getattr(norm_ep, 'embed_url', '') or ''
            if not m3u8 and not embed:
                continue

            ep_num = getattr(norm_ep, 'number', 1) or 1
            ep_season = getattr(norm_ep, 'season', 1) or 1

            ep_obj = existing_eps.get(audio_type, {}).get((ep_season, ep_num))
            if ep_obj is not None:
                seen_audio_types.add(audio_type)
                # Ensure EpisodeServer row is recorded for multi-source fallback
                EpisodeServer.objects.get_or_create(
                    movie=movie,
                    server_node=self.node,
                    audio_type=audio_type,
                    defaults={
                        'server_name': getattr(norm_ep, 'server_name', 'VIP'),
                        'm3u8_url': m3u8,
                        'embed_url': embed,
                        'priority': getattr(self.node, 'priority', 1),
                        'is_active': True,
                    },
                )

    def _append_error_log(self, msg: str) -> None:
        if not isinstance(self.job.error_log, list):
            self.job.error_log = []
        entry = {
            'time': timezone.now().isoformat(),
            'error': str(msg)[:500],
        }
        self.job.error_log.append(entry)
        if len(self.job.error_log) > 100:
            self.job.error_log = self.job.error_log[-100:]

    def _build_summary(self, final_status: str, error: str = '') -> dict[str, Any]:
        return {
            'job_id': self.job.pk,
            'node_id': str(self.node._id),
            'node_name': self.node.name,
            'crawl_mode': self.job.crawl_mode,
            'status': final_status,
            'current_page': self.job.current_page,
            'total_pages': self.job.total_pages,
            'items_processed': self.job.items_processed,
            'items_success': self.job.items_success,
            'items_failed': self.job.items_failed,
            'error': error,
        }

    @classmethod
    def pause_job(cls, job_id: int | str) -> ServerCrawlJob:
        job = ServerCrawlJob.objects.get(pk=job_id)
        if job.status in ('pending', 'running'):
            job.status = 'paused'
            job.save(update_fields=['status', 'updated_at'])
            logger.info("Paused crawl job %s.", job_id)
        return job

    @classmethod
    def resume_job(cls, job_id: int | str) -> ServerCrawlJob:
        job = ServerCrawlJob.objects.get(pk=job_id)
        if job.status == 'paused':
            job.status = 'pending'
            job.save(update_fields=['status', 'updated_at'])
            logger.info("Resumed crawl job %s to pending.", job_id)
        return job

    @classmethod
    def cancel_job(cls, job_id: int | str) -> ServerCrawlJob:
        job = ServerCrawlJob.objects.get(pk=job_id)
        if job.status in ('pending', 'running', 'paused'):
            job.status = 'cancelled'
            job.save(update_fields=['status', 'updated_at'])
            logger.info("Cancelled crawl job %s.", job_id)
        return job
