from django.db import migrations


def seed_payment_settings_and_permissions(apps, schema_editor):
    Store = apps.get_model('stores', 'Store')
    CustomUser = apps.get_model('accounts', 'CustomUser')
    PaymentSettings = apps.get_model('finance', 'PaymentSettings')
    WorkerClaim = apps.get_model('finance', 'WorkerClaim')
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    Group = apps.get_model('auth', 'Group')

    default_store = Store.objects.filter(store_id='803').first()

    settings_obj = PaymentSettings.objects.order_by('settings_id').first()
    if settings_obj is None:
        settings_obj = PaymentSettings.objects.create(
            default_collection_store=default_store,
            otp_expiry_minutes=5,
            otp_length=6,
            max_otp_attempts=5,
            worker_poll_interval_seconds=5,
            require_otp_for_single_payment=True,
            auto_generate_receipt=True,
            require_signatures_for_auto_receipt=True,
            enable_manual_receipt_upload=False,
            cash_officer_visibility_mode='SHOW_DISABLED',
            strict_cash_officer_assignment=True,
            allow_self_signature_setup=True,
        )
    elif settings_obj.default_collection_store is None and default_store is not None:
        settings_obj.default_collection_store = default_store
        settings_obj.save(update_fields=['default_collection_store'])

    # Initialize default preferred collection store (803) for existing users without one
    if default_store is not None:
        CustomUser.objects.filter(preferred_collection_store__isnull=True).update(
            preferred_collection_store=default_store
        )

    # Backfill existing Approved unpaid bundles with the worker's effective collection store
    for claim in WorkerClaim.objects.select_related(
        'worker__preferred_collection_store',
        'worker__secondary_collection_store',
    ).filter(status='Approved', assigned_cash_office__isnull=True):
        target_store = (
            claim.worker.secondary_collection_store
            or claim.worker.preferred_collection_store
            or settings_obj.default_collection_store
        )
        if target_store is not None:
            claim.assigned_cash_office = target_store
            claim.save(update_fields=['assigned_cash_office'])

    # Ensure custom finance payment permissions exist and assign worker permission to Technician
    payment_ct, _ = ContentType.objects.get_or_create(
        app_label='finance',
        model='payment',
    )
    perm_transfer, _ = Permission.objects.get_or_create(
        codename='can_transfer_payments',
        content_type=payment_ct,
        defaults={'name': 'Can transfer single bundle payment to another cash officer'},
    )
    perm_worker_view, _ = Permission.objects.get_or_create(
        codename='can_view_worker_payments',
        content_type=payment_ct,
        defaults={'name': 'Can view worker payment status and OTP'},
    )
    perm_manage_settings, _ = Permission.objects.get_or_create(
        codename='manage_payment_settings',
        content_type=payment_ct,
        defaults={'name': 'Can manage payment and OTP settings'},
    )

    tech_group, _ = Group.objects.get_or_create(name='Technician')
    tech_group.permissions.add(perm_worker_view)
    for tech_user in CustomUser.objects.filter(role__role_name__iexact='Technician'):
        tech_user.groups.add(tech_group)

    for admin_group_name in ('Administrator', 'admin'):
        grp = Group.objects.filter(name=admin_group_name).first()
        if grp:
            grp.permissions.add(perm_transfer, perm_manage_settings)


def reverse_seed(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0012_alter_customuser_options_customuser_has_signature_and_more'),
        ('finance', '0040_alter_payment_options_payment_cash_office_and_more'),
        ('stores', '0018_department_location_approval_throttle_and_more'),
        ('contenttypes', '0001_initial'),
        ('auth', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed_payment_settings_and_permissions, reverse_seed),
    ]
