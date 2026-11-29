import glob
import json
import os
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from core.models import Episode, HeroBannerItem, Movie


def _find_mountpoint(path: Path) -> str:
    """Walk upwards until os.path.ismount() is True (or filesystem root is reached)."""
    current = path
    try:
        current = path.resolve()
    except OSError:
        current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    while current != current.parent and not os.path.ismount(str(current)):
        current = current.parent
    return str(current)


def _disk_free_gb(path: Path):
    """Return free disk space in GB for the nearest existing ancestor directory, or None."""
    target = path
    try:
        target = path.resolve()
    except OSError:
        target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    if not target.exists():
        return None
    try:
        usage = shutil.disk_usage(str(target))
        return round(usage.free / (1024 ** 3), 2)
    except OSError:
        return None


def _is_in_memory_sqlite(db_name_str: str) -> bool:
    s = (db_name_str or '').strip().lower()
    return s == ':memory:' or 'mode=memory' in s or s.startswith('file:memorydb')


class Command(BaseCommand):
    help = 'Read-only diagnostic report for database storage, persistent disk mount, migrations, media paths, and SQLite split-brain detection.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--json',
            action='store_true',
            dest='as_json',
            help='Emit diagnostic report as valid JSON.',
        )

    def handle(self, *args, **options):
        report = self._collect_report()
        if options.get('as_json'):
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            return

        db = report['database']
        mig = report['migrations']
        counts = report['counts']
        storage = report['storage']
        sb = report['split_brain']

        self.stdout.write(self.style.MIGRATE_HEADING('=== MeoPhim Storage & Persistent Disk Diagnostic ==='))
        self.stdout.write(f"DB Engine          : {db['engine']}")
        self.stdout.write(f"DB Path            : {db['path']}")
        self.stdout.write(f"DB Realpath        : {db['realpath']}")
        self.stdout.write(f"DB Exists          : {db['exists']}")
        self.stdout.write(f"DB Size (MB)       : {db['size_mb']}")
        self.stdout.write(f"SQLite Journal Mode: {db['journal_mode']}")
        self.stdout.write(f"DB Dir Writable    : {db['dir_writable']}")
        self.stdout.write(f"DB Mountpoint      : {db['mountpoint']}")
        self.stdout.write(f"Disk Free (GB)     : {db['disk_free_gb']}")
        self.stdout.write('')
        self.stdout.write(f"Pending Migrations : {mig['pending_count']}")
        if mig['pending']:
            self.stdout.write(self.style.WARNING(f"  Pending list     : {', '.join(mig['pending'])}"))
        self.stdout.write('')
        self.stdout.write(
            f"Movies             : total={counts['movies_total']} "
            f"(published={counts['movies_published']}, unpublished={counts['movies_unpublished']})"
        )
        self.stdout.write(f"Episodes           : total={counts['episodes_total']}")
        self.stdout.write(f"Active Hero Banners: {counts['hero_banners_active']}")
        self.stdout.write('')
        self.stdout.write(
            f"MEDIA_ROOT         : {storage['media_root']['resolved']} "
            f"(exists={storage['media_root']['exists']}, writable={storage['media_root']['writable']})"
        )
        self.stdout.write(
            f"HLS_OUTPUT_ROOT    : {storage['hls_output_root']['resolved']} "
            f"(exists={storage['hls_output_root']['exists']}, writable={storage['hls_output_root']['writable']})"
        )
        self.stdout.write('')
        if sb['warning']:
            self.stdout.write(
                self.style.ERROR(
                    'WARNING: SPLIT-BRAIN SQLITE DETECTED! Another db.sqlite3 exists at a different realpath:'
                )
            )
            for other in sb['other_databases']:
                self.stdout.write(
                    self.style.WARNING(
                        f"  - {other['path']} (realpath={other['realpath']}, size_mb={other['size_mb']})"
                    )
                )
        else:
            self.stdout.write(self.style.SUCCESS('Split-Brain Check  : OK (no conflicting db.sqlite3 detected)'))

    def _collect_report(self) -> dict:
        db_cfg = settings.DATABASES.get('default', {})
        engine = str(db_cfg.get('ENGINE', ''))
        raw_name = str(db_cfg.get('NAME', ''))
        is_sqlite = 'sqlite' in engine.lower()
        is_memory = is_sqlite and _is_in_memory_sqlite(raw_name)

        db_path = Path(raw_name) if (is_sqlite and not is_memory and raw_name) else None
        db_realpath = os.path.realpath(str(db_path)) if db_path is not None else raw_name
        db_exists = bool(db_path and db_path.exists())
        db_size_mb = None
        if db_exists:
            try:
                db_size_mb = round(db_path.stat().st_size / (1024 ** 2), 3)
            except OSError:
                db_size_mb = None

        journal_mode = None
        if is_sqlite:
            try:
                with connection.cursor() as cursor:
                    cursor.execute('PRAGMA journal_mode;')
                    row = cursor.fetchone()
                    journal_mode = str(row[0]).lower() if row else None
            except Exception as exc:
                journal_mode = f"error: {exc}"

        if db_path is not None:
            parent_dir = db_path.parent
            dir_writable = os.access(str(parent_dir), os.W_OK) if parent_dir.exists() else False
            mountpoint = _find_mountpoint(parent_dir)
            free_gb = _disk_free_gb(parent_dir)
        else:
            dir_writable = None
            mountpoint = None
            free_gb = None

        # Pending migrations (read-only plan)
        pending_list = []
        pending_error = None
        try:
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            pending_list = [f"{mig.app_label}.{mig.name}" for mig, _backwards in plan]
        except Exception as exc:
            pending_error = str(exc)

        # Counts (read-only ORM queries)
        movies_total = Movie.objects.count()
        movies_published = Movie.objects.filter(is_published=True).count()
        movies_unpublished = Movie.objects.filter(is_published=False).count()
        episodes_total = Episode.objects.count()
        hero_banners_active = HeroBannerItem.objects.filter(is_active=True).count()

        # Media & HLS storage paths
        media_root = Path(settings.MEDIA_ROOT)
        hls_root = Path(getattr(settings, 'HLS_OUTPUT_ROOT', Path(settings.BASE_DIR) / 'static' / 'hls'))
        media_resolved = str(media_root.resolve()) if media_root.exists() else os.path.realpath(str(media_root))
        hls_resolved = str(hls_root.resolve()) if hls_root.exists() else os.path.realpath(str(hls_root))

        # Split-brain check across common SQLite deployment paths
        candidate_paths = [
            str(Path(settings.BASE_DIR) / 'db.sqlite3'),
            '/var/data/meophim/db.sqlite3',
            '/var/data/trumphim/db.sqlite3',
        ]
        try:
            candidate_paths.extend(glob.glob('/mnt/disks/*/db.sqlite3'))
        except OSError:
            pass

        other_databases = []
        seen_realpaths = set()
        active_realpath_norm = os.path.normcase(os.path.realpath(str(db_path))) if db_path is not None else ''
        for cand in candidate_paths:
            cand_path = Path(cand)
            if not cand_path.exists() or not cand_path.is_file():
                continue
            cand_real = os.path.realpath(str(cand_path))
            cand_real_norm = os.path.normcase(cand_real)
            if active_realpath_norm and cand_real_norm == active_realpath_norm:
                continue
            if cand_real_norm in seen_realpaths:
                continue
            seen_realpaths.add(cand_real_norm)
            try:
                size_mb = round(cand_path.stat().st_size / (1024 ** 2), 3)
            except OSError:
                size_mb = None
            other_databases.append({
                'path': str(cand_path),
                'realpath': cand_real,
                'size_mb': size_mb,
            })

        return {
            'database': {
                'engine': engine,
                'path': str(db_path) if db_path is not None else raw_name,
                'realpath': db_realpath,
                'exists': db_exists,
                'is_in_memory': is_memory,
                'size_mb': db_size_mb,
                'journal_mode': journal_mode,
                'dir_writable': dir_writable,
                'mountpoint': mountpoint,
                'disk_free_gb': free_gb,
            },
            'migrations': {
                'pending_count': len(pending_list),
                'pending': pending_list,
                'error': pending_error,
            },
            'counts': {
                'movies_total': movies_total,
                'movies_published': movies_published,
                'movies_unpublished': movies_unpublished,
                'episodes_total': episodes_total,
                'hero_banners_active': hero_banners_active,
            },
            'storage': {
                'media_root': {
                    'configured': str(media_root),
                    'resolved': media_resolved,
                    'exists': media_root.exists(),
                    'writable': os.access(str(media_root), os.W_OK) if media_root.exists() else False,
                },
                'hls_output_root': {
                    'configured': str(hls_root),
                    'resolved': hls_resolved,
                    'exists': hls_root.exists(),
                    'writable': os.access(str(hls_root), os.W_OK) if hls_root.exists() else False,
                },
            },
            'split_brain': {
                'warning': bool(other_databases) and is_sqlite and not is_memory,
                'other_databases': other_databases,
            },
        }
