"""
Management command to create a safe, compressed database backup (SQLite or PostgreSQL)
and optionally upload it to Cloudflare R2 / AWS S3 with an automatic retention policy.

Usage:
    python manage.py backup_database
    python manage.py backup_database --compress --retention 14
    python manage.py backup_database --upload-r2
"""

import os
import sys
import gzip
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Safely backup the active database (SQLite or PostgreSQL) with gzip compression and optional R2/S3 upload.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--output-dir',
            type=str,
            default=os.path.join(settings.BASE_DIR, 'backups'),
            help='Directory path where backups are stored (default: server/backups/)'
        )
        parser.add_argument(
            '--compress',
            action='store_true',
            default=True,
            help='Gzip compress the backup file (default: True)'
        )
        parser.add_argument(
            '--retention',
            type=int,
            default=7,
            help='Number of days to keep local backups before automatic deletion (default: 7)'
        )
        parser.add_argument(
            '--upload-r2',
            action='store_true',
            default=False,
            help='Upload the backup to Cloudflare R2 / AWS S3'
        )

    def handle(self, *args, **options):
        output_dir = Path(options['output_dir'])
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        compress = options['compress']
        retention_days = options['retention']
        upload_r2 = options['upload_r2']

        self.stdout.write(self.style.NOTICE(f"[*] Starting MeoPhim database backup at {timestamp}..."))

        db_settings = settings.DATABASES['default']
        engine = db_settings.get('ENGINE', '')
        is_postgres = 'postgresql' in engine

        backup_file = None

        if is_postgres:
            # PostgreSQL backup via pg_dump
            db_name = db_settings.get('NAME')
            db_user = db_settings.get('USER')
            db_host = db_settings.get('HOST', 'localhost')
            db_port = str(db_settings.get('PORT', 5432))
            db_password = db_settings.get('PASSWORD', '')

            raw_file = output_dir / f"meophim_backup_{timestamp}.sql"
            env = os.environ.copy()
            if db_password:
                env['PGPASSWORD'] = db_password

            cmd = [
                'pg_dump',
                '-h', db_host,
                '-p', db_port,
                '-U', db_user,
                '-F', 'c',  # Custom binary format (fast & flexible)
                '-b',
                '-v',
                '-f', str(raw_file),
                db_name
            ]

            try:
                self.stdout.write(f"Executing pg_dump for database '{db_name}'...")
                res = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
                backup_file = raw_file
            except (subprocess.SubprocessError, FileNotFoundError) as e:
                raise CommandError(f"[!] pg_dump failed: {e}")
        else:
            # SQLite atomic backup using native sqlite3 online backup API
            sqlite_path = Path(db_settings.get('NAME'))
            if not sqlite_path.is_file():
                raise CommandError(f"[!] SQLite database not found at {sqlite_path}")

            raw_file = output_dir / f"meophim_backup_{timestamp}.sqlite3"
            self.stdout.write(f"Performing online SQLite atomic backup from {sqlite_path.name}...")

            try:
                # sqlite3.backup ensures ACID consistency even while active writes occur
                src_conn = sqlite3.connect(str(sqlite_path))
                dst_conn = sqlite3.connect(str(raw_file))
                try:
                    src_conn.backup(dst_conn, pages=100)
                finally:
                    dst_conn.close()
                    src_conn.close()
                backup_file = raw_file
            except Exception as e:
                raise CommandError(f"[!] SQLite atomic backup failed: {e}")

        # Restrict permissions on backup artifact (0o600)
        try:
            os.chmod(backup_file, 0o600)
        except OSError:
            pass

        # Compression step
        final_file = backup_file
        if compress and backup_file.exists():
            gz_file = backup_file.with_suffix(backup_file.suffix + '.gz')
            self.stdout.write(f"Compressing backup to {gz_file.name}...")
            try:
                with open(backup_file, 'rb') as f_in:
                    with gzip.open(gz_file, 'wb', compresslevel=9) as f_out:
                        shutil.copyfileobj(f_in, f_out)
                backup_file.unlink()  # remove uncompressed file
                final_file = gz_file
            except Exception as e:
                self.stderr.write(self.style.WARNING(f"[!] Gzip compression failed ({e}), keeping raw file."))
                final_file = backup_file

        try:
            os.chmod(final_file, 0o600)
        except OSError:
            pass

        file_size_mb = final_file.stat().st_size / (1024 * 1024)
        self.stdout.write(self.style.SUCCESS(
            f"[+] Database backup successfully created: {final_file.name} ({file_size_mb:.2f} MB)"
        ))

        # Upload to Cloudflare R2 / S3 if requested or configured
        if upload_r2 or getattr(settings, 'USE_S3_STORAGE', False):
            self._upload_to_s3(final_file)

        # Retention policy: delete backups older than retention_days
        self._prune_old_backups(output_dir, retention_days)

    def _upload_to_s3(self, file_path: Path):
        """Uploads the backup artifact to Cloudflare R2 or S3 bucket using boto3."""
        endpoint_url = getattr(settings, 'S3_ENDPOINT_URL', '')
        access_key = getattr(settings, 'S3_ACCESS_KEY_ID', '')
        secret_key = getattr(settings, 'S3_SECRET_ACCESS_KEY', '')
        bucket_name = getattr(settings, 'S3_BUCKET_NAME', '')

        if not (access_key and secret_key and bucket_name):
            self.stdout.write(self.style.WARNING(
                "[!] S3 credentials not fully configured in settings. Skipping remote upload."
            ))
            return

        try:
            import boto3
            from botocore.config import Config

            self.stdout.write(f"Uploading {file_path.name} to R2/S3 bucket '{bucket_name}'...")
            session = boto3.session.Session()
            s3_client = session.client(
                's3',
                endpoint_url=endpoint_url if endpoint_url else None,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                config=Config(signature_version='s3v4')
            )

            object_key = f"db_backups/{file_path.name}"
            s3_client.upload_file(str(file_path), bucket_name, object_key)
            self.stdout.write(self.style.SUCCESS(f"[+] Remote backup uploaded: s3://{bucket_name}/{object_key}"))
        except ImportError:
            self.stdout.write(self.style.WARNING("[!] boto3 is not installed. Run `pip install boto3` to enable R2 upload."))
        except Exception as e:
            self.stderr.write(self.style.ERROR(f"[!] Failed to upload backup to R2/S3: {e}"))

    def _prune_old_backups(self, output_dir: Path, retention_days: int):
        """Deletes backup files in output_dir older than retention_days."""
        now = datetime.now().timestamp()
        cutoff = now - (retention_days * 86400)
        pruned_count = 0

        for pattern in ('meophim_backup_*', 'trumphim_backup_*'):
            for file in output_dir.glob(pattern):
                if file.is_file() and file.stat().st_mtime < cutoff:
                    try:
                        file.unlink()
                        pruned_count += 1
                    except OSError:
                        pass

        if pruned_count > 0:
            self.stdout.write(self.style.NOTICE(
                f"[*] Pruned {pruned_count} old backup file(s) exceeding {retention_days} days retention."
            ))
