import uuid
from django.db import migrations


def create_default_appearance_config(apps, schema_editor):
    SiteAppearanceConfig = apps.get_model('core', 'SiteAppearanceConfig')
    SpotlightConfig = apps.get_model('core', 'SpotlightConfig')
    CommunitySectionConfig = apps.get_model('core', 'CommunitySectionConfig')

    if not SiteAppearanceConfig.objects.exists():
        SiteAppearanceConfig.objects.create(
            theme_preset='midnight_slate',
            bg_base='#191b24',
            bg_surface='#222533',
            bg_elevated='#2a2e40',
            border_subtle='rgba(255, 255, 255, 0.08)',
            accent='#ff5e1a',
            login_mode='custom_backdrop',
            login_backdrop_url='',
            login_overlay_darkness=0.65,
            is_active=True,
        )

    if not SpotlightConfig.objects.exists():
        SpotlightConfig.objects.create(
            section_title='Tiêu Điểm Điện Ảnh',
            mode='manual_curated',
            selected_genre='',
            movie_ids=[],
            is_active=True,
            position_order=1,
        )

    if not CommunitySectionConfig.objects.exists():
        CommunitySectionConfig.objects.create(
            is_enabled=True,
            time_range='7d',
            pinned_review_ids=[],
            filtered_keywords=[],
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_communitysectionconfig_siteappearanceconfig_and_more'),
    ]

    operations = [
        migrations.RunPython(create_default_appearance_config, noop_reverse),
    ]
