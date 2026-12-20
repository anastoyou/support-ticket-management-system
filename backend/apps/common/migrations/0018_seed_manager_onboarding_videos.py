from django.db import migrations

ROLE_NAMES = ['Store Manager', 'Area Manager']

# Higher priority is shown first.
VIDEOS = [
    ('How to create a ticket', 'https://youtu.be/sWmkYfcDCCw', 101),
    ('How to location approve a ticket', 'https://youtu.be/3uBj1TrgK8Q', 100),
]


def seed(apps, schema_editor):
    Role = apps.get_model('accounts', 'Role')
    DashboardUpdate = apps.get_model('common', 'DashboardUpdate')

    roles = list(Role.objects.filter(role_name__in=ROLE_NAMES))
    if not roles:
        # An update without roles is shown to every role, so on a database
        # without these roles (fresh install, tests) create nothing.
        return

    for title, video_url, priority in VIDEOS:
        update, created = DashboardUpdate.objects.get_or_create(
            video_url=video_url,
            new_user_days=4,
            defaults={
                'title': title,
                'is_vertical': True,
                'priority': priority,
            },
        )
        if created:
            update.roles.set(roles)


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0017_dashboardupdate_new_user_days'),
        ('accounts', '0013_alter_customuser_options_and_more'),
    ]

    operations = [
        # Reverse is a no-op: admins may have edited these rows.
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
