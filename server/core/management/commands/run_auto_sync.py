"""
Management command to execute 2-Stream Continuous Auto-Sync across ALL active crawlable
Admin `ServerNode`s (`kkphim_v3`, `ophim_v1`, `nguonc_v1`, `generic_json`) via CLI / PM2 / crontab:
- `python manage.py run_auto_sync --mode=fast --pages=3`
- `python manage.py run_auto_sync --mode=ongoing --limit=120`
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from core.providers import ProviderAdapterRegistry
from core.services.kkphim_sync_service import get_active_crawlable_server_nodes
from core.tasks import auto_sync_fast_feed_task, auto_sync_ongoing_sweep_task


class Command(BaseCommand):
    help = (
        "Run MeoPhim 2-Stream Continuous Auto-Sync across all active crawlable ServerNodes "
        "(Stream 1: fast feed; Stream 2: ongoing/incomplete sweeper) with Redis mutex lock and CrawlLog tracking."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--mode',
            type=str,
            choices=['fast', 'ongoing'],
            default='fast',
            help="Sync stream mode: 'fast' (pages 1..N latest feed) or 'ongoing' (sweep ongoing/incomplete movies).",
        )
        parser.add_argument(
            '--pages',
            type=int,
            default=3,
            help='Number of feed pages to scan in fast mode (1..10, default=3).',
        )
        parser.add_argument(
            '--limit',
            type=int,
            default=120,
            help='Maximum number of ongoing/incomplete movies to sweep in ongoing mode (default=120).',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Bypass crawler_enabled=false and interval throttle for this invocation.',
        )

    def handle(self, *args, **options):
        mode = options['mode']
        force = bool(options.get('force', False))

        active_nodes = get_active_crawlable_server_nodes()
        node_summary = ', '.join(
            f"{n.name}[{ProviderAdapterRegistry.infer_adapter_for_node(n).adapter_type}]"
            for n in active_nodes
        ) or 'NONE'
        self.stdout.write(f"[run_auto_sync] Active crawlable nodes: {node_summary}")

        if mode == 'fast':
            pages = max(1, min(10, int(options.get('pages') or 3)))
            self.stdout.write(f"[run_auto_sync] Starting Stream 1 (fast feed, pages={pages})...")
            res = auto_sync_fast_feed_task(pages=pages, force=force)
        else:
            limit = max(1, min(500, int(options.get('limit') or 120)))
            self.stdout.write(f"[run_auto_sync] Starting Stream 2 (ongoing sweep, limit={limit})...")
            res = auto_sync_ongoing_sweep_task(limit=limit, force=force)

        status_val = res.get('status', 'unknown')
        self.stdout.write(
            self.style.SUCCESS(
                f"[run_auto_sync] mode={mode} status={status_val} "
                f"created={res.get('created', 0)} updated={res.get('updated', 0)} "
                f"episodes={res.get('episodes', 0)} duration={res.get('duration_seconds', 0)}s "
                f"log_id={res.get('log_id', '')}"
            )
        )
