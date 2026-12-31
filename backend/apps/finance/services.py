import secrets
from datetime import timedelta
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.core.exceptions import ValidationError
from decimal import Decimal

from .models import (
    WorkerClaim, Expense, Ledger, LedgerGroup, LedgerBatch,
    ApprovalWorkflow, ApprovalStep, ApprovalInstance,
    AuditEvent, Payment, PaymentSettings, BundleTransferLog, BundlePaymentOTP, Vendor
)
from .receipt_generator import generate_signed_payment_receipt_image
from apps.accounts.models import Role, CustomUser
from apps.stores.models import Store
from apps.maintenance.drafts import is_record_draft, draft_block_message


def create_audit_event(entity_name, entity_id, action, actor=None, payload=None, ip_address=None):
    """
    Creates an immutable audit record for financial transactions.
    """
    return AuditEvent.objects.create(
        entity_name=str(entity_name),
        entity_id=str(entity_id),
        action=action,
        actor=actor,
        payload=payload or {},
        ip_address=ip_address
    )


def _is_finance_admin(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.lower().strip()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    if role_name in ('administrator', 'admin'):
        return True
    try:
        return any(
            g.lower().strip() in ('administrator', 'admin')
            for g in user.groups.values_list('name', flat=True)
        )
    except Exception:
        return False


AI_REMARK_FIELDS = ('is_ai_remark', 'ref_remark', 'ai_remark_at')


def can_see_ai_remarks(user):
    """
    Who may see the AI generated remark marker and the original (reference) remark.

    Must match the frontend's hasPermission() (frontend/src/hooks/usePermission.ts) exactly, so
    the server never sends these fields to someone the screen would hide them from, or the
    reverse: superuser, OR role named 'Administrator', OR the permission (directly or via the
    role's group; the frontend's list comes from user.get_all_permissions(), as has_perm does).
    """
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (getattr(role_obj, 'role_name', None) or '').lower()
    if role_name == 'administrator':
        return True
    return user.has_perm('finance.can_see_ai_generated_remarks')


def _is_cash_officer_capable(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if _is_finance_admin(user):
        return True
    if user.has_perm('finance.single_payment_process'):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.lower().strip()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    return role_name in ('cash office', 'cash officer', 'cashier')


def _is_office_admin_or_finance_admin(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if _is_finance_admin(user):
        return True
    if user.has_perm('finance.mark_credit_expense'):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.lower().strip()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    if role_name in ('office administrator', 'office admin'):
        return True
    try:
        return any(
            g.lower().strip() in ('office administrator', 'office admin')
            for g in user.groups.values_list('name', flat=True)
        )
    except Exception:
        return False


def is_credit_claim(bundle):
    """
    Returns True if `bundle` is an Office Administrator Credit Bill bundle.
    Credit Bill bundles can ONLY be settled at the Main Cash Office (`default_collection_store`).
    """
    if not bundle:
        return False
    return bool(getattr(bundle, 'is_credit_bundle', False))


VENDOR_REQUIRED_MESSAGE = "Select a vendor before moving the expense to Credit Bills."


def resolve_credit_vendor(vendor):
    """Return the active Vendor for an id/instance, or raise ValidationError (vendor is required)."""
    if isinstance(vendor, Vendor):
        found = vendor
    else:
        if vendor in (None, '', 'null'):
            raise ValidationError(VENDOR_REQUIRED_MESSAGE)
        try:
            vendor_pk = int(vendor)
        except (TypeError, ValueError):
            raise ValidationError("Invalid vendor selected.")
        found = Vendor.objects.filter(pk=vendor_pk).first()
    if not found or not found.is_active:
        raise ValidationError("Selected vendor does not exist or is inactive.")
    return found


def apply_expense_credit_mark(
    expense,
    actor,
    is_credit=True,
    credit_assigned_to=None,
    ip_address=None,
    create_audit=True,
    vendor=None,
):
    """
    Marks or unmarks an Expense as a Credit Bill and links the responsible Office Administrator
    who will collect the cash from the Main Cash Office. Preserves `expense.worker` as the
    original technician on the ticket. A vendor is required when marking as credit.
    """
    if not expense:
        raise ValidationError("Expense not found.")
    if not actor or getattr(actor, 'is_anonymous', True):
        raise ValidationError("Authentication is required.")

    can_mark = (
        _is_office_admin_or_finance_admin(actor)
        or actor.has_perm('finance.approve_expense')
        or actor.has_perm('finance.approve_expense', expense)
    )
    if not can_mark:
        raise ValidationError(
            "Only Office Administrators or authorized expense approvers can mark an expense as Credit."
        )

    if getattr(expense, 'is_paid', False):
        raise ValidationError(
            f"Expense #{expense.expense_id} is already Paid and its credit status cannot be modified."
        )
    if getattr(expense, 'is_claimed', False) or getattr(expense, 'claim_id', None) is not None:
        raise ValidationError(
            f"Expense #{expense.expense_id} is already attached to Bundle #{expense.claim_id}. Remove it from the bundle before changing credit status."
        )

    now = timezone.now()
    if is_credit:
        credit_vendor = resolve_credit_vendor(vendor)
        target_user = actor
        if credit_assigned_to not in (None, '', 'null'):
            if isinstance(credit_assigned_to, CustomUser):
                target_user = credit_assigned_to
            else:
                try:
                    parsed_uid = int(credit_assigned_to)
                except (TypeError, ValueError):
                    raise ValidationError(
                        "Invalid Office Staff user selected for credit assignment.")
                target_user = CustomUser.objects.filter(
                    pk=parsed_uid, is_active=True).first()
                if not target_user:
                    raise ValidationError(
                        "Selected Office Staff user does not exist or is inactive.")

        expense.is_credit = True
        expense.credit_assigned_to = target_user
        expense.credit_marked_by = actor
        expense.credit_marked_at = now
        expense.vendor = credit_vendor
        expense.save(update_fields=[
            'is_credit',
            'credit_assigned_to',
            'credit_marked_by',
            'credit_marked_at',
            'vendor',
        ])
        if create_audit:
            create_audit_event(
                'Expense',
                expense.expense_id,
                'EXPENSE_MARKED_CREDIT',
                actor=actor,
                payload={
                    'is_credit': True,
                    'credit_assigned_to_id': target_user.pk,
                    'credit_assigned_to_name': target_user.full_name or target_user.username,
                    'vendor_id': credit_vendor.vendor_id,
                    'vendor_name': credit_vendor.vendor_name,
                    'original_worker_id': expense.worker_id,
                    'amount': str(expense.amount),
                },
                ip_address=ip_address,
            )
    else:
        prev_assignee_id = expense.credit_assigned_to_id
        prev_vendor_id = expense.vendor_id
        expense.is_credit = False
        expense.credit_assigned_to = None
        expense.credit_marked_by = None
        expense.credit_marked_at = None
        expense.vendor = None
        expense.save(update_fields=[
            'is_credit',
            'credit_assigned_to',
            'credit_marked_by',
            'credit_marked_at',
            'vendor',
        ])
        if create_audit:
            create_audit_event(
                'Expense',
                expense.expense_id,
                'EXPENSE_UNMARKED_CREDIT',
                actor=actor,
                payload={
                    'is_credit': False,
                    'previous_credit_assigned_to_id': prev_assignee_id,
                    'previous_vendor_id': prev_vendor_id,
                    'original_worker_id': expense.worker_id,
                    'amount': str(expense.amount),
                },
                ip_address=ip_address,
            )
    return expense


def resolve_worker_collection_store(worker, pay_settings=None):
    """
    Resolves a worker's effective cash collection Store:
    secondary_collection_store -> preferred_collection_store -> PaymentSettings.default_collection_store.
    """
    pay_settings = pay_settings or PaymentSettings.get_settings()
    if worker is not None:
        if getattr(worker, 'secondary_collection_store_id', None):
            return worker.secondary_collection_store
        if getattr(worker, 'preferred_collection_store_id', None):
            return worker.preferred_collection_store
    return pay_settings.default_collection_store


def is_bundle_manually_transferred(bundle):
    """
    Returns True once a bundle has been manually transferred to a specific Cash Office / Officer.
    """
    if not bundle:
        return False
    if getattr(bundle, 'last_transferred_at', None) or getattr(bundle, 'assigned_cash_officer_id', None):
        return True
    prefetched = getattr(bundle, '_prefetched_objects_cache', {})
    if 'transfer_logs' in prefetched:
        return len(prefetched['transfer_logs']) > 0
    if getattr(bundle, 'pk', None):
        return bundle.transfer_logs.exists()
    return False


def assign_default_cash_office_on_approval(
    bundle, pay_settings=None, save=True, force_sync_untransferred=False
):
    """
    Assigns the worker's effective cash collection Store (secondary store first, then
    Main Cash Office) to a ready-for-payment WorkerClaim. Preserves any manual transfer.
    For Credit Bill bundles (`is_credit_bundle=True`), strictly forces Main Cash Office.
    """
    if not bundle or not isinstance(bundle, WorkerClaim):
        return None
    if getattr(bundle, 'status', None) == 'Paid':
        return bundle.assigned_cash_office
    pay_settings = pay_settings or PaymentSettings.get_settings()
    if is_credit_claim(bundle):
        main_store = pay_settings.default_collection_store
        update_fields = []
        if main_store is not None and bundle.assigned_cash_office_id != main_store.store_id:
            bundle.assigned_cash_office = main_store
            update_fields.append('assigned_cash_office')
        if bundle.assigned_cash_officer_id is not None:
            bundle.assigned_cash_officer = None
            update_fields.append('assigned_cash_officer')
        if bundle.last_transferred_at is not None:
            bundle.last_transferred_at = None
            update_fields.append('last_transferred_at')
        if bundle.last_transferred_by_id is not None:
            bundle.last_transferred_by = None
            update_fields.append('last_transferred_by')
        if save and bundle.pk and update_fields:
            bundle.save(update_fields=update_fields)
        return bundle.assigned_cash_office or main_store
    if not force_sync_untransferred and bundle.assigned_cash_office_id is not None:
        return bundle.assigned_cash_office
    if is_bundle_manually_transferred(bundle):
        return bundle.assigned_cash_office
    target_store = resolve_worker_collection_store(
        bundle.worker, pay_settings=pay_settings)
    if target_store is not None and bundle.assigned_cash_office_id != target_store.store_id:
        bundle.assigned_cash_office = target_store
        if save and bundle.pk:
            bundle.save(update_fields=['assigned_cash_office'])
    return bundle.assigned_cash_office or target_store


def assign_cash_office_on_ledger_ready(ledger, pay_settings=None):
    """
    Ensures every untransferred, unpaid bundle in a newly Approved / completed Ledger
    points to its worker's configured cash collecting point (secondary store if set, else
    Main Cash Office).
    """
    if not ledger:
        return 0
    pay_settings = pay_settings or PaymentSettings.get_settings()
    updated = 0
    claims = (
        ledger.bundles
        .select_related(
            'worker',
            'worker__preferred_collection_store',
            'worker__secondary_collection_store',
        )
        .prefetch_related('transfer_logs')
        .all()
    )
    for claim in claims:
        if claim.status == 'Paid' or is_bundle_manually_transferred(claim):
            continue
        prev_id = claim.assigned_cash_office_id
        assign_default_cash_office_on_approval(
            claim,
            pay_settings=pay_settings,
            save=True,
            force_sync_untransferred=True,
        )
        if claim.assigned_cash_office_id != prev_id:
            updated += 1
    return updated


def sync_worker_untransferred_bundles(worker, pay_settings=None):
    """
    Updates untransferred Approved bundles belonging to `worker` so their collecting point
    matches `worker`'s current secondary store (or Main Cash Office if secondary is unset).
    """
    if not worker or not getattr(worker, 'pk', None):
        return 0
    pay_settings = pay_settings or PaymentSettings.get_settings()
    claims = (
        WorkerClaim.objects
        .select_related(
            'worker',
            'worker__preferred_collection_store',
            'worker__secondary_collection_store',
        )
        .filter(
            worker=worker,
            status='Approved',
            last_transferred_at__isnull=True,
            assigned_cash_officer__isnull=True,
            transfer_logs__isnull=True,
        )
    )
    updated = 0
    for claim in claims:
        prev_id = claim.assigned_cash_office_id
        assign_default_cash_office_on_approval(
            claim,
            pay_settings=pay_settings,
            save=True,
            force_sync_untransferred=True,
        )
        if claim.assigned_cash_office_id != prev_id:
            updated += 1
    return updated


def sync_workers_main_cash_office(
    new_store_id, pay_settings=None, sync_untransferred_bundles=True
):
    """
    Migrates all users'/technicians' primary collection store (`preferred_collection_store`)
    to `new_store_id` (Main Cash Office) while preserving each user's manually added
    `secondary_collection_store`. Optionally aligns untransferred Approved bundles whose
    workers do not have a secondary store.
    """
    if not new_store_id:
        return 0
    from apps.accounts.models import CustomUser
    from .serializers import clear_user_summary_cache

    pay_settings = pay_settings or PaymentSettings.get_settings()
    updated_users = (
        CustomUser.objects
        .exclude(preferred_collection_store_id=new_store_id)
        .update(preferred_collection_store_id=new_store_id)
    )
    clear_user_summary_cache()

    if sync_untransferred_bundles:
        untransferred_claims = (
            WorkerClaim.objects
            .select_related(
                'worker',
                'worker__preferred_collection_store',
                'worker__secondary_collection_store',
            )
            .filter(
                status='Approved',
                last_transferred_at__isnull=True,
                assigned_cash_officer__isnull=True,
                transfer_logs__isnull=True,
            )
        )
        for claim in untransferred_claims:
            assign_default_cash_office_on_approval(
                claim,
                pay_settings=pay_settings,
                save=True,
                force_sync_untransferred=True,
            )
    return updated_users


def _get_user_accessible_store_ids(user):
    if not user or getattr(user, 'is_anonymous', True):
        return set()
    prefetched = getattr(user, '_prefetched_objects_cache', {})
    if 'accessible_stores' in prefetched:
        return {s.store_id for s in prefetched['accessible_stores']}
    return set(user.accessible_stores.values_list('store_id', flat=True))


def _is_main_cash_office_actor(user, pay_settings=None):
    """
    Returns True if `user` is an active Cash Officer assigned to the configured
    Main Cash Office (`PaymentSettings.default_collection_store`) while main-office
    override is enabled.
    """
    pay_settings = pay_settings or PaymentSettings.get_settings()
    if not getattr(pay_settings, 'allow_main_cash_office_override', True):
        return False
    main_store_id = getattr(pay_settings, 'default_collection_store_id', None)
    if not main_store_id or not _is_cash_officer_capable(user):
        return False
    return main_store_id in _get_user_accessible_store_ids(user)


def classify_cash_officer_scope(user, pay_settings=None):
    """
    Returns `(is_scoped_cash_officer: bool, is_main_cash_office: bool, user_store_ids: list[str])`.
    - Oversight / admin / management / finance / auditor accounts return `(False, False, [])`.
    - Non-oversight Cash Officer accounts return `True` along with whether their
      `accessible_stores` contains `PaymentSettings.default_collection_store` (Main Cash Office).
    """
    if not user or getattr(user, 'is_anonymous', True):
        return False, False, []
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
        return False, False, []

    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.lower().strip()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    try:
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
    except Exception:
        user_groups_lower = []

    oversight_roles = (
        'management', 'management team', 'administrator', 'admin',
        'office administrator', 'finance', 'accountant', 'accounts', 'auditor'
    )
    if role_name in oversight_roles or any(g in oversight_roles for g in user_groups_lower):
        return False, False, []

    is_explicit_cash_role = role_name in (
        'cash office', 'cash officer', 'cashier')
    has_oversight_perms = (
        user.has_perm('finance.approve_workerclaim')
        or user.has_perm('finance.view_workerclaim')
        or user.has_perm('finance.change_workerclaim')
        or user.has_perm('finance.create_bundle')
        or user.has_perm('finance.submit_bundle')
        or user.has_perm('finance.approve_ledger')
    )
    if not is_explicit_cash_role and has_oversight_perms:
        return False, False, []

    if not _is_cash_officer_capable(user):
        return False, False, []

    pay_settings = pay_settings or PaymentSettings.get_settings()
    user_store_ids = sorted(_get_user_accessible_store_ids(user))
    main_store_id = getattr(pay_settings, 'default_collection_store_id', None)
    is_main_cash_office = bool(
        main_store_id and main_store_id in user_store_ids)
    return True, is_main_cash_office, user_store_ids


def get_cash_officer_allocated_claim_q(user, user_store_ids):
    """
    Returns a Q filter matching bundles currently allocated to `user` or their
    accessible Cash Office stores (plus untransferred default/secondary worker claims
    matching their stores, and claims already settled by/at their Cash Office).
    Credit Bill bundles are strictly restricted to Main Cash Office only.
    """
    q_co = (Q(assigned_cash_officer=user, is_credit_bundle=False)
            | Q(payments__paid_by=user))
    if user_store_ids:
        q_co |= Q(payments__cash_office_id__in=user_store_ids)
        q_co |= Q(
            assigned_cash_officer__isnull=True,
            assigned_cash_office_id__in=user_store_ids,
            is_credit_bundle=False,
        )
        untransferred_q = Q(
            assigned_cash_officer__isnull=True,
            last_transferred_at__isnull=True,
            is_credit_bundle=False,
        )
        q_co |= (
            untransferred_q & (
                Q(worker__secondary_collection_store_id__in=user_store_ids) |
                Q(worker__preferred_collection_store_id__in=user_store_ids)
            )
        )
    return q_co


def get_cash_officer_allocated_claims_qs(user, user_store_ids):
    return WorkerClaim.objects.filter(
        status__in=['Approved', 'Paid']
    ).filter(
        get_cash_officer_allocated_claim_q(user, user_store_ids)
    ).distinct()


def get_bundle_eligible_cash_offices(bundle, pay_settings=None):
    """
    Returns ordered distinct Store objects authorized to settle/transfer `bundle`:
    - Credit Bill bundles (`is_credit_bundle=True`) can ONLY be settled at the Main Cash Office
      (`PaymentSettings.default_collection_store`).
    - Once explicitly transferred to a specific Cash Officer/Office (`assigned_cash_officer` or
      `last_transferred_at`), `bundle.assigned_cash_office` is the direct destination store.
    - Before transfer, BOTH the worker's configured cash offices (`assigned_cash_office`,
      `secondary_collection_store`, `preferred_collection_store`) AND the Main Cash Office
      (`PaymentSettings.default_collection_store`) may settle/transfer.
    """
    if not bundle:
        return []
    pay_settings = pay_settings or PaymentSettings.get_settings()

    if is_credit_claim(bundle):
        return (
            [pay_settings.default_collection_store]
            if getattr(pay_settings, 'default_collection_store_id', None)
            else []
        )

    if getattr(bundle, 'assigned_cash_officer_id', None) or getattr(bundle, 'last_transferred_at', None):
        return [bundle.assigned_cash_office] if getattr(bundle, 'assigned_cash_office', None) else []

    candidates = []
    if getattr(bundle, 'assigned_cash_office', None):
        candidates.append(bundle.assigned_cash_office)
    worker = getattr(bundle, 'worker', None)
    if worker is not None:
        if getattr(worker, 'secondary_collection_store_id', None):
            candidates.append(worker.secondary_collection_store)
        if getattr(worker, 'preferred_collection_store_id', None):
            candidates.append(worker.preferred_collection_store)
    if getattr(pay_settings, 'default_collection_store_id', None):
        candidates.append(pay_settings.default_collection_store)

    seen = set()
    ordered = []
    for st in candidates:
        if st is not None and st.store_id not in seen:
            seen.add(st.store_id)
            ordered.append(st)
    return ordered


def resolve_actor_cash_office_for_bundle(actor, bundle, pay_settings=None):
    """
    Resolves which Store should be recorded on OTP/Payment when `actor` serves `bundle`.
    Prefers an eligible cash office present in `actor.accessible_stores`; if Main Cash Office
    overrides a transferred bundle, records `pay_settings.default_collection_store`.
    Credit Bill bundles strictly record `pay_settings.default_collection_store`.
    """
    pay_settings = pay_settings or PaymentSettings.get_settings()
    if is_credit_claim(bundle):
        return pay_settings.default_collection_store
    eligible = get_bundle_eligible_cash_offices(
        bundle, pay_settings=pay_settings)
    actor_store_ids = _get_user_accessible_store_ids(actor)
    if actor_store_ids and eligible:
        for st in eligible:
            if st.store_id in actor_store_ids:
                return st
    if (
        getattr(pay_settings, 'allow_main_cash_office_override', True)
        and getattr(pay_settings, 'default_collection_store_id', None)
        and pay_settings.default_collection_store_id in actor_store_ids
    ):
        return pay_settings.default_collection_store
    if getattr(bundle, 'assigned_cash_office', None):
        return bundle.assigned_cash_office
    return resolve_worker_collection_store(getattr(bundle, 'worker', None), pay_settings=pay_settings)


def can_user_handle_bundle_payment(user, bundle, pay_settings=None):
    """
    Determines whether `user` is authorized to pay/generate OTP for `bundle`.
    Returns `(allowed: bool, reason: str)`.
    """
    if not user or getattr(user, 'is_anonymous', True):
        return False, "Authentication is required."
    if not bundle:
        return False, "Bundle not found."
    if bundle.status != 'Approved':
        return False, f"Bundle status is '{bundle.status}' (must be 'Approved' / Waiting in CO)."

    pay_settings = pay_settings or PaymentSettings.get_settings()

    if is_credit_claim(bundle):
        main_store = getattr(pay_settings, 'default_collection_store', None)
        if not main_store:
            return (
                False,
                "Main Cash Office (Default Collection Store) is not configured in Payment Settings. Credit Bill bundles can only be collected from the Main Cash Office.",
            )
        if _is_finance_admin(user):
            return True, ""
        if not _is_cash_officer_capable(user):
            return False, "Only Main Cash Office Officers with payment permission can settle Credit Bill bundles."
        user_store_ids = _get_user_accessible_store_ids(user)
        if main_store.store_id not in user_store_ids:
            return (
                False,
                f"Credit Bill bundles can only be collected from Main Cash Office ({main_store.store_id} — {main_store.store_name}).",
            )
        return True, ""

    if _is_finance_admin(user):
        return True, ""

    if not _is_cash_officer_capable(user):
        return False, "Only Cash Officers with payment permission can settle bundles."

    if not pay_settings.strict_cash_officer_assignment:
        return True, ""

    # Main Cash Office (default_collection_store) can override transferred/secondary bundles and pay directly
    if _is_main_cash_office_actor(user, pay_settings=pay_settings):
        return True, ""

    user_store_ids = _get_user_accessible_store_ids(user)
    eligible_stores = get_bundle_eligible_cash_offices(
        bundle, pay_settings=pay_settings)
    eligible_ids = {s.store_id for s in eligible_stores}
    primary_store = eligible_stores[0] if eligible_stores else resolve_worker_collection_store(
        bundle.worker, pay_settings)
    primary_store_id = primary_store.store_id if primary_store else None
    primary_store_name = primary_store.store_name if primary_store else (
        f"Store #{primary_store_id}" if primary_store_id else "Assigned Cash Office"
    )

    if bundle.assigned_cash_officer_id:
        if bundle.assigned_cash_officer_id != user.pk:
            officer = getattr(bundle, 'assigned_cash_officer', None)
            officer_name = (
                (officer.full_name or officer.username)
                if officer
                else f"Officer #{bundle.assigned_cash_officer_id}"
            )
            return False, f"Transferred to {officer_name} ({primary_store_name})."
        if primary_store_id and user_store_ids and primary_store_id not in user_store_ids:
            return False, f"Assigned to {primary_store_name}, which is not in your accessible Cash Offices."
        return True, ""

    if eligible_ids:
        if not user_store_ids:
            return False, f"Assigned to {primary_store_name}. Your account has no Cash Office stores assigned."
        if not (user_store_ids & eligible_ids):
            return False, f"Assigned to {primary_store_name}. You can only settle bundles at your Cash Office stores."

    return True, ""


def can_user_transfer_bundle(user, bundle, pay_settings=None):
    """
    Determines whether `user` may transfer an approved unpaid bundle to another Cash Officer.
    Only Administrators or Cash Officers assigned to the Main Cash Office
    (`PaymentSettings.default_collection_store`) may transfer bundle payments.
    Credit Bill bundles are strictly locked to Main Cash Office and cannot be transferred.
    """
    if not user or getattr(user, 'is_anonymous', True):
        return False, "Authentication is required."
    if not bundle:
        return False, "Bundle not found."
    if is_credit_claim(bundle):
        return False, "Credit Bill bundles can only be collected from the Main Cash Office and cannot be transferred."
    if bundle.status != 'Approved':
        return False, f"Only Approved bundles waiting in Cash Office can be transferred (current status: {bundle.status})."

    if _is_finance_admin(user):
        return True, ""

    pay_settings = pay_settings or PaymentSettings.get_settings()
    is_scoped_co, is_main_co, _ = classify_cash_officer_scope(
        user, pay_settings=pay_settings
    )
    if is_scoped_co and is_main_co:
        return True, ""

    return False, "Only Main Cash Office Cash Officers can transfer bundle payments."


def get_bundle_department_ids(bundle):
    """
    Returns a set of Department IDs associated with `bundle`'s worker
    (falling back to the bundle's ticket/expenses if the worker has no sub_departments).
    """
    dept_ids = set()
    if not bundle:
        return dept_ids
    worker = getattr(bundle, 'worker', None)
    if worker is not None:
        dept_ids.update(
            sd_id for sd_id in worker.sub_departments.values_list('department_id', flat=True)
            if sd_id is not None
        )
    if not dept_ids:
        if getattr(bundle, 'ticket_id', None) and getattr(bundle.ticket, 'department_id', None):
            dept_ids.add(bundle.ticket.department_id)
        for dep_id, sub_dep_id in bundle.expenses.values_list(
            'ticket__department_id',
            'ticket__nature__sub_department__department_id',
        ):
            if dep_id is not None:
                dept_ids.add(dep_id)
            if sub_dep_id is not None:
                dept_ids.add(sub_dep_id)
    return dept_ids


def get_eligible_bundle_collectors(bundle, actor=None):
    """
    Returns active Technicians and Office Administrators in the same department(s) as `bundle.worker`
    who are eligible to collect payment on the worker's behalf.
    For Credit Bill bundles, only active Office Administrators are eligible alternate collectors.
    """
    if is_credit_claim(bundle):
        qs = (
            CustomUser.objects.filter(
                is_active=True,
                role__role_name__icontains='office admin',
            )
            .exclude(pk=getattr(bundle, 'worker_id', None))
        )
        if actor is not None and getattr(actor, 'pk', None):
            qs = qs.exclude(pk=actor.pk)
        return list(
            qs.select_related('role')
            .prefetch_related('sub_departments__department')
            .distinct()
            .order_by('full_name', 'username')
        )

    dept_ids = get_bundle_department_ids(bundle)
    if not dept_ids:
        return []
    qs = (
        CustomUser.objects.filter(
            is_active=True,
            sub_departments__department_id__in=dept_ids,
        )
        .filter(
            Q(role__role_name__icontains='technician') | Q(role__role_name__icontains='office admin')
        )
        .exclude(pk=getattr(bundle, 'worker_id', None))
    )
    if actor is not None and getattr(actor, 'pk', None):
        qs = qs.exclude(pk=actor.pk)
    return list(
        qs.select_related('role')
        .prefetch_related('sub_departments__department')
        .distinct()
        .order_by('full_name', 'username')
    )


def resolve_bundle_collector(bundle, collector_id=None, actor=None):
    """
    Validates and resolves the receiving technician (or Office Administrator for credit bundles) for `bundle`.
    Returns `(collector_user, is_alternate_collector: bool)`.
    """
    if not bundle or not getattr(bundle, 'worker', None):
        raise ValidationError("Bundle worker is missing.")

    if collector_id in (None, '', 'null'):
        return bundle.worker, False

    try:
        parsed_id = int(collector_id)
    except (TypeError, ValueError):
        raise ValidationError("Invalid receiving staff selected.")

    if parsed_id == bundle.worker_id:
        return bundle.worker, False

    collector = (
        CustomUser.objects.select_related('role')
        .prefetch_related('sub_departments')
        .filter(pk=parsed_id, is_active=True)
        .first()
    )
    if not collector:
        raise ValidationError(
            "Selected receiving staff does not exist or is inactive.")

    if actor is not None and getattr(actor, 'pk', None) == collector.pk:
        raise ValidationError(
            "Cash Officer cannot receive payment on behalf of the payee.")

    role_name = (
        collector.role.role_name.lower().strip()
        if getattr(collector, 'role', None) and getattr(collector.role, 'role_name', None)
        else ''
    )

    if is_credit_claim(bundle):
        if 'office admin' not in role_name and not _is_finance_admin(collector):
            raise ValidationError(
                "Credit Bill bundles can only be collected by the assigned Office Administrator (or an authorized Office Administrator)."
            )
        return collector, True

    # Must match get_eligible_bundle_collectors(): Technicians and Office Administrators
    if 'technician' not in role_name and 'office admin' not in role_name:
        raise ValidationError(
            "Only active Technicians or Office Administrators under the same department can receive payment on behalf of the worker."
        )

    worker_dept_ids = get_bundle_department_ids(bundle)
    collector_dept_ids = {
        d_id for d_id in collector.sub_departments.values_list('department_id', flat=True)
        if d_id is not None
    }
    if not worker_dept_ids or not (worker_dept_ids & collector_dept_ids):
        raise ValidationError(
            f"'{collector.full_name or collector.username}' must belong to the same department as the original worker."
        )

    return collector, True


class ApprovalService:
    @staticmethod
    def get_active_workflow(entity_type):
        return ApprovalWorkflow.objects.filter(entity_type=entity_type, is_active=True).first()

    @classmethod
    def start_workflow(cls, entity, actor, ip_address=None):
        """
        Starts the approval workflow for a given entity (WorkerClaim, Ledger, or Expense).
        """
        is_bundle = isinstance(entity, WorkerClaim)
        is_expense = isinstance(entity, Expense)
        wf_entity_type = 'Bundle' if is_bundle else (
            'Expense' if is_expense else 'Ledger')
        audit_entity_name = 'WorkerClaim' if is_bundle else (
            'Expense' if is_expense else 'Ledger')
        entity_pk = getattr(entity, 'claim_id', getattr(
            entity, 'ledger_id', getattr(entity, 'expense_id', entity.pk)))

        if is_expense and entity.expense_type and not entity.expense_type.approve_required:
            entity.approved = True
            entity.approved_by = actor
            entity.save(update_fields=['approved', 'approved_by'])
            create_audit_event(audit_entity_name, entity_pk, 'AUTO_APPROVED', actor=actor, payload={
                               'reason': 'ExpenseType does not require approval'}, ip_address=ip_address)
            return None

        workflow = cls.get_active_workflow(wf_entity_type)

        if not workflow:
            # If no multi-step workflow defined, auto-approve
            if hasattr(entity, 'approved'):
                entity.approved = True
                entity.approved_by = actor
                entity.save(update_fields=['approved', 'approved_by'])
            else:
                entity.status = 'Approved'
                if hasattr(entity, 'approved_by'):
                    entity.approved_by = actor
                entity.save(update_fields=[
                            'status'] + (['approved_by'] if hasattr(entity, 'approved_by') else []))
                if is_bundle:
                    assign_default_cash_office_on_approval(
                        entity, force_sync_untransferred=True)
                elif isinstance(entity, Ledger):
                    assign_cash_office_on_ledger_ready(entity)
            create_audit_event(audit_entity_name, entity_pk, 'AUTO_APPROVED', actor=actor, payload={
                               'reason': 'No active workflow'}, ip_address=ip_address)
            return None

        first_step = workflow.steps.order_by('step_order').first()
        if not first_step:
            if hasattr(entity, 'approved'):
                entity.approved = True
                entity.save(update_fields=['approved'])
            else:
                entity.status = 'Approved'
                entity.save(update_fields=['status'])
                if is_bundle:
                    assign_default_cash_office_on_approval(
                        entity, force_sync_untransferred=True)
                elif isinstance(entity, Ledger):
                    assign_cash_office_on_ledger_ready(entity)
            create_audit_event(audit_entity_name, entity_pk, 'AUTO_APPROVED', actor=actor, payload={
                               'reason': 'Workflow has no steps'}, ip_address=ip_address)
            return None

        # Update entity status to In Review if status field exists
        if hasattr(entity, 'status'):
            entity.status = 'In Review'
            entity.save(update_fields=['status'])

        # Clean up any unhandled pending instances so the workflow starts fresh from the first step (Step 1) while preserving history
        if hasattr(entity, 'approval_instances'):
            entity.approval_instances.filter(status='Pending').delete()

        # Create first approval instance
        instance = ApprovalInstance.objects.create(
            step=first_step,
            claim=entity if is_bundle else None,
            ledger=entity if not is_bundle and not is_expense else None,
            expense=entity if is_expense else None,
            status='Pending'
        )

        create_audit_event(
            audit_entity_name,
            entity_pk,
            'WORKFLOW_STARTED',
            actor=actor,
            payload={'workflow_id': workflow.workflow_id,
                     'step_id': first_step.step_id, 'step_name': first_step.step_name},
            ip_address=ip_address
        )
        return instance

    @classmethod
    def can_user_action_step(cls, actor, step, instance=None, object_perm_pks=None):
        """
        Determines if a user has permission to action an approval step:
        1. Superuser
        2. User-wise: Direct assignment in step.assigned_users (takes priority if configured)
        3. Role-wise: Matching step.assigned_role
        4. Fallback: Only if step has neither assigned_users nor assigned_role

        object_perm_pks: optional callable(perm_name) -> set of target pks the actor has
        object-level permission on. Lists pass it to avoid a permission query per row.
        """
        if not actor or not actor.is_authenticated or not step:
            return False
        if actor.is_superuser:
            return True

        # Check Guardian object-level permission on target instance
        target_entity = None
        perm_name = None
        if instance:
            if instance.claim_id:
                target_entity = instance.claim
                perm_name = 'finance.approve_workerclaim'
            elif instance.expense_id:
                target_entity = instance.expense
                perm_name = 'finance.approve_expense'
            elif instance.ledger_id:
                target_entity = instance.ledger
                perm_name = 'finance.approve_ledger'

        if perm_name and target_entity:
            if object_perm_pks is not None:
                has_object_perm = target_entity.pk in object_perm_pks(perm_name)
            else:
                has_object_perm = actor.has_perm(perm_name, target_entity)
            if has_object_perm:
                return True

        # 1. User-wise: If specific users are assigned to the step, ONLY those assigned users can action it
        assigned_users = list(step.assigned_users.all())
        if assigned_users:
            return any(u.pk == actor.pk for u in assigned_users)

        # 2. Role-wise: If a specific role is assigned to the step, ONLY users with that role can action it
        if step.assigned_role:
            actor_role = getattr(actor, 'role', None)
            if actor_role:
                return actor_role == step.assigned_role or getattr(actor_role, 'pk', None) == step.assigned_role_id
            return False

        # 3. Fallback only if step has NEITHER assigned_users NOR assigned_role
        if perm_name:
            if actor.has_perm(perm_name):
                return True

        actor_role_name = (actor.role.role_name.lower().strip(
        ) if hasattr(actor, 'role') and actor.role else '')
        if actor_role_name in ['administrator', 'admin']:
            return True

        return False

    @classmethod
    def action_step(
        cls,
        instance_id,
        actor,
        action,
        comments=None,
        ledger_group_id=None,
        new_group_name=None,
        mark_as_credit=None,
        credit_assigned_to=None,
        ip_address=None,
        vendor=None,
    ):
        """
        Processes an approval action ('APPROVED', 'REJECTED', 'REWORK') for an ApprovalInstance.
        """
        valid_actions = ['APPROVED', 'REJECTED', 'REWORK']
        if action not in valid_actions:
            raise ValidationError(
                f"Invalid action '{action}'. Must be one of {valid_actions}")

        if action == 'REWORK' and not (comments and str(comments).strip()):
            raise ValidationError(
                "A reason or comment is required when requesting rework.")

        with transaction.atomic():
            instance = ApprovalInstance.objects.select_for_update().get(pk=instance_id)

            if instance.status != 'Pending':
                raise ValidationError(
                    f"Approval instance #{instance_id} is already processed ({instance.status}).")

            if action == 'APPROVED' and instance.expense_id and is_record_draft(instance.expense):
                raise ValidationError(draft_block_message(instance.expense))

            # Check actor permission (User-wise, Guardian object perms, Model perms, or Role)
            step = instance.step
            if not cls.can_user_action_step(actor, step, instance):
                actor_role_name = actor.role.role_name if getattr(
                    actor, 'role', None) else 'None'
                raise ValidationError(
                    f"User '{actor.username}' (role '{actor_role_name}') is not authorized for step '{step.step_name}'."
                )

            instance.action_by = actor
            instance.comments = comments
            instance.actioned_at = timezone.now()

            entity = instance.claim or instance.ledger or instance.expense
            audit_entity_name = 'WorkerClaim' if instance.claim else (
                'Expense' if instance.expense else 'Ledger')
            entity_id = instance.claim_id if instance.claim else (
                instance.expense_id if instance.expense else instance.ledger_id)

            if action == 'APPROVED':
                instance.status = 'Approved'
                instance.save()

                if instance.expense and mark_as_credit is not None:
                    apply_expense_credit_mark(
                        instance.expense,
                        actor=actor,
                        is_credit=bool(mark_as_credit),
                        credit_assigned_to=credit_assigned_to,
                        ip_address=ip_address,
                        create_audit=True,
                        vendor=vendor,
                    )

                # Check if there is a next step
                workflow = step.workflow
                next_step = workflow.steps.filter(
                    step_order__gt=step.step_order).order_by('step_order').first()

                if next_step and not step.is_final_step:
                    # Move to next step
                    ApprovalInstance.objects.create(
                        step=next_step,
                        claim=instance.claim,
                        ledger=instance.ledger,
                        expense=instance.expense,
                        status='Pending'
                    )
                    if hasattr(entity, 'status'):
                        entity.status = 'In Review'
                        entity.save(update_fields=['status'])
                    create_audit_event(
                        audit_entity_name, entity_id, 'APPROVED_STEP', actor=actor,
                        payload={
                            'step_id': step.step_id, 'next_step_id': next_step.step_id, 'comments': comments},
                        ip_address=ip_address
                    )
                else:
                    # Final approval reached
                    if hasattr(entity, 'approved'):
                        entity.approved = True
                        entity.approved_by = actor
                        entity.save(update_fields=['approved', 'approved_by'])
                    else:
                        entity.status = 'Approved'
                        if hasattr(entity, 'approved_by'):
                            entity.approved_by = actor
                        entity.save()
                        if isinstance(entity, WorkerClaim):
                            assign_default_cash_office_on_approval(
                                entity, force_sync_untransferred=True)
                        elif isinstance(entity, Ledger):
                            assign_cash_office_on_ledger_ready(entity)

                        # Auto-complete group in backend if all member ledgers are now approved
                        ledger_obj = instance.ledger or (
                            entity if hasattr(entity, 'ledger_group') else None)
                        if ledger_obj and getattr(ledger_obj, 'ledger_group', None):
                            grp = ledger_obj.ledger_group
                            if grp.ledgers.exclude(status__in=['Approved', 'Paid']).count() == 0:
                                if not grp.is_completed:
                                    grp.is_completed = True
                                    grp.completed_at = timezone.now()
                                    grp.completed_by = actor
                                    grp.save(update_fields=[
                                             'is_completed', 'completed_at', 'completed_by'])

                    create_audit_event(
                        audit_entity_name, entity_id, 'APPROVED_FINAL', actor=actor,
                        payload={'step_id': step.step_id,
                                 'comments': comments},
                        ip_address=ip_address
                    )

            elif action == 'REJECTED':
                instance.status = 'Rejected'
                instance.save()

                if hasattr(entity, 'approved'):
                    entity.approved = False
                    entity.save(update_fields=['approved'])
                elif hasattr(entity, 'status'):
                    entity.status = 'Rejected'
                    if hasattr(entity, 'reject_reason'):
                        entity.reject_reason = comments
                    entity.save()

                if instance.ledger and instance.ledger.ledger_group and instance.ledger.ledger_group.is_completed:
                    instance.ledger.ledger_group.is_completed = False
                    instance.ledger.ledger_group.completed_at = None
                    instance.ledger.ledger_group.completed_by = None
                    instance.ledger.ledger_group.save(
                        update_fields=['is_completed', 'completed_at', 'completed_by'])

                # When a bundle or ledger is rejected, retain tied expenses in the bundle and mark status as Rejected
                if instance.claim:
                    instance.claim.status = 'Rejected'
                    if hasattr(instance.claim, 'reject_reason'):
                        instance.claim.reject_reason = comments
                    instance.claim.save()

                create_audit_event(
                    audit_entity_name, entity_id, 'REJECTED', actor=actor,
                    payload={'step_id': step.step_id, 'comments': comments},
                    ip_address=ip_address
                )

            elif action == 'REWORK':
                instance.status = 'Rework'
                instance.comments = comments
                instance.actioned_at = timezone.now()
                instance.action_by = actor
                instance.save()

                if hasattr(entity, 'approved'):
                    entity.approved = False
                    entity.save(update_fields=['approved'])

                # Remove any other pending instances so the item is cleanly paused in Rework status
                if hasattr(entity, 'approval_instances'):
                    entity.approval_instances.filter(status='Pending').exclude(
                        instance_id=instance.instance_id).delete()

                if hasattr(entity, 'status'):
                    entity.status = 'Rework'
                    if hasattr(entity, 'reject_reason'):
                        entity.reject_reason = comments
                    entity.save()

                # When a bundle has rework requested, update status
                if instance.claim:
                    instance.claim.status = 'Rework'
                    if hasattr(instance.claim, 'reject_reason'):
                        instance.claim.reject_reason = comments
                    instance.claim.save()

                if instance.ledger:
                    if instance.ledger.ledger_group and instance.ledger.ledger_group.is_completed:
                        instance.ledger.ledger_group.is_completed = False
                        instance.ledger.ledger_group.completed_at = None
                        instance.ledger.ledger_group.completed_by = None
                        instance.ledger.ledger_group.save(
                            update_fields=['is_completed', 'completed_at', 'completed_by'])

                    # If group reassignment is specified during Ledger rework
                    if ledger_group_id or (new_group_name and str(new_group_name).strip()):
                        LedgerService.change_ledger_group(
                            ledger_id=instance.ledger.ledger_id,
                            ledger_group_id=ledger_group_id,
                            new_group_name=new_group_name,
                            actor=actor,
                            ip_address=ip_address
                        )
                        instance.ledger.refresh_from_db()

                create_audit_event(
                    audit_entity_name, entity_id, 'REWORK_REQUESTED', actor=actor,
                    payload={'step_id': step.step_id, 'comments': comments},
                    ip_address=ip_address
                )

            instance.refresh_from_db()
            return instance


class BundleService:
    @classmethod
    def create_bundle(cls, worker, expense_ids, period_from=None, period_to=None, remarks=None, created_by=None, ip_address=None):
        """
        Creates a new WorkerClaim (Bundle) containing the specified expense IDs.
        """
        if not expense_ids:
            raise ValidationError(
                "Cannot create a bundle with empty expenses list.")

        if not remarks or not str(remarks).strip():
            raise ValidationError(
                "Bundle remarks are required for creating a bundle.")

        with transaction.atomic():
            expenses = list(
                Expense.objects.select_for_update()
                .prefetch_related('worker', 'credit_assigned_to', 'expense_type')
                .filter(expense_id__in=expense_ids)
            )

            if len(expenses) != len(expense_ids):
                raise ValidationError("One or more expense IDs do not exist.")

            for exp in expenses:
                if is_record_draft(exp):
                    raise ValidationError(draft_block_message(exp))

            credit_flags = {bool(exp.is_credit) for exp in expenses}
            if len(credit_flags) > 1:
                raise ValidationError(
                    "Cannot mix regular worker expenses and Office Credit Bills in the same bundle. Please create separate bundles for worker expenses and credit bills."
                )

            is_credit_bundle = True in credit_flags

            if is_credit_bundle:
                for exp in expenses:
                    if not exp.credit_assigned_to_id:
                        raise ValidationError(
                            f"Credit Expense #{exp.expense_id} does not have an assigned Office Administrator."
                        )
                if not worker:
                    worker = expenses[0].credit_assigned_to
                for exp in expenses:
                    if exp.credit_assigned_to_id != worker.pk:
                        assignee_name = (
                            (exp.credit_assigned_to.full_name or exp.credit_assigned_to.username)
                            if exp.credit_assigned_to else 'another Office Administrator'
                        )
                        target_name = worker.full_name or worker.username
                        raise ValidationError(
                            f"Credit Expense #{exp.expense_id} is assigned to '{assignee_name}', but this Credit Bundle is for '{target_name}'."
                        )
                    if exp.is_claimed or exp.claim_id is not None:
                        raise ValidationError(
                            f"Expense #{exp.expense_id} is already claimed in Bundle {exp.claim_id}."
                        )
                    if not exp.approved and not (exp.expense_type and not exp.expense_type.approve_required):
                        raise ValidationError(
                            f"Expense #{exp.expense_id} is pending approval and cannot be included in a bundle until approved."
                        )
            else:
                if not worker:
                    worker = expenses[0].worker

                for exp in expenses:
                    if exp.worker_id != worker.pk:
                        worker_name = exp.worker.full_name or exp.worker.username if exp.worker else 'another technician'
                        target_name = worker.full_name or worker.username
                        raise ValidationError(
                            f"Expense #{exp.expense_id} belongs to '{worker_name}', but this bundle is for '{target_name}'. A bundle must contain expenses for a single technician."
                        )
                    if exp.is_claimed or exp.claim_id is not None:
                        raise ValidationError(
                            f"Expense #{exp.expense_id} is already claimed in Bundle {exp.claim_id}."
                        )
                    if not exp.approved and not (exp.expense_type and not exp.expense_type.approve_required):
                        raise ValidationError(
                            f"Expense #{exp.expense_id} is pending approval and cannot be included in a bundle until approved."
                        )

            total_amount = sum(exp.amount for exp in expenses)

            expense_dates = [
                exp.expense_date for exp in expenses if exp.expense_date]
            derived_from = min(
                expense_dates) if expense_dates else timezone.now().date()
            derived_to = max(
                expense_dates) if expense_dates else timezone.now().date()

            main_cash_office = (
                PaymentSettings.get_settings().default_collection_store
                if is_credit_bundle else None
            )

            bundle = WorkerClaim.objects.create(
                worker=worker,
                is_credit_bundle=is_credit_bundle,
                assigned_cash_office=main_cash_office,
                total_claimed_amount=total_amount,
                status='Draft',
                period_from=period_from if period_from else derived_from,
                period_to=period_to if period_to else derived_to,
                remarks=remarks,
                submitted_by=created_by
            )

            Expense.objects.filter(expense_id__in=[e.expense_id for e in expenses]).update(
                is_claimed=True, claim=bundle
            )

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'BUNDLE_CREATED', actor=created_by,
                payload={
                    'expense_ids': list(expense_ids),
                    'total_amount': str(total_amount),
                    'is_credit_bundle': is_credit_bundle,
                },
                ip_address=ip_address
            )

            return bundle

    @classmethod
    def update_bundle(cls, bundle_id, expense_ids=None, period_from=None, period_to=None, remarks=None, actor=None, ip_address=None):
        """
        Updates an existing WorkerClaim (Bundle), allowing adding/removing expenses and updating remarks/dates.
        """
        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)

            if bundle.status not in ['Draft', 'Rework', 'Rejected', 'Approved']:
                raise ValidationError(
                    f"Bundle {bundle_id} is in status '{bundle.status}' and cannot be edited.")

            if bundle.ledgers.exists():
                for lg in bundle.ledgers.all():
                    if LedgerService.is_group_completed(lg.ledger_group) or lg.status == 'Paid':
                        raise ValidationError(
                            f"This bundle is attached to Ledger Batch #{lg.ledger_id} which is completed/paid and cannot be modified.")

            if period_from is not None:
                bundle.period_from = period_from if period_from else None
            if period_to is not None:
                bundle.period_to = period_to if period_to else None
            if remarks is not None:
                bundle.remarks = remarks

            if expense_ids is not None:
                if len(expense_ids) == 0:
                    raise ValidationError(
                        "A bundle must contain at least one expense.")

                # Get current expenses linked to this bundle
                current_expenses = list(
                    Expense.objects.select_for_update().filter(claim=bundle))
                current_ids = set(e.expense_id for e in current_expenses)
                target_ids = set(int(eid) for eid in expense_ids)

                to_remove_ids = current_ids - target_ids
                to_add_ids = target_ids - current_ids

                # Remove expenses that are unselected
                if to_remove_ids:
                    Expense.objects.filter(expense_id__in=to_remove_ids, claim=bundle).update(
                        is_claimed=False, claim=None)

                # Add new expenses that are selected
                if to_add_ids:
                    new_expenses = Expense.objects.select_for_update().prefetch_related(
                        'worker', 'credit_assigned_to', 'expense_type'
                    ).filter(expense_id__in=to_add_ids)
                    for exp in new_expenses:
                        if is_record_draft(exp):
                            raise ValidationError(draft_block_message(exp))
                        if bundle.is_credit_bundle:
                            if not exp.is_credit:
                                raise ValidationError(
                                    f"Expense #{exp.expense_id} is a regular worker expense and cannot be added to an Office Credit Bundle."
                                )
                            if exp.credit_assigned_to_id != bundle.worker_id:
                                assignee_name = (
                                    (exp.credit_assigned_to.full_name or exp.credit_assigned_to.username)
                                    if exp.credit_assigned_to else 'another Office Administrator'
                                )
                                target_name = bundle.worker.full_name or bundle.worker.username if bundle.worker else 'Office Administrator'
                                raise ValidationError(
                                    f"Credit Expense #{exp.expense_id} is assigned to '{assignee_name}', but this Credit Bundle is for '{target_name}'."
                                )
                        else:
                            if exp.is_credit:
                                raise ValidationError(
                                    f"Expense #{exp.expense_id} is marked as an Office Credit Bill and cannot be added to a regular worker reimbursement bundle."
                                )
                            if exp.worker_id != bundle.worker_id:
                                worker_name = exp.worker.full_name or exp.worker.username if exp.worker else 'another technician'
                                target_name = bundle.worker.full_name or bundle.worker.username if bundle.worker else 'technician'
                                raise ValidationError(
                                    f"Expense #{exp.expense_id} belongs to '{worker_name}', but this bundle is for '{target_name}'."
                                )
                        if exp.is_claimed and exp.claim_id != bundle.claim_id:
                            raise ValidationError(
                                f"Expense #{exp.expense_id} is already claimed in Bundle {exp.claim_id}.")
                        if not exp.approved and not (exp.expense_type and not exp.expense_type.approve_required):
                            raise ValidationError(
                                f"Expense #{exp.expense_id} is pending approval and cannot be added.")
                    new_expenses.update(is_claimed=True, claim=bundle)

            # Recalculate total claimed amount from all expenses currently linked to bundle
            bundle.total_claimed_amount = sum(
                exp.amount for exp in Expense.objects.filter(claim=bundle))
            bundle.status = 'Draft'
            bundle.approval_instances.filter(
                status='Approved').update(status='Pending')
            bundle.save()

            # Resync any parent ledgers attached to this bundle
            for lg in bundle.ledgers.all():
                bundle_expenses = Expense.objects.filter(
                    claim__in=lg.bundles.all())
                lg.expenses.set(bundle_expenses)
                if lg.status == 'Approved':
                    lg.status = 'Draft'
                    lg.approval_instances.filter(
                        status='Approved').update(status='Pending')
                    lg.save(update_fields=['status'])
                LedgerService.recalculate_ledger_total(lg)

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'BUNDLE_UPDATED', actor=actor,
                payload={'expense_ids': list(expense_ids) if expense_ids is not None else [
                ], 'total_amount': str(bundle.total_claimed_amount), 'status': 'Draft'},
                ip_address=ip_address
            )

            return bundle

    @classmethod
    def assert_bundle_expense_editable(cls, bundle):
        """
        An expense inside a bundle may be edited only while the bundle itself could be edited
        (same rules as update_bundle): not In Review / Paid, and not in a completed or paid ledger.
        """
        if bundle.status not in ['Draft', 'Rework', 'Rejected', 'Approved']:
            raise ValidationError(
                f"Bundle {bundle.claim_id} is '{bundle.status}', so its expenses cannot be edited right now.")
        for lg in bundle.ledgers.all():
            if LedgerService.is_group_completed(lg.ledger_group) or lg.status == 'Paid':
                raise ValidationError(
                    f"Bundle {bundle.claim_id} is in Ledger Batch #{lg.ledger_id}, which is completed/paid, so its expenses cannot be edited.")

    @classmethod
    def sync_after_expense_amount_change(cls, bundle, actor=None, ip_address=None, expense_id=None, old_amount=None, new_amount=None):
        """
        After a bundled expense's amount changes: recalculate the bundle total, send the bundle back
        to Draft for re-approval, and resync / recalculate any ledgers it is in (as update_bundle does).
        """
        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle.pk)
            bundle.total_claimed_amount = sum(
                (exp.amount for exp in Expense.objects.filter(claim=bundle)), Decimal('0.000'))
            bundle.status = 'Draft'
            bundle.approval_instances.filter(
                status='Approved').update(status='Pending')
            bundle.save()

            for lg in bundle.ledgers.all():
                lg.expenses.set(Expense.objects.filter(claim__in=lg.bundles.all()))
                if lg.status == 'Approved':
                    lg.status = 'Draft'
                    lg.approval_instances.filter(
                        status='Approved').update(status='Pending')
                    lg.save(update_fields=['status'])
                LedgerService.recalculate_ledger_total(lg)
                if lg.ledger_group_id:
                    group = lg.ledger_group
                    group.total_amount = sum(
                        (l.total_amount for l in group.ledgers.all()), Decimal('0.000'))
                    group.save(update_fields=['total_amount'])

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'BUNDLE_EXPENSE_AMOUNT_CHANGED', actor=actor,
                payload={
                    'expense_id': expense_id,
                    'old_amount': str(old_amount) if old_amount is not None else None,
                    'new_amount': str(new_amount) if new_amount is not None else None,
                    'total_amount': str(bundle.total_claimed_amount),
                    'status': 'Draft',
                },
                ip_address=ip_address
            )
            return bundle

    @classmethod
    def remove_expense_from_bundle(cls, bundle_id, expense_id, actor=None, ip_address=None):
        """
        Removes an expense from a bundle and resets the bundle status back to 'Draft'.
        """
        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)

            if bundle.status == 'Paid':
                raise ValidationError(
                    f"Bundle #{bundle_id} is already paid and cannot be modified.")

            if bundle.expenses.count() <= 1:
                raise ValidationError(
                    "Cannot remove the only expense. Please delete the Bundle instead.")

            for lg in bundle.ledgers.all():
                if LedgerService.is_group_completed(lg.ledger_group) or lg.status == 'Paid':
                    raise ValidationError(
                        f"Bundle #{bundle_id} is attached to a completed/paid Ledger Batch and cannot be modified.")

            expense = Expense.objects.select_for_update().get(pk=expense_id)
            if expense.claim_id != bundle.claim_id and expense.claim != bundle:
                raise ValidationError(
                    f"Expense #{expense_id} does not belong to Bundle #{bundle_id}.")

            expense.is_claimed = False
            expense.claim = None
            expense.save(update_fields=['is_claimed', 'claim'])

            # If this expense was in any attached ledgers, remove it
            for lg in bundle.ledgers.all():
                if expense in lg.expenses.all():
                    lg.expenses.remove(expense)
                if lg.status == 'Approved':
                    lg.status = 'Draft'
                    lg.approval_instances.filter(
                        status='Approved').update(status='Pending')
                    lg.save(update_fields=['status'])
                LedgerService.recalculate_ledger_total(lg)

            # Recalculate bundle total claimed amount
            remaining_expenses = Expense.objects.filter(claim=bundle)
            bundle.total_claimed_amount = sum(
                e.amount for e in remaining_expenses)
            bundle.status = 'Draft'
            bundle.approval_instances.filter(
                status='Approved').update(status='Pending')
            bundle.save()

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'EXPENSE_REMOVED_FROM_BUNDLE', actor=actor,
                payload={'expense_id': expense_id, 'amount': str(
                    expense.amount), 'new_bundle_status': 'Draft'},
                ip_address=ip_address
            )

            return bundle

    @classmethod
    def delete_bundle(cls, bundle_id, actor=None, ip_address=None):
        """
        Deletes a WorkerClaim (Bundle) and resets all attached expenses back to unclaimed status.
        """
        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)

            if bundle.ledgers.exists():
                raise ValidationError(
                    "This bundle is attached to a ledger batch and cannot be deleted.")

            if bundle.status in ('Approved', 'Paid'):
                raise ValidationError(
                    "Approved or Paid bundles cannot be deleted.")

            # Reset all tied expenses back to their original unclaimed position
            Expense.objects.filter(claim=bundle).update(
                is_claimed=False, claim=None)

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'BUNDLE_DELETED', actor=actor,
                payload={'total_amount': str(bundle.total_claimed_amount)},
                ip_address=ip_address
            )

            bundle.delete()

    @classmethod
    def submit_bundle(cls, bundle_id, actor, ip_address=None):
        """
        Submits a Draft or Rework bundle for multi-step approval.
        """
        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)

            if bundle.status not in ['Draft', 'Rework', 'Rejected']:
                raise ValidationError(
                    f"Bundle {bundle_id} is in status '{bundle.status}' and cannot be submitted.")

            if not bundle.expenses.exists():
                raise ValidationError(
                    f"Cannot submit Bundle #{bundle_id}: No expenses attached to this bundle.")

            bundle.submitted_at = timezone.now()
            bundle.submitted_by = actor
            bundle.status = 'In Review'
            bundle.save()

            ApprovalService.start_workflow(
                bundle, actor, ip_address=ip_address)

            create_audit_event(
                'WorkerClaim', bundle.claim_id, 'BUNDLE_SUBMITTED', actor=actor,
                payload={'total_amount': str(bundle.total_claimed_amount)},
                ip_address=ip_address
            )

            return bundle


