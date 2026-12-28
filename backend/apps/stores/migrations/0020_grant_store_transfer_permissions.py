from django.db import migrations

GRANTS = {
    'Store Manager': ['can_request_store_transfer'],
    'Administrator': ['can_approve_store_transfer'],
}


def grant(apps, schema_editor):
    from django.contrib.auth.management import create_permissions
    app_config = apps.get_app_config('stores')
    app_config.models_module = True
    create_permissions(app_config, apps=apps, verbosity=0)
    app_config.models_module = None

    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    for group_name, codenames in GRANTS.items():
        group = Group.objects.filter(name=group_name).first()
        if not group:
            continue
        perms = Permission.objects.filter(
            content_type__app_label='stores', codename__in=codenames)
        group.permissions.add(*perms)


def revoke(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    for group_name, codenames in GRANTS.items():
        group = Group.objects.filter(name=group_name).first()
        if not group:
            continue
        perms = Permission.objects.filter(
            content_type__app_label='stores', codename__in=codenames)
        group.permissions.remove(*perms)


class Migration(migrations.Migration):

    dependencies = [
        ('stores', '0019_store_transfer_request'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.RunPython(grant, revoke),
    ]
