# Generated manually to purge manual pin badges ('GHIM THỦ CÔNG')

from django.db import migrations


def purge_manual_pin_badges(apps, schema_editor):
    """
    Purge 100% of 'GHIM THỦ CÔNG' / 'ghim thủ công' from HeroBannerItem and Movie.
    Handles exact match, case-insensitive match, and direct python iteration
    to bypass SQLite unicode limitation for Vietnamese diacritics.
    """
    HeroBannerItem = apps.get_model('core', 'HeroBannerItem')
    # 1. Update using standard ORM query filters
    HeroBannerItem.objects.filter(badge_text='GHIM THỦ CÔNG').update(badge_text='')
    HeroBannerItem.objects.filter(badge_text__icontains='ghim thủ công').update(badge_text='')
    HeroBannerItem.objects.filter(badge_text__iexact='GHIM THỦ CÔNG').update(badge_text='')

    # 2. Comprehensive Python-level sweep across all HeroBannerItem instances
    for item in HeroBannerItem.objects.all():
        if item.badge_text and 'ghim thủ công' in item.badge_text.strip().lower():
            item.badge_text = ''
            item.save(update_fields=['badge_text'])

    # 3. Sweep Movie text fields if any contain 'ghim thủ công'
    Movie = apps.get_model('core', 'Movie')
    text_fields = ['name', 'origin_name', 'quality_status', 'genres']
    for movie in Movie.objects.all():
        modified = False
        update_cols = []
        for f in text_fields:
            val = getattr(movie, f, None)
            if val and 'ghim thủ công' in str(val).lower():
                cleaned = str(val).replace('GHIM THỦ CÔNG', '').replace('ghim thủ công', '').strip()
                setattr(movie, f, cleaned)
                modified = True
                update_cols.append(f)
        if modified:
            movie.save(update_fields=update_cols)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0032_herobanneritem_hero_backdrop_url_and_more'),
    ]

    operations = [
        migrations.RunPython(
            purge_manual_pin_badges,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