class LedgerService:
    @classmethod
    def has_super_permission(cls, user):
        if not user:
            return False
        if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
            return True
        role_name = getattr(getattr(user, 'role', None),
                            'role_name', '').lower().strip()
        if role_name in ('administrator', 'admin'):
            return True
        return user.has_perm('finance.super_permission') or user.has_perm('super_permission')

    @classmethod
    def is_group_completed(cls, group):
        """
        A group is truly completed only when is_completed is True and no child ledger
        remains in a non-approved/non-paid state.
        """
        if not group or not getattr(group, 'is_completed', False):
            return False
        if getattr(group, 'is_paid', False):
            return True
        return not group.ledgers.exclude(status__in=['Approved', 'Paid']).exists()

    @classmethod
    def _ensure_group_editable(cls, group, actor, action_label="modified"):
        if not group:
            return
        if getattr(group, 'is_paid', False):
            raise ValidationError(
                f"Ledger Group '{group.group_name}' is already 'Paid' and cannot be {action_label}.")
        if cls.is_group_completed(group) and not cls.has_super_permission(actor):
            raise ValidationError(
                f"Ledger Group '{group.group_name}' is completed and locked. Only administrators can modify it.")

    @classmethod
    def _reset_ledger_to_draft(cls, ledger):
        """
        Resets a non-paid Ledger batch to 'Draft' and clears stale approval instances
        so it stays in Draft until submitted and approved.
        """
        if not ledger or ledger.status == 'Paid':
            return
        if ledger.status != 'Draft' or ledger.approval_instances.exists():
            ledger.status = 'Draft'
            ledger.approval_instances.all().delete()
            ledger.save(update_fields=['status'])

    @classmethod
    def _reset_group_to_draft(cls, group, reset_all_ledgers=False, update_total=True):
        """
        Clears group completion flags and optionally resets all non-paid ledgers
        in the group back to Draft for re-approval.
        """
        if not group:
            return
        if group.is_completed or group.completed_at is not None or group.completed_by_id is not None:
            group.is_completed = False
            group.completed_at = None
            group.completed_by = None
            group.save(update_fields=['is_completed',
                       'completed_at', 'completed_by'])

        if reset_all_ledgers:
            for l in group.ledgers.select_for_update().exclude(status='Paid'):
                cls._reset_ledger_to_draft(l)

        if update_total:
            group.total_amount = sum(
                (l.total_amount for l in group.ledgers.all()), Decimal('0.000'))
            group.save(update_fields=['total_amount'])

    @classmethod
    def recalculate_ledger_total(cls, ledger):
        """
        Recalculates total_amount of a Ledger batch based on its expenses and/or bundles.
        """
        attached_expenses = list(ledger.expenses.all())
        if attached_expenses:
            total = sum(e.amount for e in attached_expenses)
        else:
            total = sum(b.total_claimed_amount for b in ledger.bundles.all())

        ledger.total_amount = Decimal(str(total))
        ledger.save(update_fields=['total_amount'])
        return total

    @classmethod
    def create_ledger(cls, bundle_ids, created_by, ledger_group_id=None, remarks=None, ip_address=None):
        """
        Creates one or more Ledgers combining multiple approved WorkerClaims (Bundles),
        automatically classified into Ledgers based on active LedgerBatches (by sub_department).
        If any expense belongs to a sub_department not in any active LedgerBatch, raises ValidationError.
        """
        if not bundle_ids:
            raise ValidationError("Cannot create a ledger without bundles.")

        bundle_ids = list(dict.fromkeys(int(bid)
                                        for bid in bundle_ids if bid is not None))

        with transaction.atomic():
            bundles = list(WorkerClaim.objects.select_for_update().filter(
                claim_id__in=bundle_ids))

            if len(bundles) != len(bundle_ids):
                raise ValidationError("One or more bundle IDs do not exist.")

            for b in bundles:
                if b.status != 'Approved':
                    raise ValidationError(
                        f"Bundle #{b.claim_id} is in status '{b.status}'. Only 'Approved' bundles can be added to a Ledger.")
                if b.ledgers.exists():
                    active_ledgers = b.ledgers.exclude(status='Rejected')
                    if active_ledgers.exists():
                        raise ValidationError(
                            f"Bundle #{b.claim_id} is already attached to a Ledger batch and cannot be added to another Ledger.")

            # Lock expense rows first without nullable outer joins (PostgreSQL rejects FOR UPDATE on outer joins)
            list(Expense.objects.select_for_update().filter(
                claim__in=bundles).values_list('pk', flat=True))

            # Load all expenses linked to these bundles with related sub_department details
            expenses = list(Expense.objects.filter(claim__in=bundles).select_related(
                'ticket__nature__sub_department',
                'ticket__department',
                'expense_type',
                'claim'
            ))

            if not expenses:
                raise ValidationError("Selected bundle(s) have no expenses.")

            # Fetch active LedgerBatches with their sub_departments
            batches = list(LedgerBatch.objects.filter(
                active=True).prefetch_related('sub_departments'))
            if not batches:
                raise ValidationError(
                    "No active Ledger Batches found. Please configure Ledger Batches in Finance settings before assembling ledgers.")

            # Map sub_department_id -> LedgerBatch
            subdept_to_batch = {}
            for batch in batches:
                for subdept in batch.sub_departments.all():
                    subdept_to_batch[subdept.sub_department_id] = batch

            # Check every expense and classify
            batch_expenses_map = {}  # batch_id -> {'batch': batch, 'expenses': [], 'bundles': set()}
            unmapped_errors = []

            for exp in expenses:
                sub_dept = None
                if exp.ticket and exp.ticket.nature and exp.ticket.nature.sub_department:
                    sub_dept = exp.ticket.nature.sub_department

                if not sub_dept:
                    unmapped_errors.append(
                        f"Expense #{exp.expense_id} has no associated Sub-Department.")
                    continue

                matching_batch = subdept_to_batch.get(
                    sub_dept.sub_department_id)
                if not matching_batch:
                    unmapped_errors.append(
                        f"Expense #{exp.expense_id} belongs to Sub-Department '{sub_dept.sub_department_name}' which is not assigned to any Ledger Batch."
                    )
                    continue

                if matching_batch.batch_id not in batch_expenses_map:
                    batch_expenses_map[matching_batch.batch_id] = {
                        'batch': matching_batch,
                        'expenses': [],
                        'bundles': set()
                    }

                batch_expenses_map[matching_batch.batch_id]['expenses'].append(
                    exp)
                if exp.claim:
                    batch_expenses_map[matching_batch.batch_id]['bundles'].add(
                        exp.claim)

            if unmapped_errors:
                raise ValidationError(
                    "Cannot assemble ledger: " + " | ".join(unmapped_errors))

            ledger_group = None
            if ledger_group_id:
                try:
                    ledger_group = LedgerGroup.objects.select_for_update().get(pk=ledger_group_id)
                except LedgerGroup.DoesNotExist:
                    raise ValidationError(
                        f"Ledger Group #{ledger_group_id} does not exist.")

            existing_batch_map = {}
            if ledger_group:
                if getattr(ledger_group, 'is_paid', False):
                    raise ValidationError(
                        f"Ledger Group '{ledger_group.group_name}' is already 'Paid' and cannot be modified."
                    )
                group_has_approved = ledger_group.ledgers.filter(
                    status='Approved').exists()
                if (group_has_approved or cls.is_group_completed(ledger_group)) and not cls.has_super_permission(created_by):
                    raise ValidationError(
                        f"Ledger Group '{ledger_group.group_name}' is Approved. Only users with super_permission can add bundles."
                    )
                for l in ledger_group.ledgers.select_for_update().all():
                    if l.ledger_batch_id:
                        existing_batch_map[l.ledger_batch_id] = l

            created_ledgers = []
            for b_id, data in batch_expenses_map.items():
                batch_obj = data['batch']
                batch_exp_list = data['expenses']
                batch_bundle_list = list(data['bundles'])
                batch_total = sum(e.amount for e in batch_exp_list)

                ledger = existing_batch_map.get(b_id)
                if ledger:
                    if ledger.status == 'Paid':
                        raise ValidationError(
                            f"Ledger Batch '{batch_obj.batch_name}' in this group is 'Paid' and cannot be modified."
                        )
                    if ledger.status == 'Approved' and not cls.has_super_permission(created_by):
                        raise ValidationError(
                            f"Ledger Batch '{batch_obj.batch_name}' is Approved. Only users with super_permission can add bundles to an approved ledger."
                        )
                    ledger.expenses.add(*batch_exp_list)
                    ledger.bundles.add(*batch_bundle_list)
                    cls._reset_ledger_to_draft(ledger)
                    cls.recalculate_ledger_total(ledger)
                    created_ledgers.append(ledger)
                else:
                    ledger = Ledger.objects.create(
                        ledger_group=ledger_group,
                        ledger_batch=batch_obj,
                        store=None,
                        created_by=created_by,
                        total_amount=batch_total,
                        status='Draft',
                        remarks=remarks
                    )
                    ledger.bundles.set(batch_bundle_list)
                    ledger.expenses.set(batch_exp_list)

                    create_audit_event(
                        'Ledger', ledger.ledger_id, 'LEDGER_CREATED', actor=created_by,
                        payload={
                            'batch_id': batch_obj.batch_id,
                            'batch_name': batch_obj.batch_name,
                            'bundle_ids': [b.claim_id for b in batch_bundle_list],
                            'expense_ids': [e.expense_id for e in batch_exp_list],
                            'total_amount': str(batch_total)
                        },
                        ip_address=ip_address
                    )
                    created_ledgers.append(ledger)

            Expense.objects.filter(
                pk__in=[e.pk for e in expenses]).update(is_claimed=True)

            if ledger_group:
                cls._reset_group_to_draft(
                    ledger_group, reset_all_ledgers=True, update_total=True)

            return created_ledgers

    @classmethod
    def submit_ledger(cls, ledger_id, actor, ip_address=None):
        """
        Submits a Ledger for approval.
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)

            if ledger.status not in ['Draft', 'Rework', 'Rejected']:
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot be submitted.")

            if not ledger.bundles.exists() and not ledger.expenses.exists():
                raise ValidationError(
                    f"Cannot submit Ledger Batch '{ledger.batch_name}' (#{ledger_id}): Must have at least one claim bundle attached.")

            ledger.status = 'In Review'
            ledger.save()

            ApprovalService.start_workflow(
                ledger, actor, ip_address=ip_address)

            create_audit_event(
                'Ledger', ledger.ledger_id, 'LEDGER_SUBMITTED', actor=actor,
                payload={'total_amount': str(ledger.total_amount)},
                ip_address=ip_address
            )

            return ledger

    @classmethod
    def add_expense(cls, ledger_id, expense_id, actor=None, ip_address=None):
        """
        Adds an approved expense to an editable Ledger batch.
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)
            cls._ensure_group_editable(
                ledger.ledger_group, actor, action_label="modified")
            if ledger.status == 'Paid':
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot be modified.")

            expense = Expense.objects.select_for_update().get(pk=expense_id)
            if is_record_draft(expense):
                raise ValidationError(draft_block_message(expense))
            if ledger.expenses.filter(pk=expense_id).exists():
                raise ValidationError(
                    f"Expense #{expense_id} is already included in Ledger Batch #{ledger_id}.")

            ledger.expenses.add(expense)
            expense.is_claimed = True
            expense.save(update_fields=['is_claimed'])

            if ledger.status == 'Approved':
                ledger.status = 'Draft'
                ledger.approval_instances.filter(
                    status='Approved').update(status='Pending')
                ledger.save(update_fields=['status'])

            cls.recalculate_ledger_total(ledger)
            if ledger.ledger_group:
                cls._reset_group_to_draft(
                    ledger.ledger_group, reset_all_ledgers=False, update_total=True)

            create_audit_event(
                'Ledger', ledger.ledger_id, 'EXPENSE_ADDED', actor=actor,
                payload={'expense_id': expense_id,
                         'amount': str(expense.amount)},
                ip_address=ip_address
            )
            return ledger

    @classmethod
    def remove_expense(cls, ledger_id, expense_id, actor=None, ip_address=None):
        """
        Removes an expense from a Ledger batch and its bundle (if linked).
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)
            cls._ensure_group_editable(
                ledger.ledger_group, actor, action_label="modified")
            if ledger.status == 'Paid':
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot be modified.")

            if ledger.expenses.count() <= 1:
                raise ValidationError(
                    "The only expense cannot be removed directly. Please remove the bundle first, then remove the expense from the bundle.")

            expense = Expense.objects.select_for_update().get(pk=expense_id)

            # Check if this expense is the only expense in its bundle (claim)
            if expense.claim:
                bundle = expense.claim
                if bundle.expenses.count() <= 1:
                    raise ValidationError(
                        "The only expense cannot be removed directly. Please remove the bundle first, then remove the expense from the bundle.")

                # Also prevent removing if it is the only expense of this bundle inside this ledger batch
                ledger_bundle_exp_count = ledger.expenses.filter(
                    claim=bundle).count()
                if ledger_bundle_exp_count <= 1:
                    raise ValidationError(
                        "The only expense cannot be removed directly. Please remove the bundle first, then remove the expense from the bundle.")

                # Unlink expense from its bundle if it belongs to one
                expense.is_claimed = False
                expense.claim = None
                expense.save(update_fields=['is_claimed', 'claim'])

                # Recalculate bundle total claimed amount
                bundle.total_claimed_amount = sum(
                    e.amount for e in Expense.objects.filter(claim=bundle))
                bundle.save(update_fields=['total_claimed_amount'])

            # Remove from direct expenses on ledger if present
            if expense in ledger.expenses.all():
                ledger.expenses.remove(expense)

            if not expense.claim and not expense.ledgers.exists():
                expense.is_claimed = False
                expense.save(update_fields=['is_claimed'])

            # If ledger was approved, reset to Draft for re-approval
            if ledger.status == 'Approved':
                ledger.status = 'Draft'
                ledger.approval_instances.filter(
                    status='Approved').update(status='Pending')
                ledger.save(update_fields=['status'])

            cls.recalculate_ledger_total(ledger)
            if ledger.ledger_group:
                cls._reset_group_to_draft(
                    ledger.ledger_group, reset_all_ledgers=False, update_total=True)

            create_audit_event(
                'Ledger', ledger.ledger_id, 'EXPENSE_REMOVED', actor=actor,
                payload={'expense_id': expense_id,
                         'amount': str(expense.amount)},
                ip_address=ip_address
            )
            return ledger

    @classmethod
    def add_bundle(cls, ledger_id, bundle_id, actor=None, ip_address=None):
        """
        Attaches an approved bundle to an editable Ledger batch.
        Only expenses matching the Ledger's assigned LedgerBatch (sub-departments) will be attached.
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)
            cls._ensure_group_editable(
                ledger.ledger_group, actor, action_label="added")
            if ledger.status == 'Paid':
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot be modified.")
            if ledger.status == 'Approved' and not cls.has_super_permission(actor):
                raise ValidationError(
                    f"Ledger #{ledger_id} is Approved. Only users with super_permission can add bundles to an approved ledger.")

            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            if bundle.status != 'Approved':
                raise ValidationError(
                    f"Bundle {bundle.claim_id} is in status '{bundle.status}'. Only Approved bundles can be added to a Ledger.")

            # If ledger has an assigned LedgerBatch, ALL bundle expenses must belong to its sub-departments
            bundle_expenses = list(Expense.objects.filter(
                claim=bundle).select_related('ticket__nature__sub_department'))
            if not bundle_expenses:
                raise ValidationError(
                    f"Bundle #{bundle.claim_id} has no expenses.")

            if ledger.ledger_batch:
                allowed_sub_dept_ids = set(
                    ledger.ledger_batch.sub_departments.values_list(
                        'sub_department_id', flat=True)
                )

                mismatched = []
                for exp in bundle_expenses:
                    sub_dept = None
                    if exp.ticket and exp.ticket.nature and exp.ticket.nature.sub_department:
                        sub_dept = exp.ticket.nature.sub_department

                    if not sub_dept:
                        mismatched.append(
                            f"Expense #{exp.expense_id} (No Sub-Department)")
                    elif sub_dept.sub_department_id not in allowed_sub_dept_ids:
                        mismatched.append(
                            f"Expense #{exp.expense_id} ({sub_dept.sub_department_name})")

                if mismatched:
                    raise ValidationError(
                        f"Cannot attach Bundle #{bundle.claim_id} to Ledger Batch '{ledger.ledger_batch.batch_name}': "
                        f"all expenses in the bundle must belong to this Ledger Batch. "
                        f"Mismatched expenses: {', '.join(mismatched)}."
                    )

                new_expenses = [
                    e for e in bundle_expenses if not ledger.expenses.filter(pk=e.pk).exists()]
                if not new_expenses:
                    raise ValidationError(
                        f"Bundle #{bundle.claim_id} is already attached to this Ledger."
                    )

                ledger.bundles.add(bundle)
                ledger.expenses.add(*new_expenses)
                Expense.objects.filter(
                    pk__in=[e.pk for e in new_expenses]).update(is_claimed=True)
                added_amount = sum(e.amount for e in new_expenses)
            else:
                # Fallback if ledger has no specific batch
                new_expenses = [
                    e for e in bundle_expenses if not ledger.expenses.filter(pk=e.pk).exists()]
                ledger.bundles.add(bundle)
                ledger.expenses.add(*new_expenses)
                Expense.objects.filter(
                    pk__in=[e.pk for e in new_expenses]).update(is_claimed=True)
                added_amount = sum(e.amount for e in new_expenses)

            # Reset ledger and sibling batches in its group to Draft until re-approved
            cls._reset_ledger_to_draft(ledger)

            cls.recalculate_ledger_total(ledger)
            if ledger.ledger_group:
                cls._reset_group_to_draft(
                    ledger.ledger_group, reset_all_ledgers=True, update_total=True)

            create_audit_event(
                'Ledger', ledger.ledger_id, 'BUNDLE_ADDED', actor=actor,
                payload={'bundle_id': bundle_id,
                         'batch_id': ledger.ledger_batch.batch_id if ledger.ledger_batch else None,
                         'added_expenses_count': len(new_expenses),
                         'amount': str(added_amount)},
                ip_address=ip_address
            )
            return ledger

    @classmethod
    def add_bundle_to_group(cls, ledger_group_id, bundle_id=None, bundle_ids=None, actor=None, ip_address=None):
        """
        Attaches approved WorkerClaim(s) (bundles) to a LedgerGroup.
        Automatically classifies each bundle's expenses by sub_department into matching LedgerBatches within this LedgerGroup.
        - If a matching Ledger for that LedgerBatch exists in the group and is editable (Draft/Rework/Rejected), adds the expenses & bundle to it and updates total_amount.
        - If no matching Ledger exists in the group, creates a new Ledger for that LedgerBatch in this group.
        """
        target_bundle_ids = list(bundle_ids) if bundle_ids else (
            [bundle_id] if bundle_id else [])
        if not target_bundle_ids:
            raise ValidationError("No bundle ID(s) provided.")

        with transaction.atomic():
            group = LedgerGroup.objects.select_for_update().get(pk=ledger_group_id)
            cls._ensure_group_editable(group, actor, action_label="added")
            if group.ledgers.filter(status='Approved').exists() and not cls.has_super_permission(actor):
                raise ValidationError(
                    f"Ledger Group '{group.group_name}' is Approved. Only users with super_permission can add bundles.")

            bundles = list(WorkerClaim.objects.select_for_update().filter(
                claim_id__in=target_bundle_ids))
            if len(bundles) != len(target_bundle_ids):
                found_ids = {b.claim_id for b in bundles}
                missing = [str(bid)
                           for bid in target_bundle_ids if bid not in found_ids]
                raise ValidationError(
                    f"Bundle(s) not found: {', '.join(missing)}")

            for b in bundles:
                if b.status != 'Approved':
                    raise ValidationError(
                        f"Bundle #{b.claim_id} is in status '{b.status}'. Only 'Approved' bundles can be added.")

            # Lock expense rows first without nullable outer joins (PostgreSQL rejects FOR UPDATE on outer joins)
            list(Expense.objects.select_for_update().filter(
                claim__in=bundles).values_list('pk', flat=True))

            # Load all bundle expenses in a single query
            bundle_expenses = list(Expense.objects.filter(claim__in=bundles).select_related(
                'ticket__nature__sub_department',
                'ticket__department',
                'expense_type',
                'claim'
            ))
            if not bundle_expenses:
                raise ValidationError("Selected bundle(s) have no expenses.")

            # Fetch active LedgerBatches with their sub_departments
            batches = list(LedgerBatch.objects.filter(
                active=True).prefetch_related('sub_departments'))
            if not batches:
                raise ValidationError(
                    "No active Ledger Batches found. Please configure Ledger Batches in Finance settings.")

            subdept_to_batch = {}
            for batch in batches:
                for subdept in batch.sub_departments.all():
                    subdept_to_batch[subdept.sub_department_id] = batch

            # Classify bundle expenses into batches
            batch_expenses_map = {}  # batch_id -> {'batch': batch, 'expenses': [], 'bundles': set()}
            unmapped_errors = []

            for exp in bundle_expenses:
                sub_dept = None
                if exp.ticket and exp.ticket.nature and exp.ticket.nature.sub_department:
                    sub_dept = exp.ticket.nature.sub_department

                if not sub_dept:
                    unmapped_errors.append(
                        f"Expense #{exp.expense_id} has no associated Sub-Department.")
                    continue

                matching_batch = subdept_to_batch.get(
                    sub_dept.sub_department_id)
                if not matching_batch:
                    unmapped_errors.append(
                        f"Expense #{exp.expense_id} belongs to Sub-Department '{sub_dept.sub_department_name}' which is not assigned to any Ledger Batch."
                    )
                    continue

                if matching_batch.batch_id not in batch_expenses_map:
                    batch_expenses_map[matching_batch.batch_id] = {
                        'batch': matching_batch,
                        'expenses': [],
                        'bundles': set()
                    }
                batch_expenses_map[matching_batch.batch_id]['expenses'].append(
                    exp)
                if exp.claim:
                    batch_expenses_map[matching_batch.batch_id]['bundles'].add(
                        exp.claim)

            if unmapped_errors:
                raise ValidationError(
                    "Cannot attach bundle: " + " | ".join(unmapped_errors))

            # Existing ledgers in this group
            existing_ledgers = list(group.ledgers.select_for_update().all())
            existing_batch_map = {
                l.ledger_batch_id: l for l in existing_ledgers if l.ledger_batch_id}

            affected_ledgers = []
            all_added_expenses = []

            for b_id, data in batch_expenses_map.items():
                batch_obj = data['batch']
                exp_list = data['expenses']
                bundle_set = list(data['bundles'])

                ledger = existing_batch_map.get(b_id)
                if ledger:
                    if ledger.status == 'Paid':
                        raise ValidationError(
                            f"Ledger Batch '{batch_obj.batch_name}' in this group is 'Paid' and cannot be modified."
                        )
                    if ledger.status == 'Approved' and not cls.has_super_permission(actor):
                        raise ValidationError(
                            f"Ledger Batch '{batch_obj.batch_name}' is Approved. Only users with super_permission can add bundles to an approved ledger."
                        )
                    ledger.expenses.add(*exp_list)
                    ledger.bundles.add(*bundle_set)

                    cls._reset_ledger_to_draft(ledger)
                    cls.recalculate_ledger_total(ledger)
                    affected_ledgers.append(ledger)
                else:
                    # Create new ledger in this group for this batch
                    batch_total = sum(e.amount for e in exp_list)
                    new_ledger = Ledger.objects.create(
                        ledger_group=group,
                        ledger_batch=batch_obj,
                        store=None,
                        created_by=actor,
                        total_amount=batch_total,
                        status='Draft'
                    )
                    new_ledger.bundles.set(bundle_set)
                    new_ledger.expenses.set(exp_list)
                    affected_ledgers.append(new_ledger)

                all_added_expenses.extend(exp_list)

            if all_added_expenses:
                Expense.objects.filter(
                    pk__in=[e.pk for e in all_added_expenses]).update(is_claimed=True)

            # Clear group completion state, reset all non-paid batches to Draft, and update group total
            cls._reset_group_to_draft(
                group, reset_all_ledgers=True, update_total=True)

            create_audit_event(
                'LedgerGroup', group.ledger_group_id, 'BUNDLE_ADDED_TO_GROUP', actor=actor,
                payload={'bundle_ids': target_bundle_ids,
                         'affected_batches': len(affected_ledgers)},
                ip_address=ip_address
            )

            return group

    @classmethod
    def remove_bundle_from_group(cls, group_id, bundle_id, actor=None, ip_address=None):
        """
        Detaches a bundle completely from all ledger batches within the specified Ledger Group.
        Clears group completion lock and resets all remaining non-paid ledgers back to Draft
        so the group stays in Draft until submitted and approved.
        """
        with transaction.atomic():
            group = LedgerGroup.objects.select_for_update().get(pk=group_id)
            cls._ensure_group_editable(group, actor, action_label="removed")

            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            ledgers = list(group.ledgers.select_for_update().all())
            is_super_actor = cls.has_super_permission(actor)

            # Check if this is the only bundle in the group
            total_bundles = sum(l.bundles.count() for l in ledgers)
            if total_bundles <= 1:
                raise ValidationError(
                    "Cannot remove the only bundle. Please delete the Ledger Batch instead.")

            # Check if any ledger containing this bundle or its expenses is Paid or Approved without super_permission
            for l in ledgers:
                has_bundle = bundle in l.bundles.all()
                matching_expenses = [e for e in l.expenses.all(
                ) if e.claim_id == bundle_id or e.claim == bundle]
                if has_bundle or matching_expenses:
                    batch_name = l.ledger_batch.batch_name if l.ledger_batch else f"Ledger #{l.ledger_id}"
                    if l.status == 'Paid':
                        raise ValidationError(
                            f"Cannot remove Bundle #{bundle_id}: Ledger Batch '{batch_name}' is already 'Paid' and settled."
                        )
                    if l.status == 'Approved' and not is_super_actor:
                        raise ValidationError(
                            f"Cannot remove Bundle #{bundle_id}: Ledger Batch '{batch_name}' is Approved. Only users with super_permission can remove bundles from an approved ledger."
                        )

            affected_count = 0
            for l in ledgers:
                has_bundle = bundle in l.bundles.all()
                matching_expenses = [e for e in l.expenses.all(
                ) if e.claim_id == bundle_id or e.claim == bundle]

                if has_bundle or matching_expenses:
                    if has_bundle:
                        l.bundles.remove(bundle)
                    for exp in matching_expenses:
                        l.expenses.remove(exp)

                    if not l.bundles.exists() and not l.expenses.exists():
                        l.approval_instances.all().delete()
                        l.delete()
                    else:
                        cls._reset_ledger_to_draft(l)
                        cls.recalculate_ledger_total(l)
                    affected_count += 1

            cls._reset_group_to_draft(
                group, reset_all_ledgers=True, update_total=True)

            create_audit_event(
                'LedgerGroup', group.ledger_group_id, 'BUNDLE_REMOVED_FROM_GROUP', actor=actor,
                payload={'bundle_id': bundle_id,
                         'affected_batches': affected_count},
                ip_address=ip_address
            )
            return group

    @classmethod
    def remove_bundle(cls, ledger_id, bundle_id, actor=None, ip_address=None):
        """
        Detaches a bundle from an editable Ledger batch.
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)
            cls._ensure_group_editable(
                ledger.ledger_group, actor, action_label="removed")
            is_super_actor = cls.has_super_permission(actor)

            if ledger.status == 'Paid':
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot be modified.")
            if ledger.status == 'Approved' and not is_super_actor:
                raise ValidationError(
                    f"Ledger #{ledger_id} is Approved. Only users with super_permission can remove bundles from an approved ledger.")

            if ledger.bundles.count() <= 1:
                raise ValidationError(
                    "Cannot remove the only bundle. Please delete the Ledger Batch instead.")

            bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            if bundle not in ledger.bundles.all():
                raise ValidationError(
                    f"Bundle {bundle.claim_id} is not attached to Ledger #{ledger_id}.")

            ledger.bundles.remove(bundle)
            for exp in Expense.objects.filter(claim=bundle):
                if exp in ledger.expenses.all():
                    ledger.expenses.remove(exp)

            cls._reset_ledger_to_draft(ledger)

            cls.recalculate_ledger_total(ledger)
            if ledger.ledger_group:
                cls._reset_group_to_draft(
                    ledger.ledger_group, reset_all_ledgers=True, update_total=True)

            create_audit_event(
                'Ledger', ledger.ledger_id, 'BUNDLE_REMOVED', actor=actor,
                payload={'bundle_id': bundle_id,
                         'amount': str(bundle.total_claimed_amount)},
                ip_address=ip_address
            )
            return ledger

    @classmethod
    def change_ledger_group(cls, ledger_id, ledger_group_id=None, new_group_name=None, actor=None, ip_address=None):
        """
        Changes the LedgerGroup of a Ledger. Allows choosing an existing group or creating a new one.
        Updates total amounts for old and new ledger.
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)

            if ledger.status in ['Approved', 'Paid']:
                raise ValidationError(
                    f"Ledger #{ledger_id} is in status '{ledger.status}' and cannot change groups.")

            old_group = ledger.ledger_group
            if cls.is_group_completed(old_group):
                raise ValidationError(
                    f"Ledger Group '{old_group.group_name}' is completed and locked. Batches cannot be removed or reassigned.")

            target_group = None

            if new_group_name and str(new_group_name).strip():
                clean_name = str(new_group_name).strip()
                target_group = LedgerGroup.objects.filter(
                    group_name__iexact=clean_name).first()
                if not target_group:
                    target_group = LedgerGroup.objects.create(
                        group_name=clean_name,
                        remarks=f"Created via Ledger #{ledger_id} group reassignment",
                        total_amount=Decimal('0.00')
                    )
            elif ledger_group_id:
                try:
                    target_group = LedgerGroup.objects.get(pk=ledger_group_id)
                except LedgerGroup.DoesNotExist:
                    raise ValidationError(
                        f"Ledger Group #{ledger_group_id} does not exist.")

            if cls.is_group_completed(target_group):
                raise ValidationError(
                    f"Ledger Group '{target_group.group_name}' is completed and locked. Batches cannot be added to it.")

            if target_group == old_group:
                return ledger

            ledger.ledger_group = target_group
            ledger.save(update_fields=['ledger_group'])

            # Recalculate totals for both groups
            if old_group:
                old_group.total_amount = sum(
                    l.total_amount for l in old_group.ledgers.all())
                old_group.save(update_fields=['total_amount'])

            if target_group:
                target_group.total_amount = sum(
                    l.total_amount for l in target_group.ledgers.all())
                target_group.save(update_fields=['total_amount'])

            create_audit_event(
                'Ledger', ledger.ledger_id, 'LEDGER_GROUP_CHANGED', actor=actor,
                payload={
                    'old_group_id': old_group.ledger_group_id if old_group else None,
                    'old_group_name': old_group.group_name if old_group else None,
                    'new_group_id': target_group.ledger_group_id if target_group else None,
                    'new_group_name': target_group.group_name if target_group else None,
                },
                ip_address=ip_address
            )

            return ledger

    @classmethod
    def delete_ledger(cls, ledger_id, actor=None, ip_address=None):
        """
        Deletes a Ledger batch. Allowed for non-paid / non-approved ledgers (Draft, Submitted, In Review, Rejected, Rework).
        """
        with transaction.atomic():
            ledger = Ledger.objects.select_for_update().get(pk=ledger_id)

            if ledger.status in ('Approved', 'Paid'):
                raise ValidationError(
                    "Approved or Paid ledger batches cannot be deleted.")

            create_audit_event(
                'Ledger', ledger.ledger_id, 'LEDGER_DELETED', actor=actor,
                payload={'total_amount': str(ledger.total_amount)},
                ip_address=ip_address
            )

            ledger.bundles.clear()
            ledger.expenses.clear()
            ledger.delete()

    @classmethod
    def delete_group(cls, group_id, actor=None, ip_address=None):
        """
        Deletes a Ledger Group if it is in Draft, Rework, or Rejected status.
        All attached claim bundles and expenses are detached so they become available again.
        """
        with transaction.atomic():
            group = LedgerGroup.objects.select_for_update().get(pk=group_id)

            if cls.is_group_completed(group):
                raise ValidationError(
                    f"Ledger Group '{group.group_name}' is completed and locked. It cannot be deleted.")

            ledgers = list(group.ledgers.select_for_update().all())

            # Check if any child ledger is Paid or In Review
            for l in ledgers:
                if l.status == 'Paid':
                    raise ValidationError(
                        f"Ledger Group '{group.group_name}' contains a 'Paid' batch (#{l.ledger_id}) and cannot be deleted.")
                if l.status in ['In Review', 'Submitted']:
                    raise ValidationError(
                        f"Ledger Group '{group.group_name}' is currently in review. Action or request rework before deleting.")

            # Detach all bundles and expenses from child ledgers, then delete child ledgers
            for l in ledgers:
                l.bundles.clear()
                l.expenses.clear()
                l.approval_instances.all().delete()
                l.delete()

            create_audit_event(
                'LedgerGroup', group_id, 'GROUP_DELETED', actor=actor,
                payload={'group_name': group.group_name},
                ip_address=ip_address
            )

            group.delete()


