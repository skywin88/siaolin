from django.db import migrations


def seed_server_1(apps, schema_editor):
    ServerNode = apps.get_model('core', 'ServerNode')
    node = ServerNode.objects.filter(code='server-1').first()
    if not node:
        node = ServerNode.objects.filter(priority=1).first()

    if not node:
        ServerNode.objects.create(
            name='Server 1 (KKPhim)',
            code='server-1',
            server_type='direct_hls',
            display_badge='VIP',
            priority=1,
            is_active=True,
            status='online',
            base_url='https://phimapi.com',
            source_mode='direct',
        )
    else:
        changed = False
        if not node.code:
            node.code = 'server-1'
            changed = True
        if node.priority != 1:
            node.priority = 1
            changed = True
        if not node.is_active:
            node.is_active = True
            changed = True
        if node.status != 'online':
            node.status = 'online'
            changed = True
        if node.server_type != 'direct_hls':
            node.server_type = 'direct_hls'
            changed = True
        if node.display_badge != 'VIP':
            node.display_badge = 'VIP'
            changed = True
        if not node.base_url:
            node.base_url = 'https://phimapi.com'
            changed = True
        if changed:
            node.save()


def unseed_server_1(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0040_remove_servernode_idx_srvnode_act_prio_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_server_1, unseed_server_1),
    ]
