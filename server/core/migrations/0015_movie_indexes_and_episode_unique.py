from django.db import migrations, models


def _deduplicate_episodes(apps, schema_editor):
    Episode = apps.get_model('core', 'Episode')
    # Normalize nullable fields before applying unique constraint
    Episode.objects.filter(season__isnull=True).update(season=1)
    Episode.objects.filter(number__isnull=True).update(number=1)
    Episode.objects.filter(server_name__isnull=True).update(server_name='Vietsub #1')

    # Backfill existing crawler-generated episodes on unlocked movies to is_manual=False
    crawler_servers = [
        'Vietsub',
        'Máy Chủ Dự Phòng',
        'Thuyết Minh',
        'Thuyết Minh Dự Phòng',
        'Lồng Tiếng',
        'Lồng Tiếng Dự Phòng',
        'Trailer Phim',
    ]
    Episode.objects.filter(
        movie__lock_metadata=False,
        server_name__in=crawler_servers,
        is_manual=True,
    ).update(is_manual=False)

    seen = {}
    duplicate_ids = []
    # Order so manual episodes and newer episodes come first and are preserved
    for ep in Episode.objects.all().order_by('-is_manual', '-createdAt').iterator():
        key = (ep.movie_id, ep.season or 1, ep.number or 1, (ep.server_name or 'Vietsub #1').strip())
        if key in seen:
            duplicate_ids.append(ep._id)
        else:
            seen[key] = ep._id

    if duplicate_ids:
        for i in range(0, len(duplicate_ids), 500):
            Episode.objects.filter(_id__in=duplicate_ids[i:i + 500]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0014_alter_movie_slug_and_more'),
    ]

    operations = [
        migrations.RunPython(_deduplicate_episodes, reverse_code=migrations.RunPython.noop),
        migrations.AddIndex(
            model_name='movie',
            index=models.Index(fields=['-views', '-rating'], name='idx_movie_views_rating'),
        ),
        migrations.AddIndex(
            model_name='movie',
            index=models.Index(fields=['isMovie', '-views', '-createdAt'], name='idx_movie_type_views_created'),
        ),
        migrations.AddIndex(
            model_name='movie',
            index=models.Index(fields=['status', '-createdAt'], name='idx_movie_status_created'),
        ),
        migrations.AddIndex(
            model_name='movie',
            index=models.Index(fields=['-updatedAt'], name='idx_movie_updated_at'),
        ),
        migrations.AddConstraint(
            model_name='episode',
            constraint=models.UniqueConstraint(
                fields=('movie', 'season', 'number', 'server_name'),
                name='uniq_episode_movie_season_num_server',
            ),
        ),
    ]