class PaymentService:
    @classmethod
    def transfer_bundle_payment(
        cls,
        actor,
        bundle_id,
        to_cash_officer_id,
        to_cash_office_id=None,
        reason=None,
        ip_address=None,
    ):
        """
        Transfers a single Approved unpaid WorkerClaim bundle from one Cash Officer /
        Cash Office to another Cash Officer and one of their accessible Cash Offices.
        Supports multiple consecutive transfers before settlement.
        """
        if not to_cash_officer_id:
            raise ValidationError("Please select the target Cash Officer.")

        pay_settings = PaymentSettings.get_settings()

        with transaction.atomic():
            try:
                bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            except WorkerClaim.DoesNotExist:
                raise ValidationError(f"Bundle #{bundle_id} does not exist.")

            allowed, err_msg = can_user_transfer_bundle(
                actor, bundle, pay_settings=pay_settings)
            if not allowed:
                raise ValidationError(err_msg)

            to_officer = (
                CustomUser.objects.select_related('role')
                .prefetch_related('accessible_stores')
                .filter(pk=to_cash_officer_id, is_active=True)
                .first()
            )
            if not to_officer:
                raise ValidationError(
                    "Selected target Cash Officer does not exist or is inactive.")

            if not _is_cash_officer_capable(to_officer):
                raise ValidationError(
                    f"User '{to_officer.full_name or to_officer.username}' does not have Cash Officer payment permission."
                )

            officer_stores = list(to_officer.accessible_stores.all())
            officer_store_ids = {s.store_id for s in officer_stores}

            to_store = None
            if to_cash_office_id:
                to_store = Store.objects.filter(pk=to_cash_office_id).first()
                if not to_store:
                    raise ValidationError(
                        f"Cash Office store #{to_cash_office_id} does not exist.")
                if officer_store_ids and to_store.store_id not in officer_store_ids:
                    raise ValidationError(
                        f"Cash Office '{to_store.store_name}' is not assigned in {to_officer.full_name or to_officer.username}'s accessible stores."
                    )
                if not officer_store_ids:
                    raise ValidationError(
                        f"{to_officer.full_name or to_officer.username} has no Cash Office stores assigned."
                    )
            else:
                if len(officer_stores) == 1:
                    to_store = officer_stores[0]
                elif len(officer_stores) == 0:
                    raise ValidationError(
                        f"{to_officer.full_name or to_officer.username} has no Cash Office stores assigned."
                    )
                else:
                    raise ValidationError(
                        "Target Cash Officer has multiple accessible stores. Please choose the destination Cash Office."
                    )

            from_office = bundle.assigned_cash_office or resolve_worker_collection_store(
                bundle.worker, pay_settings=pay_settings
            )
            from_officer = bundle.assigned_cash_officer

            if (
                bundle.assigned_cash_officer_id == to_officer.pk
                and bundle.assigned_cash_office_id == to_store.store_id
            ):
                raise ValidationError(
                    f"Bundle #{bundle.claim_id} is already assigned to {to_officer.full_name or to_officer.username} at {to_store.store_id} — {to_store.store_name}."
                )

            is_scoped_co, is_main_co, actor_store_ids = classify_cash_officer_scope(
                actor, pay_settings=pay_settings
            )
            actor_store_id_set = set(actor_store_ids)
            is_main_override_from_other_office = (
                is_main_co
                and from_office is not None
                and from_office.store_id not in actor_store_id_set
            )
            if is_scoped_co and not is_main_override_from_other_office:
                if to_officer.pk == actor.pk:
                    raise ValidationError(
                        "You cannot transfer a payment to the current Cash Officer."
                    )
                if to_store.store_id in actor_store_id_set:
                    raise ValidationError(
                        f"You cannot transfer a payment to the current Cash Officer store ({to_store.store_id} — {to_store.store_name})."
                    )

            # Invalidate any unconsumed OTPs generated at the previous Cash Office
            BundlePaymentOTP.objects.filter(
                claim=bundle, is_used=False, is_cancelled=False
            ).update(is_cancelled=True)

            now = timezone.now()
            bundle.assigned_cash_office = to_store
            bundle.assigned_cash_officer = to_officer
            bundle.last_transferred_at = now
            bundle.last_transferred_by = actor
            bundle.save(update_fields=[
                'assigned_cash_office',
                'assigned_cash_officer',
                'last_transferred_at',
                'last_transferred_by',
            ])

            transfer_log = BundleTransferLog.objects.create(
                claim=bundle,
                from_cash_office=from_office,
                from_cash_officer=from_officer,
                to_cash_office=to_store,
                to_cash_officer=to_officer,
                transferred_by=actor,
                reason=(reason or '').strip() or None,
            )

            create_audit_event(
                'WorkerClaim',
                bundle.claim_id,
                'PAYMENT_TRANSFERRED',
                actor=actor,
                payload={
                    'transfer_id': transfer_log.transfer_id,
                    'from_cash_office_id': from_office.store_id if from_office else None,
                    'from_cash_office_name': from_office.store_name if from_office else None,
                    'from_cash_officer_id': from_officer.pk if from_officer else None,
                    'from_cash_officer_name': (from_officer.full_name or from_officer.username) if from_officer else None,
                    'to_cash_office_id': to_store.store_id,
                    'to_cash_office_name': to_store.store_name,
                    'to_cash_officer_id': to_officer.pk,
                    'to_cash_officer_name': to_officer.full_name or to_officer.username,
                    'reason': transfer_log.reason,
                },
                ip_address=ip_address,
            )

            return bundle, transfer_log

    @classmethod
    def create_bundle_payment_otp(cls, actor, bundle_id, collector_id=None, ip_address=None):
        """
        Generates a configurable-length numeric OTP valid for `PaymentSettings.otp_expiry_minutes`
        minutes for a single Approved unpaid bundle. Cancels previous active OTPs for that bundle.
        """
        pay_settings = PaymentSettings.get_settings()

        with transaction.atomic():
            try:
                bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            except WorkerClaim.DoesNotExist:
                raise ValidationError(f"Bundle #{bundle_id} does not exist.")

            allowed, err_msg = can_user_handle_bundle_payment(
                actor, bundle, pay_settings=pay_settings)
            if not allowed:
                raise ValidationError(err_msg)

            collector, is_alternate_collector = resolve_bundle_collector(
                bundle, collector_id=collector_id, actor=actor
            )

            cash_office = resolve_actor_cash_office_for_bundle(
                actor, bundle, pay_settings=pay_settings
            )
            if bundle.assigned_cash_office_id is None and cash_office is not None:
                bundle.assigned_cash_office = cash_office
                bundle.save(update_fields=['assigned_cash_office'])

            BundlePaymentOTP.objects.filter(
                claim=bundle, is_used=False, is_cancelled=False
            ).update(is_cancelled=True)

            otp_len = max(4, min(12, int(pay_settings.otp_length or 6)))
            otp_code = ''.join(str(secrets.randbelow(10))
                               for _ in range(otp_len))
            expiry_mins = max(1, int(pay_settings.otp_expiry_minutes or 5))
            expires_at = timezone.now() + timedelta(minutes=expiry_mins)

            otp_record = BundlePaymentOTP.objects.create(
                claim=bundle,
                worker=bundle.worker,
                collector=collector,
                cash_officer=actor,
                cash_office=cash_office,
                otp_code=otp_code,
                expires_at=expires_at,
            )

            create_audit_event(
                'WorkerClaim',
                bundle.claim_id,
                'PAYMENT_OTP_CREATED',
                actor=actor,
                payload={
                    'otp_id': otp_record.otp_id,
                    'cash_office_id': cash_office.store_id if cash_office else None,
                    'cash_office_name': cash_office.store_name if cash_office else None,
                    'collector_id': collector.pk if collector else None,
                    'collector_name': (collector.full_name or collector.username) if collector else None,
                    'is_alternate_collector': is_alternate_collector,
                    'expires_at': expires_at.isoformat(),
                    'expiry_minutes': expiry_mins,
                },
                ip_address=ip_address,
            )

            return otp_record

    @classmethod
    def _verify_bundle_otp_with_attempt_tracking(cls, bundle, otp_code, pay_settings, actor, expected_collector=None, ip_address=None):
        """
        Verifies a bundle's OTP code outside the settlement transaction so
        `failed_attempts` and lockouts persist even when ValidationError is raised.
        """
        clean_code = str(otp_code or '').strip()
        if not clean_code:
            raise ValidationError(
                "Payment OTP is required. Click 'Generate OTP' and enter the code shown on the technician's Payment page."
            )

        now = timezone.now()
        latest_otp = (
            BundlePaymentOTP.objects.filter(
                claim=bundle, is_used=False, is_cancelled=False)
            .order_by('-created_at', '-otp_id')
            .first()
        )
        if not latest_otp:
            raise ValidationError(
                "No active OTP found for this bundle. Click 'Generate OTP' first."
            )

        if expected_collector is not None:
            otp_collector_id = latest_otp.collector_id or bundle.worker_id
            if otp_collector_id != expected_collector.pk:
                raise ValidationError(
                    "Active OTP was generated for a different receiving technician. Please click 'Generate OTP' for the selected technician."
                )

        if latest_otp.expires_at <= now:
            latest_otp.is_cancelled = True
            latest_otp.save(update_fields=['is_cancelled'])
            raise ValidationError(
                "OTP has expired. Click 'Create OTP' to generate a fresh code."
            )

        max_attempts = max(1, int(pay_settings.max_otp_attempts or 5))
        if latest_otp.failed_attempts >= max_attempts:
            latest_otp.is_cancelled = True
            latest_otp.save(update_fields=['is_cancelled'])
            raise ValidationError(
                "Maximum OTP verification attempts exceeded. Please generate a new OTP."
            )

        if clean_code != str(latest_otp.otp_code).strip():
            BundlePaymentOTP.objects.filter(pk=latest_otp.pk).update(
                failed_attempts=F('failed_attempts') + 1
            )
            latest_otp.refresh_from_db()
            remaining = max(0, max_attempts - latest_otp.failed_attempts)
            if remaining == 0:
                latest_otp.is_cancelled = True
                latest_otp.save(update_fields=['is_cancelled'])
                create_audit_event(
                    'WorkerClaim',
                    bundle.claim_id,
                    'PAYMENT_OTP_LOCKED',
                    actor=actor,
                    payload={'otp_id': latest_otp.otp_id,
                             'attempts': latest_otp.failed_attempts},
                    ip_address=ip_address,
                )
                raise ValidationError(
                    "Invalid OTP code. Maximum attempts exceeded — please generate a new OTP."
                )
            raise ValidationError(
                f"Invalid OTP code. {remaining} attempt{'s' if remaining != 1 else ''} remaining."
            )

        return latest_otp

    @classmethod
    def process_payment(
        cls,
        actor,
        payment_method='Cash',
        amount_paid=None,
        bundle_id=None,
        ledger_id=None,
        expense_id=None,
        transaction_reference=None,
        remarks=None,
        recipient_name=None,
        receipt_image=None,
        otp_code=None,
        collector_id=None,
        ip_address=None,
    ):
        """
        Processes a cash settlement payment for an approved Bundle or Ledger or individual Expense.
        For single bundle settlement, enforces Cash Officer store/assignment scoping, optional
        worker/delegate technician OTP verification, digital signatures, and auto-generated receipt creation from
        PaymentSettings.
        """
        payment_method = 'Cash'
        pay_settings = PaymentSettings.get_settings()
        preverified_otp = None

        if bundle_id and not ledger_id and not expense_id:
            pre_bundle = WorkerClaim.objects.select_related(
                'worker', 'assigned_cash_office', 'assigned_cash_officer'
            ).filter(pk=bundle_id).first()
            if not pre_bundle:
                raise ValidationError(
                    f"WorkerClaim #{bundle_id} does not exist.")
            allowed, err_msg = can_user_handle_bundle_payment(
                actor, pre_bundle, pay_settings=pay_settings)
            if not allowed:
                raise ValidationError(err_msg)
            pre_collector, _ = resolve_bundle_collector(
                pre_bundle, collector_id=collector_id, actor=actor
            )
            if pay_settings.require_otp_for_single_payment:
                preverified_otp = cls._verify_bundle_otp_with_attempt_tracking(
                    pre_bundle,
                    otp_code,
                    pay_settings,
                    actor,
                    expected_collector=pre_collector,
                    ip_address=ip_address,
                )

        with transaction.atomic():
            bundle = WorkerClaim.objects.select_for_update().get(
                pk=bundle_id) if bundle_id else None
            ledger = Ledger.objects.select_for_update().get(
                pk=ledger_id) if ledger_id else None
            expense = Expense.objects.select_for_update().get(
                pk=expense_id) if expense_id else None

            if not any([bundle, ledger, expense]):
                raise ValidationError(
                    "Must specify one of bundle_id, ledger_id, or expense_id to record payment.")

            target_entity = bundle or ledger or expense
            entity_name = 'WorkerClaim' if bundle else (
                'Ledger' if ledger else 'Expense')
            entity_id = getattr(target_entity, 'claim_id', getattr(
                target_entity, 'ledger_id', getattr(target_entity, 'expense_id', None)))

            # Disallow split payments: enforce full non-editable amount
            if bundle:
                full_amount = Decimal(str(bundle.total_claimed_amount))
            elif ledger:
                full_amount = Decimal(str(ledger.total_amount))
            else:
                full_amount = Decimal(str(expense.amount))

            if amount_paid is not None:
                passed_amount = Decimal(str(amount_paid))
                if passed_amount != full_amount:
                    raise ValidationError(
                        f"Split / partial payment is not allowed for {entity_name} #{entity_id}. Full cash settlement of KD {full_amount:.3f} is required."
                    )
            amount_paid = full_amount

            if target_entity.status if hasattr(target_entity, 'status') else True:
                status = getattr(target_entity, 'status', 'Approved')
                if status != 'Approved':
                    raise ValidationError(
                        f"Cannot pay {entity_name} #{entity_id} because its status is '{status}' (requires 'Approved').")

            verified_otp = None
            cash_office_obj = None
            gen_receipt = None
            collected_by_user = None
            is_alternate_collector = False

            if bundle:
                allowed, err_msg = can_user_handle_bundle_payment(
                    actor, bundle, pay_settings=pay_settings)
                if not allowed:
                    raise ValidationError(err_msg)

                collected_by_user, is_alternate_collector = resolve_bundle_collector(
                    bundle, collector_id=collector_id, actor=actor
                )

                cash_office_obj = resolve_actor_cash_office_for_bundle(
                    actor, bundle, pay_settings=pay_settings
                )
                bundle_update_fields = []
                if bundle.assigned_cash_officer_id and bundle.assigned_cash_officer_id != actor.pk:
                    bundle.assigned_cash_officer = actor
                    bundle_update_fields.append('assigned_cash_officer')
                if bundle_update_fields:
                    bundle.save(update_fields=bundle_update_fields)

                if preverified_otp is not None:
                    verified_otp = BundlePaymentOTP.objects.select_for_update().filter(
                        pk=preverified_otp.pk
                    ).first()
                    if (
                        not verified_otp
                        or verified_otp.is_used
                        or verified_otp.is_cancelled
                        or verified_otp.expires_at <= timezone.now()
                    ):
                        raise ValidationError(
                            "OTP is no longer valid. Please generate a fresh OTP.")
                    if (verified_otp.collector_id or bundle.worker_id) != collected_by_user.pk:
                        raise ValidationError(
                            "OTP was generated for a different receiving technician. Please regenerate OTP.")

                # Determine recipient name default before rendering receipt
                if is_alternate_collector:
                    collector_name = collected_by_user.get_full_name() or collected_by_user.username
                    orig_name = bundle.worker.get_full_name() or bundle.worker.username
                    recipient_name = f"{collector_name} (On behalf of {orig_name})"
                elif not recipient_name and bundle.worker:
                    recipient_name = bundle.worker.get_full_name() or bundle.worker.username

                if not receipt_image and pay_settings.auto_generate_receipt:
                    receiving_user = collected_by_user or bundle.worker
                    if pay_settings.require_signatures_for_auto_receipt:
                        receiver_label = (
                            'Receiving Office Staff'
                            if is_credit_claim(bundle)
                            else ('Receiving technician' if is_alternate_collector else 'Worker')
                        )
                        if not receiving_user or not getattr(receiving_user, 'has_signature', False) or not getattr(receiving_user, 'signature', None):
                            raise ValidationError(
                                f"{receiver_label} signature image is required before settlement. Please upload signature first."
                            )
                        if not _is_finance_admin(receiving_user) and not getattr(receiving_user, 'signature_verified', False):
                            raise ValidationError(
                                f"{receiver_label} signature awaiting Administrator verification in Workforce. Please Contact Office."
                            )
                        if not actor or not getattr(actor, 'has_signature', False) or not getattr(actor, 'signature', None):
                            raise ValidationError(
                                "Cash Officer signature image is required before settlement. Please upload your signature image first."
                            )
                        if not _is_finance_admin(actor) and not getattr(actor, 'signature_verified', False):
                            raise ValidationError(
                                "Your Cash Officer signature image is awaiting Administrator verification in Workforce. Please contact office"
                            )
                    gen_receipt = generate_signed_payment_receipt_image(
                        bundle=bundle,
                        worker=bundle.worker,
                        cash_officer=actor,
                        cash_office=cash_office_obj,
                        otp_record=verified_otp,
                        remarks=remarks,
                        recipient_name=recipient_name,
                        collector=collected_by_user,
                    )

            # Determine recipient name default if not provided
            if not recipient_name:
                if bundle and bundle.worker:
                    recipient_name = bundle.worker.get_full_name() or bundle.worker.username
                elif ledger and hasattr(ledger, 'created_by') and ledger.created_by:
                    recipient_name = ledger.created_by.get_full_name() or ledger.created_by.username

            payment = Payment.objects.create(
                claim=bundle,
                ledger=ledger,
                expense=expense,
                cash_office=cash_office_obj,
                verified_otp=verified_otp,
                amount_paid=amount_paid,
                payment_method='Cash',
                transaction_reference=None,
                recipient_name=recipient_name,
                receipt_image=receipt_image,
                paid_by=actor,
                collected_by=collected_by_user,
                remarks=remarks
            )

            now = timezone.now()

            if verified_otp is not None:
                verified_otp.is_used = True
                verified_otp.used_at = now
                verified_otp.save(update_fields=['is_used', 'used_at'])

            if gen_receipt is not None:
                gen_filename, gen_content = gen_receipt
                payment.receipt_image.save(
                    gen_filename, gen_content, save=True)

            if bundle:
                bundle.status = 'Paid'
                bundle.save(update_fields=['status'])
                Expense.objects.filter(claim=bundle).update(
                    is_paid=True, paid_at=now, paid_by=actor)

                # Check all parent ledgers that contain this bundle
                parent_ledgers = list(bundle.ledgers.select_for_update().all())
                for parent_ledger in parent_ledgers:
                    unpaid_bundles_exist = parent_ledger.bundles.exclude(
                        status='Paid').exists()
                    unpaid_expenses_exist = parent_ledger.expenses.filter(
                        is_paid=False).exists()
                    if not unpaid_bundles_exist and not unpaid_expenses_exist:
                        parent_ledger.status = 'Paid'
                        parent_ledger.save(update_fields=['status'])
                        create_audit_event(
                            'Ledger', parent_ledger.ledger_id, 'PAYMENT_PROCESSED', actor=actor,
                            payload={
                                'trigger': 'ALL_BUNDLES_PAID',
                                'last_bundle_id': bundle.claim_id,
                                'payment_id': payment.payment_id,
                                'remarks': f"All {parent_ledger.bundles.count()} bundles settled. Ledger marked as Paid."
                            },
                            ip_address=ip_address
                        )
                        # Check if parent ledger group is now completely paid
                        if parent_ledger.ledger_group:
                            group = parent_ledger.ledger_group
                            if group.ledgers.exclude(status='Paid').count() == 0:
                                group.is_paid = True
                                group.paid_at = now
                                group.paid_by = actor
                                group.payment_method = payment_method
                                group.payment_reference = transaction_reference
                                group.payment_remarks = remarks
                                if recipient_name and not group.recipient_name:
                                    group.recipient_name = recipient_name
                                group.save(update_fields=[
                                           'is_paid', 'paid_at', 'paid_by', 'payment_method', 'payment_reference', 'payment_remarks', 'recipient_name'])
                                create_audit_event(
                                    'LedgerGroup', group.ledger_group_id, 'GROUP_PAID', actor=actor,
                                    payload={
                                        'trigger': 'ALL_LEDGERS_PAID',
                                        'remarks': f"All child ledgers & bundles settled. Ledger Group '{group.group_name}' marked as Paid."
                                    },
                                    ip_address=ip_address
                                )
            elif ledger:
                ledger.status = 'Paid'
                ledger.save(update_fields=['status'])
                attached_bundles = list(
                    ledger.bundles.select_for_update().all())
                ledger.bundles.update(status='Paid')
                ledger.expenses.update(
                    is_paid=True, paid_at=now, paid_by=actor)
                Expense.objects.filter(claim__in=attached_bundles).update(
                    is_paid=True, paid_at=now, paid_by=actor)

                # Record bundle-level settlement audit events
                for b in attached_bundles:
                    create_audit_event(
                        'WorkerClaim', b.claim_id, 'PAYMENT_PROCESSED', actor=actor,
                        payload={
                            'trigger': 'LEDGER_SETTLED',
                            'ledger_id': ledger.ledger_id,
                            'payment_id': payment.payment_id,
                            'remarks': f"Settled via Ledger #{ledger.ledger_id}"
                        },
                        ip_address=ip_address
                    )

                if ledger.ledger_group:
                    group = ledger.ledger_group
                    if group.ledgers.exclude(status='Paid').count() == 0:
                        group.is_paid = True
                        group.paid_at = now
                        group.paid_by = actor
                        group.payment_method = payment_method
                        group.payment_reference = transaction_reference
                        group.payment_remarks = remarks
                        if recipient_name and not group.recipient_name:
                            group.recipient_name = recipient_name
                        group.save(update_fields=[
                                   'is_paid', 'paid_at', 'paid_by', 'payment_method', 'payment_reference', 'payment_remarks', 'recipient_name'])
                        create_audit_event(
                            'LedgerGroup', group.ledger_group_id, 'GROUP_PAID', actor=actor,
                            payload={
                                'trigger': 'ALL_LEDGERS_PAID',
                                'remarks': f"All ledgers in group settled. Ledger Group '{group.group_name}' marked as Paid."
                            },
                            ip_address=ip_address
                        )
            elif expense:
                expense.is_paid = True
                expense.paid_at = now
                expense.paid_by = actor
                expense.save(update_fields=['is_paid', 'paid_at', 'paid_by'])

            create_audit_event(
                entity_name, entity_id, 'PAYMENT_PROCESSED', actor=actor,
                payload={
                    'payment_id': payment.payment_id,
                    'amount_paid': str(amount_paid),
                    'payment_method': payment_method,
                    'reference': transaction_reference,
                    'recipient_name': recipient_name,
                    'collected_by_id': collected_by_user.pk if collected_by_user else None,
                    'collected_by_name': (collected_by_user.full_name or collected_by_user.username) if collected_by_user else None,
                    'is_alternate_collector': is_alternate_collector,
                    'has_receipt': bool(payment.receipt_image),
                },
                ip_address=ip_address
            )

            return payment

    @classmethod
    def pay_ledger_group(cls, group_id, actor, payment_method='Cash', payment_reference=None, remarks=None, recipient_name=None, ip_address=None):
        """
        Disburses payment for an entire completed Ledger Group.
        Marks the Ledger Group as Paid, marks all its Ledgers as Paid,
        marks all its Bundles as Paid, and marks all tied Expenses as Paid.
        """
        with transaction.atomic():
            group = LedgerGroup.objects.select_for_update().get(pk=group_id)

            if group.is_paid:
                raise ValidationError(
                    f"Ledger Group '{group.group_name}' is already marked as Paid."
                )

            # Auto-manage group completion in backend:
            # Check if all batches in this group are approved before paying
            unapproved = group.ledgers.exclude(status__in=['Approved', 'Paid'])
            if unapproved.exists():
                raise ValidationError(
                    f"Cannot pay Ledger Group '{group.group_name}'. {unapproved.count()} ledger batch(es) are not yet approved."
                )

            now = timezone.now()
            # If not yet marked completed, automatically complete it in backend
            if not group.is_completed:
                group.is_completed = True
                group.completed_at = now
                group.completed_by = actor

            group.is_paid = True
            group.paid_at = now
            group.paid_by = actor
            group.payment_method = payment_method or 'Cash'
            group.payment_reference = payment_reference
            group.payment_remarks = remarks
            group.recipient_name = recipient_name
            group.save(update_fields=[
                'is_completed', 'completed_at', 'completed_by',
                'is_paid', 'paid_at', 'paid_by',
                'payment_method', 'payment_reference', 'payment_remarks', 'recipient_name'
            ])

            # Mark all ledgers in this group as Paid
            group.ledgers.update(status='Paid')

            # Mark all bundles in those ledgers as Paid
            all_bundles = list(WorkerClaim.objects.filter(
                ledgers__ledger_group=group).distinct())
            WorkerClaim.objects.filter(
                pk__in=[b.pk for b in all_bundles]).update(status='Paid')

            # Mark all direct expenses on ledgers as Paid
            direct_expenses = Expense.objects.filter(
                ledgers__ledger_group=group).distinct()
            direct_expenses.update(is_paid=True, paid_at=now, paid_by=actor)

            # Mark all bundle expenses as Paid
            bundle_expenses = Expense.objects.filter(
                claim__in=all_bundles).distinct()
            bundle_expenses.update(is_paid=True, paid_at=now, paid_by=actor)

            # Record Payment object
            first_ledger = group.ledgers.first()
            payment = Payment.objects.create(
                ledger=first_ledger,
                amount_paid=group.total_amount,
                payment_method=payment_method or 'Cash',
                transaction_reference=payment_reference,
                recipient_name=recipient_name,
                paid_by=actor,
                remarks=remarks or f"Cash settlement for Ledger Group '{group.group_name}'"
            )

            # Create payment audit events for every bundle settled through this ledger group
            for b in all_bundles:
                create_audit_event(
                    'WorkerClaim', b.claim_id, 'PAYMENT_PROCESSED', actor=actor,
                    payload={
                        'trigger': 'LEDGER_GROUP_PAID',
                        'ledger_group_id': group.ledger_group_id,
                        'payment_id': payment.payment_id,
                        'remarks': f"Settled via Ledger Group '{group.group_name}'"
                    },
                    ip_address=ip_address
                )

            create_audit_event(
                'LedgerGroup', group.ledger_group_id, 'GROUP_PAID', actor=actor,
                payload={
                    'payment_id': payment.payment_id,
                    'total_amount': str(group.total_amount),
                    'payment_method': payment_method,
                    'reference': payment_reference,
                    'recipient_name': recipient_name,
                    'ledgers_count': group.ledgers.count(),
                    'bundles_count': len(all_bundles),
                    'expenses_count': direct_expenses.count() + bundle_expenses.count()
                },
                ip_address=ip_address
            )

            return group

    @classmethod
    def revert_bundle_payment(cls, bundle_id, actor=None, reason=None, ip_address=None):
        """
        Reverts a settled ('Paid') WorkerClaim (Bundle) back to 'Approved' (Waiting in CO).
        Deletes direct bundle Payment record(s), clears expense paid flags, and reverts
        parent Ledger / LedgerGroup paid state if they were marked Paid by bundle settlement.
        Refuses single-bundle revert if the bundle was settled via a bulk Ledger/Group payment.
        """
        with transaction.atomic():
            try:
                bundle = WorkerClaim.objects.select_for_update().get(pk=bundle_id)
            except WorkerClaim.DoesNotExist:
                raise ValidationError(f"Bundle #{bundle_id} does not exist.")

            if bundle.status != 'Paid':
                raise ValidationError(
                    f"Bundle #{bundle_id} is in status '{bundle.status}' and is not Paid."
                )

            parent_ledger_ids = list(
                bundle.ledgers.values_list('ledger_id', flat=True)
            )
            parent_ledgers = (
                list(Ledger.objects.select_for_update().filter(
                    ledger_id__in=parent_ledger_ids))
                if parent_ledger_ids
                else []
            )
            direct_payments = list(
                Payment.objects.select_for_update().filter(claim=bundle)
            )

            # Check if settled via a bulk Ledger or LedgerGroup payment
            bulk_ledger_ids = set(parent_ledger_ids)
            group_ids = {
                l.ledger_group_id for l in parent_ledgers if l.ledger_group_id is not None
            }
            if group_ids:
                bulk_ledger_ids.update(
                    Ledger.objects.filter(ledger_group_id__in=group_ids).values_list(
                        'ledger_id', flat=True)
                )

            has_bulk_ledger_payment = bool(
                bulk_ledger_ids
                and Payment.objects.select_for_update()
                .filter(ledger_id__in=bulk_ledger_ids, claim__isnull=True)
                .exists()
            )
            if has_bulk_ledger_payment and not direct_payments:
                raise ValidationError(
                    f"Bundle #{bundle_id} was settled via a bulk Ledger/Group payment and cannot be reverted individually."
                )

            # Delete direct Payment rows and any uploaded receipt files
            reverted_payment_ids = []
            for payment in direct_payments:
                reverted_payment_ids.append(payment.payment_id)
                if getattr(payment, 'receipt_image', None):
                    payment.receipt_image.delete(save=False)
                payment.delete()

            # Reset bundle back to Approved (Waiting in CO)
            bundle.status = 'Approved'
            bundle.save(update_fields=['status'])

            # Lock and reset tied expenses back to unpaid (no outer joins in FOR UPDATE)
            list(
                Expense.objects.select_for_update()
                .filter(claim=bundle)
                .values_list('pk', flat=True)
            )
            reverted_expenses_count = Expense.objects.filter(claim=bundle).update(
                is_paid=False,
                paid_at=None,
                paid_by=None,
            )

            # Revert any parent Ledgers / LedgerGroups that became Paid via ALL_BUNDLES_PAID
            reverted_ledger_ids = []
            reverted_group_ids = []
            for parent_ledger in parent_ledgers:
                if parent_ledger.status == 'Paid':
                    parent_ledger.status = 'Approved'
                    parent_ledger.save(update_fields=['status'])
                    reverted_ledger_ids.append(parent_ledger.ledger_id)
                    create_audit_event(
                        'Ledger',
                        parent_ledger.ledger_id,
                        'PAYMENT_REVERTED',
                        actor=actor,
                        payload={
                            'trigger': 'BUNDLE_PAYMENT_REVERTED',
                            'bundle_id': bundle.claim_id,
                            'reason': reason or 'Reverted bundle payment back to Waiting in CO',
                        },
                        ip_address=ip_address,
                    )

            for grp_id in sorted(group_ids):
                locked_grp = LedgerGroup.objects.select_for_update().get(pk=grp_id)
                if locked_grp.is_paid:
                    locked_grp.is_paid = False
                    locked_grp.paid_at = None
                    locked_grp.paid_by = None
                    locked_grp.payment_method = 'Cash'
                    locked_grp.payment_reference = None
                    locked_grp.payment_remarks = None
                    locked_grp.recipient_name = None
                    locked_grp.save(update_fields=[
                        'is_paid', 'paid_at', 'paid_by',
                        'payment_method', 'payment_reference', 'payment_remarks', 'recipient_name'
                    ])
                    reverted_group_ids.append(grp_id)
                    create_audit_event(
                        'LedgerGroup',
                        grp_id,
                        'GROUP_PAYMENT_REVERTED',
                        actor=actor,
                        payload={
                            'trigger': 'BUNDLE_PAYMENT_REVERTED',
                            'bundle_id': bundle.claim_id,
                            'reason': reason or 'Reverted bundle payment back to Waiting in CO',
                        },
                        ip_address=ip_address,
                    )

            create_audit_event(
                'WorkerClaim',
                bundle.claim_id,
                'PAYMENT_REVERTED',
                actor=actor,
                payload={
                    'reverted_payment_ids': reverted_payment_ids,
                    'reverted_amount': str(bundle.total_claimed_amount),
                    'reverted_expenses_count': reverted_expenses_count,
                    'reverted_ledger_ids': reverted_ledger_ids,
                    'reverted_group_ids': reverted_group_ids,
                    'previous_status': 'Paid',
                    'new_status': 'Approved',
                    'reason': reason or 'Reverted back to Waiting in CO',
                },
                ip_address=ip_address,
            )

            return bundle
