# Generated manually for Phase 2A Pluggable Provider Adapter Architecture

import uuid
from urllib.parse import urlparse

import django.db.models.deletion
from django.db import migrations, models


def backfill_server_node_adapters(apps, schema_editor):
    ServerNode = apps.get_model('core', 'ServerNode')

    kkphim_hosts = {
        'phimapi.com',
        'www.phimapi.com',
        'kkphim.com',
        'www.kkphim.com',
        'kkphim.vip',
        'www.kkphim.vip',
        'kkphimapi.com',
    }

    nodes = list(ServerNode.objects.all().order_by('priority', 'createdAt'))
    to_update = []
    has_primary = any(getattr(n, 'is_primary_metadata', False) for n in nodes)

    for node in nodes:
        changed = False
        base_url = str(getattr(node, 'base_url', '') or '').strip()
        host = (urlparse(base_url).hostname or '').strip().lower().rstrip('.') if base_url else ''
        code = str(getattr(node, 'code', '') or '').strip().lower()
        cur_adapter = str(getattr(node, 'adapter_type', '') or 'auto').strip().lower()

        if cur_adapter in ('', 'auto'):
            if host in kkphim_hosts or (code == 'server-1' and not host):
                node.adapter_type = 'kkphim_v3'
                if not node.image_base_url:
                    node.image_base_url = 'https://phimimg.com'
                if node.image_orientation_mode in ('', 'auto'):
                    node.image_orientation_mode = 'kkphim_inverted'
                if node.hls_ad_filter_profile in ('', 'auto'):
                    node.hls_ad_filter_profile = 'kkphim'
                changed = True
            elif host and ('ophim' in host):
                node.adapter_type = 'ophim_v1'
                if not node.image_base_url:
                    node.image_base_url = 'https://img.ophim.live/uploads/movies'
                if node.image_orientation_mode in ('', 'auto'):
                    node.image_orientation_mode = 'standard'
                if node.hls_ad_filter_profile in ('', 'auto'):
                    node.hls_ad_filter_profile = 'none'
                changed = True
            elif host and ('nguonc' in host):
                node.adapter_type = 'nguonc_v1'
                if node.image_orientation_mode in ('', 'auto'):
                    node.image_orientation_mode = 'standard'
                if node.hls_ad_filter_profile in ('', 'auto'):
                    node.hls_ad_filter_profile = 'none'
                changed = True

        if changed:
            to_update.append(node)

    if not has_primary and nodes:
        primary_candidate = next((n for n in nodes if n.is_active), None) or nodes[0]
        primary_candidate.is_primary_metadata = True
        if primary_candidate not in to_update:
            to_update.append(primary_candidate)

    if to_update:
        ServerNode.objects.bulk_update(
            to_update,
            fields=[
                'adapter_type',
                'image_base_url',
                'image_orientation_mode',
                'hls_ad_filter_profile',
                'is_primary_metadata',
            ],
            batch_size=100,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0042_episode_audio_type_server_node_and_cleanup'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='advertisement',
            options={'ordering': ['sort_order', '-priority', '-createdAt', '-_id']},
        ),
        migrations.AlterField(
            model_name='crawllog',
            name='status',
            field=models.CharField(
                choices=[
                    ('running', 'Đang cào'),
                    ('success', 'Thành công'),
                    ('partial', 'Hoàn tất một phần'),
                    ('failed', 'Thất bại'),
                ],
                db_index=True,
                default='running',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='servernode',
            name='adapter_type',
            field=models.CharField(
                choices=[
                    ('auto', 'Tự động nhận diện'),
                    ('kkphim_v3', 'KKPhim / PhimAPI v3'),
                    ('ophim_v1', 'OPhim v1'),
                    ('nguonc_v1', 'NguonC v1'),
                    ('generic_json', 'Generic JSON API (Tùy chỉnh)'),
                    ('manual', 'Thủ công (Không tự động cào)'),
                ],
                db_index=True,
                default='auto',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='servernode',
            name='allowed_hosts',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='servernode',
            name='hls_ad_filter_profile',
            field=models.CharField(
                choices=[
                    ('auto', 'Tự động theo Adapter'),
                    ('kkphim', 'Bộ lọc QC KKPhim'),
                    ('none', 'Không lọc (Nguyên bản)'),
                ],
                default='auto',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='servernode',
            name='image_base_url',
            field=models.URLField(blank=True, default='', max_length=500),
        ),
        migrations.AddField(
            model_name='servernode',
            name='image_orientation_mode',
            field=models.CharField(
                choices=[
                    ('auto', 'Tự động theo Adapter'),
                    ('standard', 'Chuẩn (poster dọc 2:3, thumb ngang 16:9)'),
                    ('kkphim_inverted', 'KKPhim (thumb dọc, poster ngang)'),
                ],
                default='auto',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='servernode',
            name='is_primary_metadata',
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name='servernode',
            name='provider_config',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name='ExternalMovieMapping',
            fields=[
                ('_id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False, unique=True)),
                ('external_slug', models.CharField(db_index=True, max_length=255)),
                ('external_id', models.CharField(blank=True, db_index=True, default='', max_length=255)),
                ('source_modified_at', models.DateTimeField(blank=True, null=True)),
                ('last_synced_at', models.DateTimeField(blank=True, null=True)),
                (
                    'sync_status',
                    models.CharField(
                        choices=[
                            ('OK', 'Đồng bộ thành công'),
                            ('INCOMPLETE', 'Thiếu tập'),
                            ('FAILED', 'Lỗi đồng bộ'),
                            ('PENDING', 'Chờ xử lý'),
                            ('TRAILER_ONLY', 'Chỉ có trailer'),
                            ('NOT_FOUND', 'Không tồn tại trên nguồn'),
                        ],
                        db_index=True,
                        default='PENDING',
                        max_length=24,
                    ),
                ),
                ('episode_count', models.IntegerField(default=0)),
                ('consecutive_unchanged_sweeps', models.PositiveSmallIntegerField(default=0)),
                ('last_error', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'movie',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='external_mappings',
                        to='core.movie',
                    ),
                ),
                (
                    'server_node',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='movie_mappings',
                        to='core.servernode',
                    ),
                ),
            ],
            options={
                'db_table': 'external_movie_mappings',
                'ordering': ['-updated_at'],
            },
        ),
        migrations.AddIndex(
            model_name='externalmoviemapping',
            index=models.Index(fields=['server_node', 'sync_status'], name='idx_extmap_node_status'),
        ),
        migrations.AddIndex(
            model_name='externalmoviemapping',
            index=models.Index(fields=['movie', 'sync_status'], name='idx_extmap_movie_status'),
        ),
        migrations.AddConstraint(
            model_name='externalmoviemapping',
            constraint=models.UniqueConstraint(fields=('server_node', 'external_slug'), name='uniq_extmap_node_slug'),
        ),
        migrations.AddConstraint(
            model_name='externalmoviemapping',
            constraint=models.UniqueConstraint(fields=('movie', 'server_node'), name='uniq_extmap_movie_node'),
        ),
        migrations.RunPython(backfill_server_node_adapters, migrations.RunPython.noop),
    ]
