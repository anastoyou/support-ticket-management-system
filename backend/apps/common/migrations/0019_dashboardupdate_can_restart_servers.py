from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0018_seed_manager_onboarding_videos'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='dashboardupdate',
            options={
                'ordering': ['-priority', '-created_at'],
                'permissions': [
                    ('can_use_ai', 'Can use AI / Connect with Claude'),
                    ('can_restart_servers', 'Can restart the app server and database'),
                ],
                'verbose_name': 'Dashboard Update',
                'verbose_name_plural': 'Dashboard Updates',
            },
        ),
    ]
