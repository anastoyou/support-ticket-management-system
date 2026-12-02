from django.db import migrations


def sync_main_cash_office_and_ready_bundles(apps, schema_editor):
    CustomUser = apps.get_model('accounts', 'CustomUser')
    PaymentSettings = apps.get_model('finance', 'PaymentSettings')
    WorkerClaim = apps.get_model('finance', 'WorkerClaim')

    settings_obj = PaymentSettings.objects.order_by('settings_id').first()
    if not settings_obj or not settings_obj.default_collection_store_id:
        return

    default_store_id = settings_obj.default_collection_store_id

    # Migrate all users' first store (preferred_collection_store) to Main Cash Office,
    # keeping each technician's manually assigned secondary_collection_store untouched.
    CustomUser.objects.exclude(preferred_collection_store_id=default_store_id).update(
        preferred_collection_store_id=default_store_id
    )

    # Ensure any untransferred Approved bundles missing assigned_cash_office pick up
    # their secondary store (if set) or Main Cash Office.
    untransferred_qs = (
        WorkerClaim.objects
        .select_related('worker')
        .filter(
            status='Approved',
            assigned_cash_office__isnull=True,
            last_transferred_at__isnull=True,
            assigned_cash_officer__isnull=True,
            transfer_logs__isnull=True,
        )
    )
    for claim in untransferred_qs:
        target_store_id = None
        if claim.worker_id:
            target_store_id = (
                claim.worker.secondary_collection_store_id
                or claim.worker.preferred_collection_store_id
            )
        target_store_id = target_store_id or default_store_id
        if target_store_id:
            claim.assigned_cash_office_id = target_store_id
            claim.save(update_fields=['assigned_cash_office'])


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0042_paymentsettings_allow_main_cash_office_override'),
    ]

    operations = [
        migrations.RunPython(sync_main_cash_office_and_ready_bundles, migrations.RunPython.noop),
    ]
