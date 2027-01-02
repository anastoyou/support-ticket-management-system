from django.utils import timezone
from rest_framework import serializers
from .models import (
    ExpenseType, EmployeeRate, Expense, Reconciliation, WorkerClaim,
    LedgerBatch, LedgerGroup, Ledger, ApprovalWorkflow, ApprovalStep,
    ApprovalInstance, AuditEvent, Payment,
    PaymentSettings, BundleTransferLog, BundlePaymentOTP, Vendor
)
from apps.common.serializers import MediaSerializer, UserBriefSerializer
from apps.accounts.models import CustomUser
from apps.stores.models import Store
from apps.stores.serializers import SubDepartmentSerializer


import time

_USER_SUMMARY_CACHE = {}
_STEP_SUMMARY_CACHE = {}
_WORKFLOW_STEPS_CACHE = {}


def clear_user_summary_cache(user_id=None):
    if user_id is None:
        _USER_SUMMARY_CACHE.clear()
    else:
        _USER_SUMMARY_CACHE.pop(user_id, None)


def serialize_store_summary(store):
    if not store:
        return None
    return {
        'store_id': store.store_id,
        'store_name': store.store_name,
        'type': getattr(store, 'type', None),
        'store_type': getattr(store, 'type', None),
        'area_name': store.area.area_name if getattr(store, 'area', None) else None,
        'address': getattr(store, 'address', None),
        'phone': getattr(store, 'phone', None) or '',
        'whatsapp_number': getattr(store, 'whatsapp_number', None) or '',
    }


def get_cached_workflow_steps(workflow_id):
    if not workflow_id:
        return []
    now = time.time()
    cached = _WORKFLOW_STEPS_CACHE.get(workflow_id)
    if cached and (now - cached[0]) < 30:
        return cached[1]

    steps = ApprovalStep.objects.filter(workflow_id=workflow_id).select_related(
        'assigned_role').prefetch_related('assigned_users').order_by('step_order')
    res = [
        {
            'step_id': s.step_id,
            'step_order': s.step_order,
            'step_name': s.step_name,
            'assigned_role_name': s.assigned_role.role_name if s.assigned_role else '',
            'assigned_users_ids': [u.pk for u in s.assigned_users.all()],
            'assigned_users_names': [u.full_name or u.username for u in s.assigned_users.all()],
            'is_final_step': s.is_final_step
        }
        for s in steps
    ]
    _WORKFLOW_STEPS_CACHE[workflow_id] = (now, res)
    return res


def get_cached_step_info(step):
    if not step:
        return {}
    sid = getattr(step, 'step_id', None)
    now = time.time()
    if sid:
        cached = _STEP_SUMMARY_CACHE.get(sid)
        if cached and (now - cached[0]) < 30:
            return cached[1]

    assigned_users = list(step.assigned_users.all())
    info = {
        'step_id': step.step_id,
        'step_name': step.step_name,
        'step_order': step.step_order,
        'assigned_role_name': step.assigned_role.role_name if (getattr(step, 'assigned_role', None)) else '',
        'assigned_users_names': [u.full_name or u.username for u in assigned_users],
        'assigned_users_usernames': [u.username for u in assigned_users],
        'assigned_users_ids': [u.pk for u in assigned_users],
        'workflow_id': step.workflow_id
    }
    if sid:
        _STEP_SUMMARY_CACHE[sid] = (now, info)
    return info


def serialize_user_summary(user):
    if not user:
        return None
    uid = getattr(user, 'pk', None)
    now = time.time()
    if uid:
        cached = _USER_SUMMARY_CACHE.get(uid)
        if cached and (now - cached[0]) < 30:
            return cached[1]

    profile_image_url = None
    if getattr(user, 'profile_image', None):
        try:
            profile_image_url = user.profile_image.url
        except Exception:
            profile_image_url = None

    role_name = None
    if getattr(user, 'role', None):
        role_name = getattr(user.role, 'role_name', None) or (
            user.role if isinstance(user.role, str) else None)
    if not role_name and hasattr(user, 'groups'):
        g = user.groups.first()
        if g:
            role_name = g.name

    sub_departments_data = []
    if hasattr(user, 'sub_departments'):
        try:
            sub_departments_data = [
                {
                    'sub_department_id': sd.sub_department_id,
                    'sub_department_name': sd.sub_department_name,
                }
                for sd in user.sub_departments.all()
            ]
        except Exception:
            pass

    sig_url = None
    if getattr(user, 'signature', None):
        try:
            sig_url = user.signature.url
        except Exception:
            sig_url = None

    pref_store = getattr(user, 'preferred_collection_store', None)
    sec_store = getattr(user, 'secondary_collection_store', None)
    effective_store = sec_store or pref_store

    res = {
        'id': user.pk,
        'user_id': user.pk,
        'username': getattr(user, 'username', '') or '',
        'first_name': getattr(user, 'first_name', '') or '',
        'last_name': getattr(user, 'last_name', '') or '',
        'full_name': getattr(user, 'full_name', '') or getattr(user, 'username', '') or '',
        'employee_no': getattr(user, 'employee_no', '') or '',
        'profile_image': profile_image_url,
        'signature': sig_url,
        'has_signature': bool(getattr(user, 'has_signature', False) and sig_url),
        'signature_verified': bool(getattr(user, 'has_signature', False) and sig_url and getattr(user, 'signature_verified', False)),
        'signature_status': (
            'verified'
            if (getattr(user, 'has_signature', False) and sig_url and getattr(user, 'signature_verified', False))
            else ('pending_verification' if (getattr(user, 'has_signature', False) and sig_url) else 'missing')
        ),
        'preferred_collection_store': getattr(user, 'preferred_collection_store_id', None),
        'preferred_collection_store_detail': serialize_store_summary(pref_store),
        'secondary_collection_store': getattr(user, 'secondary_collection_store_id', None),
        'secondary_collection_store_detail': serialize_store_summary(sec_store),
        'effective_collection_store_detail': serialize_store_summary(effective_store),
        'role': role_name,
        'sub_departments': sub_departments_data,
        'phone': getattr(user, 'phone', '') or '',
        'whatsapp_number': getattr(user, 'whatsapp_number', '') or '',
        'email': getattr(user, 'email', '') or '',
    }
    if uid:
        _USER_SUMMARY_CACHE[uid] = (now, res)
    return res


def object_perm_lookup(context):
    """
    Returns a callable(perm_name) -> pks the current user has that object-level permission on.
    Each permission is loaded once per response instead of once per row.
    """
    cache = context.setdefault('_object_perm_pks', {})

    def lookup(perm_name):
        if perm_name not in cache:
            from guardian.shortcuts import get_objects_for_user
            cache[perm_name] = set(get_objects_for_user(
                context['request'].user, perm_name,
                accept_global_perms=False).values_list('pk', flat=True))
        return cache[perm_name]

    return lookup


def serialize_approval_instance_summary(inst, user=None, object_perm_pks=None):
    if not inst:
        return None
    action_by_full_name = None
    if inst.action_by:
        action_by_full_name = getattr(
            inst.action_by, 'full_name', '') or inst.action_by.username

    step_info = get_cached_step_info(inst.step) if inst.step else {}
    workflow_steps = []
    if step_info.get('workflow_id'):
        workflow_steps = get_cached_workflow_steps(step_info['workflow_id'])

    can_action = False
    if user and getattr(user, 'is_authenticated', False) and inst.status == 'Pending':
        from .services import ApprovalService
        can_action = ApprovalService.can_user_action_step(
            user, inst.step, inst, object_perm_pks=object_perm_pks)

    return {
        'instance_id': inst.instance_id,
        'step_id': step_info.get('step_id'),
        'step_name': step_info.get('step_name', 'Step'),
        'step_order': step_info.get('step_order', 0),
        'assigned_role_name': step_info.get('assigned_role_name', ''),
        'assigned_users_names': step_info.get('assigned_users_names', []),
        'assigned_users_usernames': step_info.get('assigned_users_usernames', []),
        'assigned_users_ids': step_info.get('assigned_users_ids', []),
        'workflow_steps': workflow_steps,
        'can_action': can_action,
        'action_by': inst.action_by_id,
        'action_by_username': inst.action_by.username if inst.action_by else None,
        'action_by_full_name': action_by_full_name,
        'status': inst.status,
        'comments': inst.comments or '',
        'created_at': inst.created_at.isoformat() if inst.created_at else None,
        'actioned_at': inst.actioned_at.isoformat() if inst.actioned_at else None,
        'claim': inst.claim_id,
        'ledger': inst.ledger_id,
        'expense': inst.expense_id,
    }


def serialize_ticket_summary(ticket):
    if not ticket:
        return None
    sub_id = None
    sub_name = None
    dept_name = None
    nature = getattr(ticket, 'nature', None)
    if nature and getattr(nature, 'sub_department', None):
        sub_dept = nature.sub_department
        sub_id = sub_dept.sub_department_id
        sub_name = sub_dept.sub_department_name
        if getattr(sub_dept, 'department', None):
            dept_name = sub_dept.department.department_name
    elif getattr(ticket, 'department', None):
        dept_name = ticket.department.department_name

    status_obj = getattr(ticket, 'status', None)
    status_name = status_obj.status_name if status_obj else None
    status_short_code = getattr(
        status_obj, 'short_code', None) if status_obj else None
    if not status_short_code and status_name:
        STATUS_CODE_MAP = {
            'rejected': 'REJ',
            'open': 'OPN',
            'blocked': 'BLK',
            'in progress': 'PRG',
            'location approval': 'LAP',
            'completed': 'CMP',
            'reconciled': 'REC',
        }
        status_short_code = STATUS_CODE_MAP.get(status_name.lower().strip())

    store = getattr(ticket, 'store', None)
    return {
        'ticket_id': ticket.ticket_id,
        'work_order_no': ticket.work_order_no,
        'title': ticket.title,
        'store_id': store.store_id if store else None,
        'store_name': store.store_name if store else None,
        'store_type': store.type if store else None,
        'sub_department_id': sub_id,
        'sub_department_name': sub_name,
        'department_name': dept_name,
        'status': status_name,
        'status_name': status_name,
        'status_short_code': status_short_code,
    }


def serialize_receipt_summary(r):
    if not r:
        return None
    url = ''
    if getattr(r, 'file_url', None):
        try:
            url = r.file_url.url
            if getattr(r, 'uploaded_date', None):
                ts = int(r.uploaded_date.timestamp())
                url = f"{url}?v={ts}"
        except Exception:
            url = ''
    return {
        'media_id': r.media_id,
        'file_name': getattr(r, 'file_name', None) or getattr(r, 'original_file_name', None) or '',
        'file_url': url,
        'file_type': getattr(r, 'file_type', None),
        'media_type': getattr(r, 'media_type', None),
        'title': getattr(r, 'title', '') or '',
    }


class ExpenseTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExpenseType
        fields = '__all__'
        depth = 1

    def validate(self, data):
        parent = data.get('parent')
        department = data.get('department')
        if parent and department and parent.department != department:
            raise serializers.ValidationError(
                {"parent": f"Parent expense type must belong to the same department ({department.department_name})."}
            )
        return data


class ExpenseTypeWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExpenseType
        fields = '__all__'

    def validate(self, data):
        parent = data.get('parent')
        department = data.get('department')
        if parent and department and parent.department != department:
            raise serializers.ValidationError(
                {"parent": f"Parent expense type must belong to the same department ({department.department_name})."}
            )
        return data


class EmployeeRateSerializer(serializers.ModelSerializer):
    worker = serializers.PrimaryKeyRelatedField(
        queryset=CustomUser.objects.all()
    )

    class Meta:
        model = EmployeeRate
        fields = '__all__'
        depth = 1

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        if instance.worker:
            rep['worker'] = serialize_user_summary(instance.worker)
        else:
            rep['worker'] = None
        return rep


class VendorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vendor
        fields = ('vendor_id', 'vendor_name', 'phone', 'is_active', 'created_at')
        read_only_fields = ('vendor_id', 'is_active', 'created_at')

    def validate_vendor_name(self, value):
        from .models import beautify_vendor_name
        name = beautify_vendor_name(value)
        if not name:
            raise serializers.ValidationError('Vendor name is required.')
        clash = Vendor.objects.filter(vendor_name__iexact=name)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f"Vendor '{name}' already exists.")
        return name

    def validate_phone(self, value):
        return (value or '').strip()


def serialize_vendor_summary(vendor):
    if not vendor:
        return None
    return {'vendor_id': vendor.vendor_id, 'vendor_name': vendor.vendor_name, 'phone': vendor.phone}


def _strip_ai_remark_fields(rep, allowed):
    """Remove the AI remark marker and original remark unless the viewer may see them."""
    if allowed:
        return
    for field in ('is_ai_remark', 'ref_remark', 'ai_remark_at'):
        rep.pop(field, None)


class ExpenseSerializer(serializers.ModelSerializer):
    receipts = serializers.SerializerMethodField()
    approval_instances = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    reject_reason = serializers.SerializerMethodField()
    claim_status = serializers.SerializerMethodField()
    claim_detail = serializers.SerializerMethodField()
    current_step_name = serializers.SerializerMethodField()
    has_current_user_approved = serializers.SerializerMethodField()
    is_actionable_by_me = serializers.SerializerMethodField()
    ticket_details = serializers.SerializerMethodField()
    worker_detail = serializers.SerializerMethodField()
    added_by_detail = serializers.SerializerMethodField()
    credit_assigned_to_detail = serializers.SerializerMethodField()
    credit_marked_by_detail = serializers.SerializerMethodField()
    effective_payee_detail = serializers.SerializerMethodField()
    expense_type_detail = serializers.SerializerMethodField()
    sub_department_id = serializers.SerializerMethodField()
    sub_department_name = serializers.SerializerMethodField()
    vendor_detail = serializers.SerializerMethodField()
    ledger_detail = serializers.SerializerMethodField()
    is_draft = serializers.SerializerMethodField()

    class Meta:
        model = Expense
        fields = '__all__'

    def get_is_draft(self, obj):
        from apps.maintenance.drafts import is_record_draft
        return is_record_draft(obj)

    def get_vendor_detail(self, obj):
        return serialize_vendor_summary(obj.vendor) if obj.vendor_id else None

    def get_receipts(self, obj):
        return [serialize_receipt_summary(r) for r in obj.receipts.all()]

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        # Populate object representations using already-computed summaries without firing nested queries
        if instance.ticket_id and 'ticket_details' in rep:
            rep['ticket'] = rep['ticket_details']
        if instance.expense_type_id and 'expense_type_detail' in rep:
            rep['expense_type'] = rep['expense_type_detail']
        if instance.worker_id and 'worker_detail' in rep:
            rep['worker'] = rep['worker_detail']
        if instance.added_by_id and 'added_by_detail' in rep:
            rep['added_by'] = rep['added_by_detail']
        _strip_ai_remark_fields(rep, self._can_see_ai_remarks())
        return rep

    def _can_see_ai_remarks(self):
        # Cached on the serializer root so a list of expenses checks the permission once.
        root = self.root
        if not hasattr(root, '_ai_remarks_allowed'):
            from .services import can_see_ai_remarks
            root._ai_remarks_allowed = can_see_ai_remarks(self._get_request_user())
        return root._ai_remarks_allowed

    def _get_request_user(self):
        request = self.context.get('request')
        if request and getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False):
            return request.user
        return None

    def _get_sorted_approval_instances(self, obj):
        if hasattr(obj, '_cached_sorted_approval_instances'):
            return obj._cached_sorted_approval_instances
        insts = list(obj.approval_instances.all())
        insts.sort(key=lambda x: (x.created_at or timezone.now(),
                   getattr(x, 'instance_id', 0) or 0), reverse=True)
        obj._cached_sorted_approval_instances = insts
        return insts

    def _get_serialized_approval_instances(self, obj):
        user = self._get_request_user()
        cache_key = getattr(user, 'pk', None)
        if hasattr(obj, '_cached_serialized_approval_instances') and getattr(obj, '_cached_serialized_approval_instances_user', None) == cache_key:
            return obj._cached_serialized_approval_instances
        insts = self._get_sorted_approval_instances(obj)
        for inst in insts:
            if getattr(inst, 'expense_id', None) == obj.pk and 'expense' not in inst._state.fields_cache:
                inst._state.fields_cache['expense'] = obj
        perm_pks = object_perm_lookup(self.context) if user else None
        res = [serialize_approval_instance_summary(
            inst, user=user, object_perm_pks=perm_pks) for inst in insts]
        obj._cached_serialized_approval_instances_user = cache_key
        obj._cached_serialized_approval_instances = res
        return res

    def get_approval_instances(self, obj):
        return self._get_serialized_approval_instances(obj)

    def get_status_display(self, obj):
        if hasattr(obj, '_cached_status_display'):
            return obj._cached_status_display
        is_paid = getattr(obj, 'is_paid', False)
        if not is_paid and obj.claim and obj.claim.status == 'Paid':
            is_paid = True
        if not is_paid:
            if hasattr(obj, '_prefetched_objects_cache') and 'ledgers' in obj._prefetched_objects_cache:
                is_paid = any(l.status == 'Paid' for l in obj.ledgers.all())
            elif hasattr(obj, 'ledgers'):
                is_paid = obj.ledgers.filter(status='Paid').exists()
        if is_paid:
            status_val = 'Paid'
        elif obj.approved or (obj.expense_type and not obj.expense_type.approve_required):
            status_val = 'Approved'
        else:
            insts = self._get_sorted_approval_instances(obj)
            if insts:
                pending_inst = next(
                    (i for i in insts if i.status == 'Pending'), None)
                if pending_inst:
                    status_val = 'Pending Approval'
                else:
                    latest_inst = insts[0]
                    if latest_inst.status in ['Rejected', 'Rework']:
                        status_val = latest_inst.status
                    elif obj.claim and obj.claim.status in ['Rejected', 'Rework']:
                        status_val = obj.claim.status
                    else:
                        status_val = 'Pending Approval'
            elif obj.claim and obj.claim.status in ['Rejected', 'Rework']:
                status_val = obj.claim.status
            else:
                status_val = 'Pending Approval'
        obj._cached_status_display = status_val
        return status_val

    def get_claim_status(self, obj):
        return obj.claim.status if obj.claim else None

    def get_claim_detail(self, obj):
        if obj.claim:
            return {
                'claim_id': obj.claim.claim_id,
                'status': obj.claim.status,
                'reject_reason': obj.claim.reject_reason,
            }
        return None

    def get_ledger_detail(self, obj):
        """Ledger the expense sits in: directly, or through its claim bundle."""
        ledger = None
        if hasattr(obj, 'ledgers'):
            direct = list(obj.ledgers.all())
            ledger = direct[0] if direct else None
        if ledger is None and obj.claim_id and obj.claim and hasattr(obj.claim, 'ledgers'):
            via_claim = list(obj.claim.ledgers.all())
            ledger = via_claim[0] if via_claim else None
        if ledger is None:
            return None
        return {
            'ledger_id': ledger.ledger_id,
            'status': ledger.status,
            'ledger_group_id': ledger.ledger_group_id,
            'group_name': ledger.ledger_group.group_name if ledger.ledger_group_id and ledger.ledger_group else None,
        }

    def get_current_step_name(self, obj):
        if self.get_status_display(obj) != 'Pending Approval':
            return None
        for inst in self._get_serialized_approval_instances(obj):
            if inst.get('status') == 'Pending':
                return inst.get('step_name')
        return None

    def get_has_current_user_approved(self, obj):
        if self.get_status_display(obj) != 'Pending Approval':
            return False
        user = self._get_request_user()
        if not user:
            return False
        username_lower = (getattr(user, 'username', '') or '').lower()
        for inst in self._get_serialized_approval_instances(obj):
            if inst.get('status') in ('Rework', 'Rejected'):
                break
            if inst.get('status') == 'Approved':
                if inst.get('action_by') == user.pk or (
                    username_lower and (
                        inst.get('action_by_username') or '').lower() == username_lower
                ):
                    return True
        return False

    def get_is_actionable_by_me(self, obj):
        if self.get_status_display(obj) != 'Pending Approval':
            return False
        user = self._get_request_user()
        if not user:
            return False
        for inst in self._get_serialized_approval_instances(obj):
            if inst.get('status') == 'Pending':
                return bool(inst.get('can_action'))
        return False

    def get_reject_reason(self, obj):
        if self.get_status_display(obj) not in ('Rejected', 'Rework'):
            return None
        insts = self._get_sorted_approval_instances(obj)
        for inst in insts:
            if inst.status in ['Rejected', 'Rework'] and inst.comments:
                return inst.comments
        if obj.claim and obj.claim.reject_reason:
            return obj.claim.reject_reason
        return None

    def get_ticket_details(self, obj):
        return serialize_ticket_summary(obj.ticket)

    def get_sub_department_id(self, obj):
        if obj.ticket and obj.ticket.nature and obj.ticket.nature.sub_department:
            return obj.ticket.nature.sub_department.sub_department_id
        return None

    def get_sub_department_name(self, obj):
        if obj.ticket and obj.ticket.nature and obj.ticket.nature.sub_department:
            return obj.ticket.nature.sub_department.sub_department_name
        return None

    def get_worker_detail(self, obj):
        return serialize_user_summary(obj.worker)

    def get_added_by_detail(self, obj):
        return serialize_user_summary(obj.added_by)

    def get_credit_assigned_to_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'credit_assigned_to', None))

    def get_credit_marked_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'credit_marked_by', None))

    def get_effective_payee_detail(self, obj):
        return serialize_user_summary(obj.effective_payee)

    def get_expense_type_detail(self, obj):
        if obj.expense_type:
            parent = obj.expense_type.parent
            return {
                'expense_type_id': obj.expense_type.expense_type_id,
                'expense_id': obj.expense_type.expense_type_id,
                'expense_name': obj.expense_type.expense_name,
                'parent_id': parent.expense_type_id if parent else None,
                'parent_name': parent.expense_name if parent else None,
                'approve_required': obj.expense_type.approve_required,
                'default_fill': obj.expense_type.default_fill,
                'default_fill_template': obj.expense_type.default_fill_template,
                'department_name': obj.expense_type.department.department_name if obj.expense_type.department else None
            }
        return None


class ExpenseWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Expense
        fields = '__all__'
        # Set only by the AI remark tool. The vendor can be changed on an edit, but only for a
        # Credit Bill (see validate); the credit actions set it when an expense becomes one.
        read_only_fields = ('is_ai_remark', 'ref_remark', 'ai_remark_at')

    def update(self, instance, validated_data):
        # A user editing the remark by hand makes it no longer AI generated.
        # ref_remark is kept so the pre-AI original can still be looked up.
        if 'remarks' in validated_data and instance.is_ai_remark:
            if (validated_data.get('remarks') or '').strip() != (instance.remarks or '').strip():
                instance.is_ai_remark = False
        old_vendor = instance.vendor
        updated = super().update(instance, validated_data)
        if 'vendor' in validated_data and updated.vendor_id != getattr(old_vendor, 'vendor_id', None):
            from .services import create_audit_event
            request = self.context.get('request')
            create_audit_event('Expense', updated.expense_id, 'EXPENSE_VENDOR_CHANGED',
                               actor=getattr(request, 'user', None), payload={
                                   'previous_vendor_id': getattr(old_vendor, 'vendor_id', None),
                                   'previous_vendor_name': getattr(old_vendor, 'vendor_name', None),
                                   'vendor_id': updated.vendor_id,
                                   'vendor_name': updated.vendor.vendor_name if updated.vendor else None,
                               }, ip_address=request.META.get('REMOTE_ADDR') if request else None)
        return updated

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        request = self.context.get('request')
        from .services import can_see_ai_remarks
        _strip_ai_remark_fields(rep, can_see_ai_remarks(getattr(request, 'user', None)))
        return rep

    def validate(self, data):
        ticket = data.get('ticket') or (
            getattr(self.instance, 'ticket', None) if self.instance else None)
        expense_type = data.get('expense_type') or (
            getattr(self.instance, 'expense_type', None) if self.instance else None)
        if ticket and expense_type and hasattr(ticket, 'department') and hasattr(expense_type, 'department') and ticket.department and expense_type.department and expense_type.department != ticket.department:
            raise serializers.ValidationError(
                {"expense_type": f"Expense Type '{expense_type.expense_name}' does not belong to ticket department '{ticket.department.department_name}'."}
            )

        expense_date = data.get('expense_date') or (
            getattr(self.instance, 'expense_date', None) if self.instance else None)
        if ticket and expense_date and hasattr(ticket, 'created_date') and ticket.created_date:
            ticket_date = ticket.created_date.date() if hasattr(
                ticket.created_date, 'date') else ticket.created_date
            if expense_date < ticket_date:
                raise serializers.ValidationError(
                    {"expense_date": f"Expense date ({expense_date}) cannot be before the ticket creation date ({ticket_date})."}
                )

        remarks = data.get('remarks') or (
            getattr(self.instance, 'remarks', None) if self.instance else None)
        if expense_type and getattr(expense_type, 'required', False):
            if not remarks or not str(remarks).strip():
                raise serializers.ValidationError(
                    {"remarks": f"Remarks / Description is required for expense category '{expense_type.expense_name}'."}
                )

        if 'vendor' in data:
            vendor = data.get('vendor')
            is_credit = data.get('is_credit', getattr(self.instance, 'is_credit', False))
            if not self.instance or not is_credit:
                if vendor is not None:
                    raise serializers.ValidationError(
                        {"vendor": "A vendor can only be set on a Credit Bill."})
            elif vendor is None:
                raise serializers.ValidationError(
                    {"vendor": "A Credit Bill must have a vendor."})
            elif not vendor.is_active:
                raise serializers.ValidationError(
                    {"vendor": "This vendor is inactive. Select another vendor."})
        return data


def serialize_claim_expense_summary(exp, show_ai_remarks=False):
    receipts_list = []
    for r in exp.receipts.all():
        receipts_list.append({
            'media_id': r.media_id,
            'file_name': r.file_name,
            'file_url': r.file_url.url if r.file_url else '',
            'file_type': getattr(r, 'file_type', None)
        })
    store = exp.responsible_store
    exp_type = exp.expense_type
    return {
        'expense_id': exp.expense_id,
        'amount': str(exp.amount),
        'expense_date': exp.expense_date.isoformat() if exp.expense_date else None,
        'remarks': exp.remarks or '',
        'receipts': receipts_list,
        'ticket': exp.ticket_id,
        'ticket_details': serialize_ticket_summary(exp.ticket),
        'worker': exp.worker_id,
        'worker_detail': serialize_user_summary(exp.worker),
        'responsible_store': {
            'store_id': store.store_id,
            'store_name': store.store_name,
            'type': store.type,
            'store_type': store.type,
        } if store else None,
        'expense_type': exp_type.expense_type_id if exp_type else None,
        'expense_type_detail': {
            'expense_type_id': exp_type.expense_type_id,
            'expense_name': exp_type.expense_name
        } if exp_type else None,
        'is_claimed': exp.is_claimed,
        'approved': exp.approved,
        'is_credit': bool(getattr(exp, 'is_credit', False)),
        'credit_assigned_to': getattr(exp, 'credit_assigned_to_id', None),
        'credit_assigned_to_detail': serialize_user_summary(getattr(exp, 'credit_assigned_to', None)),
        'credit_marked_at': exp.credit_marked_at.isoformat() if getattr(exp, 'credit_marked_at', None) else None,
        'vendor': exp.vendor_id,
        'vendor_detail': serialize_vendor_summary(exp.vendor) if exp.vendor_id else None,
        **({
            'is_ai_remark': bool(exp.is_ai_remark),
            'ref_remark': exp.ref_remark or '',
            'ai_remark_at': exp.ai_remark_at.isoformat() if exp.ai_remark_at else None,
        } if show_ai_remarks else {}),
    }


def _get_latest_payment_receipt_url(obj):
    payments = list(obj.payments.all()) if hasattr(obj, 'payments') else []
    payments.sort(key=lambda p: (
        p.paid_at or timezone.now(), p.payment_id), reverse=True)
    for p in payments:
        if getattr(p, 'receipt_image', None):
            try:
                return p.receipt_image.url
            except Exception:
                return str(p.receipt_image)
    return None


class WorkerClaimSerializer(serializers.ModelSerializer):
    worker_detail = serializers.SerializerMethodField()
    approved_by_detail = serializers.SerializerMethodField()
    ticket_details = serializers.SerializerMethodField()
    expenses = serializers.SerializerMethodField()
    approval_history = serializers.SerializerMethodField()
    approval_instances = serializers.SerializerMethodField()
    ledger_details = serializers.SerializerMethodField()
    payment_receipt_image = serializers.SerializerMethodField()
    assigned_cash_office_detail = serializers.SerializerMethodField()
    assigned_cash_officer_detail = serializers.SerializerMethodField()
    cash_office_assignment_mode = serializers.SerializerMethodField()
    cash_office_assignment_label = serializers.SerializerMethodField()
    last_transferred_by_detail = serializers.SerializerMethodField()
    transfer_history = serializers.SerializerMethodField()
    active_otp_status = serializers.SerializerMethodField()
    collected_by_detail = serializers.SerializerMethodField()
    paid_by_detail = serializers.SerializerMethodField()
    paid_cash_office_detail = serializers.SerializerMethodField()
    can_current_user_pay = serializers.SerializerMethodField()
    payment_access_reason = serializers.SerializerMethodField()
    can_current_user_transfer = serializers.SerializerMethodField()
    transfer_access_reason = serializers.SerializerMethodField()

    class Meta:
        model = WorkerClaim
        fields = '__all__'

    def _get_pay_settings(self):
        if 'pay_settings' in self.context:
            return self.context['pay_settings']
        if not hasattr(self, '_cached_pay_settings'):
            self._cached_pay_settings = PaymentSettings.get_settings()
        return self._cached_pay_settings

    def _get_payment_access(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        from .services import can_user_handle_bundle_payment
        return can_user_handle_bundle_payment(user, obj, pay_settings=self._get_pay_settings())

    def _get_transfer_access(self, obj):
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        from .services import can_user_transfer_bundle
        return can_user_transfer_bundle(user, obj, pay_settings=self._get_pay_settings())

    def get_assigned_cash_office_detail(self, obj):
        if getattr(obj, 'is_credit_bundle', False):
            pay_settings = self._get_pay_settings()
            store = pay_settings.default_collection_store or obj.assigned_cash_office
            return serialize_store_summary(store)
        store = obj.assigned_cash_office
        if store is None and obj.worker:
            from .services import resolve_worker_collection_store
            store = resolve_worker_collection_store(
                obj.worker, pay_settings=self._get_pay_settings())
        return serialize_store_summary(store)

    def get_assigned_cash_officer_detail(self, obj):
        if getattr(obj, 'is_credit_bundle', False):
            return None
        return serialize_user_summary(getattr(obj, 'assigned_cash_officer', None))

    def get_cash_office_assignment_mode(self, obj):
        if getattr(obj, 'is_credit_bundle', False):
            return 'main_cash_office_only'
        from .services import is_bundle_manually_transferred
        return 'manual_transfer' if is_bundle_manually_transferred(obj) else 'auto_selected'

    def get_cash_office_assignment_label(self, obj):
        mode = self.get_cash_office_assignment_mode(obj)
        if mode == 'main_cash_office_only':
            return 'Main CO Only'
        return 'Manual' if mode == 'manual_transfer' else 'Auto'

    def get_last_transferred_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'last_transferred_by', None))

    def get_transfer_history(self, obj):
        logs = list(obj.transfer_logs.all()) if hasattr(
            obj, 'transfer_logs') else []
        logs.sort(key=lambda l: (l.transferred_at or timezone.now(),
                  l.transfer_id), reverse=True)
        return [
            {
                'transfer_id': l.transfer_id,
                'claim': l.claim_id,
                'from_cash_office': l.from_cash_office_id,
                'from_cash_office_detail': serialize_store_summary(l.from_cash_office),
                'from_cash_officer': l.from_cash_officer_id,
                'from_cash_officer_detail': serialize_user_summary(l.from_cash_officer),
                'to_cash_office': l.to_cash_office_id,
                'to_cash_office_detail': serialize_store_summary(l.to_cash_office),
                'to_cash_officer': l.to_cash_officer_id,
                'to_cash_officer_detail': serialize_user_summary(l.to_cash_officer),
                'transferred_by': l.transferred_by_id,
                'transferred_by_detail': serialize_user_summary(l.transferred_by),
                'reason': l.reason,
                'transferred_at': l.transferred_at.isoformat() if l.transferred_at else None,
            }
            for l in logs
        ]

    def get_active_otp_status(self, obj):
        now = timezone.now()
        otps = list(obj.payment_otps.all()) if hasattr(
            obj, 'payment_otps') else []
        active = None
        for otp in sorted(otps, key=lambda o: (o.created_at or now, o.otp_id), reverse=True):
            if not otp.is_used and not otp.is_cancelled and otp.expires_at and otp.expires_at > now:
                active = otp
                break
        if not active:
            return {'has_active_otp': False}
        collector_user = getattr(
            active, 'collector', None) or getattr(obj, 'worker', None)
        return {
            'has_active_otp': True,
            'otp_id': active.otp_id,
            'expires_at': active.expires_at.isoformat(),
            'remaining_seconds': max(0, int((active.expires_at - now).total_seconds())),
            'cash_office': serialize_store_summary(active.cash_office),
            'cash_officer_id': active.cash_officer_id,
            'cash_officer_name': (
                (active.cash_officer.full_name or active.cash_officer.username)
                if active.cash_officer else None
            ),
            'collector_id': collector_user.pk if collector_user else None,
            'collector_name': (
                (collector_user.full_name or collector_user.username)
                if collector_user else None
            ),
            'is_alternate_collector': bool(
                collector_user and getattr(
                    obj, 'worker_id', None) and collector_user.pk != obj.worker_id
            ),
            'failed_attempts': active.failed_attempts,
            'created_at': active.created_at.isoformat() if active.created_at else None,
        }

    def get_collected_by_detail(self, obj):
        payments = list(obj.payments.all()) if hasattr(obj, 'payments') else []
        if not payments:
            return None
        payments.sort(key=lambda p: (
            p.paid_at or timezone.now(), p.payment_id), reverse=True)
        latest = payments[0]
        return serialize_user_summary(getattr(latest, 'collected_by', None))

    def _get_latest_payment(self, obj):
        if 'payments' in getattr(obj, '_prefetched_objects_cache', {}):
            return max(obj.payments.all(),
                       key=lambda p: (p.paid_at, p.payment_id), default=None)
        payment = obj.payments.select_related(
            'paid_by', 'cash_office').order_by('-paid_at', '-payment_id').first()
        if not payment and getattr(obj, 'ledger_id', None):
            payment = obj.ledger.payments.select_related(
                'paid_by', 'cash_office').order_by('-paid_at', '-payment_id').first()
        return payment

    def get_paid_by_detail(self, obj):
        if obj.status != 'Paid':
            return None
        payment = self._get_latest_payment(obj)
        if payment and payment.paid_by:
            return serialize_user_summary(payment.paid_by)
        if getattr(obj, 'ledger', None) and getattr(obj.ledger, 'paid_by', None):
            return serialize_user_summary(obj.ledger.paid_by)
        return None

    def get_paid_cash_office_detail(self, obj):
        if obj.status != 'Paid':
            return None
        payment = self._get_latest_payment(obj)
        if payment and payment.cash_office:
            return {
                'store_id': payment.cash_office.store_id,
                'store_name': payment.cash_office.store_name,
            }
        return None

    def get_can_current_user_pay(self, obj):
        allowed, _ = self._get_payment_access(obj)
        return bool(allowed)

    def get_payment_access_reason(self, obj):
        _, reason = self._get_payment_access(obj)
        return reason or None

    def get_can_current_user_transfer(self, obj):
        allowed, _ = self._get_transfer_access(obj)
        return bool(allowed)

    def get_transfer_access_reason(self, obj):
        _, reason = self._get_transfer_access(obj)
        return reason or None

    def get_payment_receipt_image(self, obj):
        return _get_latest_payment_receipt_url(obj)

    def get_worker_detail(self, obj):
        return serialize_user_summary(obj.worker)

    def get_approved_by_detail(self, obj):
        return serialize_user_summary(obj.approved_by)

    def get_ticket_details(self, obj):
        if obj.ticket:
            return serialize_ticket_summary(obj.ticket)
        # In-memory scan of prefetched expenses
        for exp in obj.expenses.all():
            if exp.ticket:
                return serialize_ticket_summary(exp.ticket)
        return None

    def get_expenses(self, obj):
        root = self.root
        if not hasattr(root, '_ai_remarks_allowed'):
            from .services import can_see_ai_remarks
            request = self.context.get('request')
            root._ai_remarks_allowed = can_see_ai_remarks(getattr(request, 'user', None))
        return [
            serialize_claim_expense_summary(exp, show_ai_remarks=root._ai_remarks_allowed)
            for exp in obj.expenses.all()
        ]

    def get_approval_history(self, obj):
        request = self.context.get('request')
        user = request.user if request else None
        insts = list(obj.approval_instances.all())
        insts.sort(key=lambda x: (x.step.step_order if x.step else 0,
                   x.created_at or timezone.now()))
        perm_pks = object_perm_lookup(self.context) if user else None
        return [serialize_approval_instance_summary(
            inst, user=user, object_perm_pks=perm_pks) for inst in insts]

    def get_approval_instances(self, obj):
        return self.get_approval_history(obj)

    def get_ledger_details(self, obj):
        ledgers = list(obj.ledgers.all())
        if ledgers:
            ledger = ledgers[0]
            group_name = ledger.ledger_group.group_name if ledger.ledger_group else f"Ledger Batch #{ledger.ledger_id}"
            is_completed = bool(
                ledger.ledger_group and ledger.ledger_group.is_completed and ledger.status in ('Approved', 'Paid'))
            return {
                'ledger_id': ledger.ledger_id,
                'ledger_group_id': ledger.ledger_group_id,
                'group_name': group_name,
                'status': ledger.status,
                'is_completed': is_completed,
                'created_at': ledger.created_at.isoformat() if ledger.created_at else None
            }
        return None


class WorkerClaimWriteSerializer(serializers.ModelSerializer):
    expense_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True)

    class Meta:
        model = WorkerClaim
        fields = '__all__'


class ReconciliationSerializer(serializers.ModelSerializer):
    verified_by = UserBriefSerializer(read_only=True)

    class Meta:
        model = Reconciliation
        fields = '__all__'
        depth = 1


class LedgerBatchSerializer(serializers.ModelSerializer):
    sub_departments_detail = SubDepartmentSerializer(
        source='sub_departments', many=True, read_only=True)

    class Meta:
        model = LedgerBatch
        fields = '__all__'


class LedgerBatchWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerBatch
        fields = '__all__'

    def validate_sub_departments(self, sub_departments):
        instance = self.instance
        instance_pk = instance.pk if instance else None

        for subdept in sub_departments:
            existing_batch = LedgerBatch.objects.exclude(
                pk=instance_pk).filter(sub_departments=subdept).first()
            if existing_batch:
                raise serializers.ValidationError(
                    f"Sub-department '{subdept.sub_department_name}' is already assigned to Ledger Batch '{existing_batch.batch_name}'. A sub-department cannot belong to multiple Ledger Batches."
                )
        return sub_departments


class LedgerGroupSerializer(serializers.ModelSerializer):
    created_by_detail = serializers.SerializerMethodField()
    completed_by_detail = serializers.SerializerMethodField()
    paid_by_detail = serializers.SerializerMethodField()
    ledgers_count = serializers.SerializerMethodField()

    class Meta:
        model = LedgerGroup
        fields = '__all__'

    def validate_group_name(self, value):
        clean_name = value.strip() if value else ''
        if not clean_name:
            raise serializers.ValidationError("Group name is required.")
        qs = LedgerGroup.objects.filter(group_name__iexact=clean_name)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                f"A Ledger Group named '{clean_name}' already exists. Group names must be unique.")
        return clean_name

    def get_ledgers_count(self, obj):
        if hasattr(obj, 'annotated_ledgers_count'):
            return obj.annotated_ledgers_count
        if hasattr(obj, 'ledgers'):
            return len(obj.ledgers.all())
        return 0

    def get_created_by_detail(self, obj):
        return serialize_user_summary(obj.created_by)

    def get_completed_by_detail(self, obj):
        return serialize_user_summary(obj.completed_by)

    status = serializers.SerializerMethodField()

    def get_status(self, obj):
        if getattr(obj, 'is_paid', False):
            return 'Paid'
        ledgers = list(obj.ledgers.all()) if hasattr(obj, 'ledgers') else []
        if ledgers:
            statuses = [getattr(l, 'status', 'Draft') for l in ledgers]
            if all(s == 'Paid' for s in statuses):
                return 'Paid'
            if any(s == 'Rework' for s in statuses):
                return 'Rework'
            if any(s in ('In Review', 'Submitted', 'Pending') for s in statuses):
                return 'In Review'
            if any(s == 'Rejected' for s in statuses):
                return 'Rejected'
            if all(s in ('Approved', 'Paid') for s in statuses):
                return 'Approved'
            return 'Draft'
        if getattr(obj, 'is_completed', False):
            return 'Approved'
        return 'Draft'

    def get_paid_by_detail(self, obj):
        return serialize_user_summary(obj.paid_by)


class LedgerSerializer(serializers.ModelSerializer):
    bundles = WorkerClaimSerializer(many=True, read_only=True)
    expenses = ExpenseSerializer(many=True, read_only=True)
    created_by_detail = serializers.SerializerMethodField()
    ledger_group_detail = LedgerGroupSerializer(
        source='ledger_group', read_only=True)
    ledger_batch_detail = LedgerBatchSerializer(
        source='ledger_batch', read_only=True)
    store_detail = serializers.SerializerMethodField()
    approval_history = serializers.SerializerMethodField()
    payment_receipt_image = serializers.SerializerMethodField()

    class Meta:
        model = Ledger
        fields = '__all__'

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        scoped_claim_ids = self.context.get('scoped_claim_ids')
        if scoped_claim_ids is not None:
            from decimal import Decimal
            scoped_total = sum(
                (Decimal(str(b.get('total_claimed_amount') or '0'))
                 for b in (rep.get('bundles') or [])),
                Decimal('0.000'),
            )
            rep['total_amount'] = f"{scoped_total:.3f}"
        return rep

    def get_payment_receipt_image(self, obj):
        return _get_latest_payment_receipt_url(obj)

    def get_created_by_detail(self, obj):
        return serialize_user_summary(obj.created_by)

    def get_store_detail(self, obj):
        if obj.store:
            from apps.stores.serializers import StoreSerializer
            return StoreSerializer(obj.store).data
        return None

    def get_approval_history(self, obj):
        request = self.context.get('request')
        user = request.user if request else None
        insts = list(obj.approval_instances.all())
        insts.sort(key=lambda x: (x.step.step_order if x.step else 0,
                   x.created_at or timezone.now()))
        perm_pks = object_perm_lookup(self.context) if user else None
        return [serialize_approval_instance_summary(
            inst, user=user, object_perm_pks=perm_pks) for inst in insts]


class LedgerWriteSerializer(serializers.ModelSerializer):
    bundle_ids = serializers.ListField(
        child=serializers.IntegerField(), required=True, write_only=True)

    class Meta:
        model = Ledger
        fields = '__all__'


class ApprovalStepSerializer(serializers.ModelSerializer):
    role_name = serializers.CharField(
        source='assigned_role.role_name', read_only=True)
    assigned_users_detail = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalStep
        fields = '__all__'

    def validate(self, attrs):
        assigned_role = attrs.get('assigned_role')
        assigned_users = attrs.get('assigned_users')
        if assigned_role and assigned_users:
            raise serializers.ValidationError(
                "Please specify either Assigned Role (Role-wise) OR Assigned Users (User-wise), but not both.")
        return attrs

    def get_assigned_users_detail(self, obj):
        return [
            {
                'user_id': u.pk,
                'username': u.username,
                'full_name': getattr(u, 'full_name', '') or u.username
            }
            for u in obj.assigned_users.all()
        ]


class ApprovalWorkflowSerializer(serializers.ModelSerializer):
    steps = ApprovalStepSerializer(many=True, read_only=True)

    class Meta:
        model = ApprovalWorkflow
        fields = '__all__'


class ApprovalInstanceSerializer(serializers.ModelSerializer):
    step_name = serializers.CharField(source='step.step_name', read_only=True)
    step_order = serializers.IntegerField(
        source='step.step_order', read_only=True)
    assigned_role_name = serializers.CharField(
        source='step.assigned_role.role_name', read_only=True)
    assigned_users_ids = serializers.SerializerMethodField()
    assigned_users_names = serializers.SerializerMethodField()
    assigned_users_usernames = serializers.SerializerMethodField()
    action_by_username = serializers.CharField(
        source='action_by.username', read_only=True)
    action_by_full_name = serializers.SerializerMethodField()
    target_summary = serializers.SerializerMethodField()
    workflow_steps = serializers.SerializerMethodField()
    approval_history = serializers.SerializerMethodField()
    can_action = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalInstance
        fields = '__all__'

    def get_assigned_users_ids(self, obj):
        if obj.step:
            return [u.pk for u in obj.step.assigned_users.all()]
        return []

    def get_assigned_users_names(self, obj):
        if obj.step:
            return [u.full_name or u.username for u in obj.step.assigned_users.all()]
        return []

    def get_assigned_users_usernames(self, obj):
        if obj.step:
            return [u.username for u in obj.step.assigned_users.all()]
        return []

    def get_action_by_full_name(self, obj):
        if obj.action_by:
            return obj.action_by.full_name or obj.action_by.username
        return None

    def _object_perm_pks(self, perm_name):
        """Pks the current user has object-level `perm_name` on, loaded once per response."""
        return object_perm_lookup(self.context)(perm_name)

    def get_can_action(self, obj):
        request = self.context.get('request')
        if not request or not request.user or not request.user.is_authenticated:
            return False
        from .services import ApprovalService
        return ApprovalService.can_user_action_step(
            request.user, obj.step, obj, object_perm_pks=self._object_perm_pks)

    def get_approval_history(self, obj):
        request = self.context.get('request')
        history_cache = self.context.setdefault('_history_cache', {})
        cache_key = f"claim_{obj.claim_id}" if obj.claim_id else (
            f"ledger_{obj.ledger_id}" if obj.ledger_id else (f"expense_{obj.expense_id}" if obj.expense_id else None))
        if cache_key and cache_key in history_cache:
            return history_cache[cache_key]

        target = obj.claim or obj.ledger or obj.expense
        if target:
            from .services import ApprovalService
            if 'approval_instances' in getattr(target, '_prefetched_objects_cache', {}):
                instances = target.approval_instances.all()
            else:
                instances = target.approval_instances.select_related(
                    'step', 'step__assigned_role', 'action_by').prefetch_related('step__assigned_users')
            instances = sorted(
                instances, key=lambda i: (i.step.step_order, i.created_at))
            res = [
                {
                    'instance_id': inst.instance_id,
                    'step_id': inst.step_id if inst.step else None,
                    'step_order': inst.step.step_order if inst.step else 0,
                    'step_name': inst.step.step_name if inst.step else 'Step',
                    'assigned_role_name': inst.step.assigned_role.role_name if (inst.step and inst.step.assigned_role) else '',
                    'assigned_users_names': [u.full_name or u.username for u in inst.step.assigned_users.all()] if inst.step else [],
                    'assigned_users_ids': [u.pk for u in inst.step.assigned_users.all()] if inst.step else [],
                    'can_action': ApprovalService.can_user_action_step(request.user, inst.step, inst, object_perm_pks=self._object_perm_pks) if (request and request.user and request.user.is_authenticated and inst.status == 'Pending') else False,
                    'action_by_username': inst.action_by.username if inst.action_by else None,
                    'action_by_full_name': (inst.action_by.full_name or inst.action_by.username) if inst.action_by else None,
                    'status': inst.status,
                    'comments': inst.comments or '',
                    'actioned_at': inst.actioned_at.isoformat() if inst.actioned_at else None,
                    'created_at': inst.created_at.isoformat() if inst.created_at else None,
                }
                for inst in instances
            ]
            if cache_key:
                history_cache[cache_key] = res
            return res
        return []

    def get_workflow_steps(self, obj):
        if obj.step and obj.step.workflow:
            steps = sorted(obj.step.workflow.steps.all(),
                           key=lambda s: s.step_order)
            return [
                {
                    'step_id': s.step_id,
                    'step_order': s.step_order,
                    'step_name': s.step_name,
                    'assigned_role_name': s.assigned_role.role_name if s.assigned_role else '',
                    'assigned_users_ids': [u.pk for u in s.assigned_users.all()],
                    'assigned_users_names': [u.full_name or u.username for u in s.assigned_users.all()],
                    'is_final_step': s.is_final_step
                }
                for s in steps
            ]
        return []

    def get_target_summary(self, obj):
        """Every step of one target shows the same summary, so it is built once per response."""
        cache = self.context.setdefault('_target_summary_cache', {})
        key = (obj.claim_id, obj.ledger_id, obj.expense_id)
        if key not in cache:
            short = self.context.get('short_target_summary')
            cache[key] = (self._build_short_target_summary(obj) if short
                          else self._build_target_summary(obj))
        return cache[key]

    def _build_short_target_summary(self, obj):
        """The same values as _build_target_summary, without the bills, tickets and receipts."""
        if obj.claim:
            claim = obj.claim
            first_exp = next(iter(claim.expenses.all()), None)
            if first_exp and first_exp.responsible_store:
                store_name = first_exp.responsible_store.store_name
            else:
                store_name = claim.ticket.store.store_name if claim.ticket and claim.ticket.store else None
            return {
                'type': 'Bundle',
                'id': claim.claim_id,
                'label': f"Worker Claim Bundle {claim.claim_id}",
                'worker': claim.worker.full_name or claim.worker.username if claim.worker else 'N/A',
                'amount': str(claim.total_claimed_amount),
                'store_name': store_name,
            }
        if obj.ledger:
            return {
                'type': 'Ledger',
                'id': obj.ledger.ledger_id,
                'label': f"Ledger Batch #{obj.ledger.ledger_id}",
                'amount': str(obj.ledger.total_amount),
                'store_name': obj.ledger.store.store_name if obj.ledger.store else 'General Location',
            }
        if obj.expense:
            exp = obj.expense
            store = exp.responsible_store or (exp.ticket.store if exp.ticket else None)
            return {
                'type': 'Expense',
                'id': exp.expense_id,
                'label': f"Single Expense {exp.expense_id}",
                'worker': exp.worker.full_name or exp.worker.username if exp.worker else 'N/A',
                'amount': str(exp.amount),
                'store_name': store.store_name if store else 'General Location',
            }
        return None

    def _build_target_summary(self, obj):
        if obj.claim:
            claim_expenses = list(obj.claim.expenses.all())
            first_exp = claim_expenses[0] if claim_expenses else None
            store_name = first_exp.responsible_store.store_name if first_exp and first_exp.responsible_store else (
                obj.claim.ticket.store.store_name if obj.claim.ticket and getattr(obj.claim.ticket, 'store', None) else None)
            ticket_info = None
            if obj.claim.ticket:
                ticket_info = {
                    'ticket_id': obj.claim.ticket.ticket_id,
                    'work_order_no': obj.claim.ticket.work_order_no,
                    'title': obj.claim.ticket.title,
                }
            elif first_exp and first_exp.ticket:
                ticket_info = {
                    'ticket_id': first_exp.ticket.ticket_id,
                    'work_order_no': first_exp.ticket.work_order_no,
                    'title': first_exp.ticket.title,
                }

            from apps.common.serializers import MediaSerializer
            expenses_list = []
            tickets_list = []
            seen_tids = set()

            for exp in claim_expenses:
                t_info = None
                if exp.ticket:
                    t_info = {
                        'ticket_id': exp.ticket.ticket_id,
                        'work_order_no': exp.ticket.work_order_no,
                        'title': exp.ticket.title,
                    }
                    if exp.ticket.ticket_id not in seen_tids:
                        seen_tids.add(exp.ticket.ticket_id)
                        tickets_list.append(t_info)

                expenses_list.append({
                    'expense_id': exp.expense_id,
                    'amount': str(exp.amount),
                    'expense_date': str(exp.expense_date) if exp.expense_date else None,
                    'expense_type_name': exp.expense_type.expense_name if exp.expense_type else '',
                    'remarks': exp.remarks or '',
                    'store_name': exp.responsible_store.store_name if exp.responsible_store else (exp.ticket.store.store_name if exp.ticket and exp.ticket.store else None),
                    'store_type': exp.responsible_store.type if exp.responsible_store else (exp.ticket.store.type if exp.ticket and exp.ticket.store else None),
                    'ticket': t_info,
                    'receipts': [serialize_receipt_summary(r) for r in exp.receipts.all()] if hasattr(exp, 'receipts') else []
                })

            return {
                'type': 'Bundle',
                'id': obj.claim.claim_id,
                'label': f"Worker Claim Bundle {obj.claim.claim_id}",
                'worker': obj.claim.worker.full_name or obj.claim.worker.username if obj.claim.worker else 'N/A',
                'amount': str(obj.claim.total_claimed_amount),
                'store_name': store_name,
                'ticket': ticket_info,
                'tickets': tickets_list,
                'period_from': str(obj.claim.period_from) if obj.claim.period_from else None,
                'period_to': str(obj.claim.period_to) if obj.claim.period_to else None,
                'remarks': obj.claim.remarks or '',
                'expenses': expenses_list,
            }
        elif obj.ledger:
            tickets_list = []
            seen_tids = set()

            # Serialize bundles associated with this ledger
            bundles_list = []
            ledger_bundles = list(obj.ledger.bundles.all())

            for bundle in ledger_bundles:
                bundle_expenses = []
                for exp in bundle.expenses.all():
                    t_info = serialize_ticket_summary(exp.ticket)
                    if t_info and exp.ticket.ticket_id not in seen_tids:
                        seen_tids.add(exp.ticket.ticket_id)
                        tickets_list.append(t_info)

                    bundle_expenses.append({
                        'expense_id': exp.expense_id,
                        'amount': str(exp.amount),
                        'expense_date': str(exp.expense_date) if exp.expense_date else None,
                        'expense_type_name': exp.expense_type.expense_name if exp.expense_type else '',
                        'expense_type_detail': {'expense_name': exp.expense_type.expense_name} if exp.expense_type else None,
                        'remarks': exp.remarks or '',
                        'worker': exp.worker.full_name or exp.worker.username if exp.worker else 'N/A',
                        'worker_detail': serialize_user_summary(exp.worker),
                        'added_by': exp.added_by.full_name or exp.added_by.username if exp.added_by else None,
                        'added_by_detail': serialize_user_summary(exp.added_by),
                        'store_name': exp.responsible_store.store_name if exp.responsible_store else (exp.ticket.store.store_name if exp.ticket and exp.ticket.store else None),
                        'store_type': exp.responsible_store.type if exp.responsible_store else (exp.ticket.store.type if exp.ticket and exp.ticket.store else None),
                        'ticket': t_info,
                        'ticket_details': t_info,
                        'receipts': [serialize_receipt_summary(r) for r in exp.receipts.all()] if hasattr(exp, 'receipts') else []
                    })

                b_ticket = serialize_ticket_summary(bundle.ticket)
                if b_ticket and bundle.ticket.ticket_id not in seen_tids:
                    seen_tids.add(bundle.ticket.ticket_id)
                    tickets_list.append(b_ticket)

                bundles_list.append({
                    'claim_id': bundle.claim_id,
                    'worker': bundle.worker.full_name or bundle.worker.username if bundle.worker else 'N/A',
                    'worker_detail': serialize_user_summary(bundle.worker),
                    'total_claimed_amount': str(bundle.total_claimed_amount),
                    'status': bundle.status,
                    'period_from': str(bundle.period_from) if bundle.period_from else None,
                    'period_to': str(bundle.period_to) if bundle.period_to else None,
                    'remarks': bundle.remarks or '',
                    'ticket': b_ticket,
                    'ticket_details': b_ticket,
                    'expenses': bundle_expenses,
                })

            # Serialize direct ledger expenses (if any)
            ledger_expenses = list(obj.ledger.expenses.all())
            expenses_list = []
            for exp in ledger_expenses:
                t_info = serialize_ticket_summary(exp.ticket)
                if t_info and exp.ticket.ticket_id not in seen_tids:
                    seen_tids.add(exp.ticket.ticket_id)
                    tickets_list.append(t_info)

                expenses_list.append({
                    'expense_id': exp.expense_id,
                    'amount': str(exp.amount),
                    'expense_date': str(exp.expense_date) if exp.expense_date else None,
                    'expense_type_name': exp.expense_type.expense_name if exp.expense_type else '',
                    'expense_type_detail': {'expense_name': exp.expense_type.expense_name} if exp.expense_type else None,
                    'remarks': exp.remarks or '',
                    'worker': exp.worker.full_name or exp.worker.username if exp.worker else 'N/A',
                    'worker_detail': serialize_user_summary(exp.worker),
                    'added_by': exp.added_by.full_name or exp.added_by.username if exp.added_by else None,
                    'added_by_detail': serialize_user_summary(exp.added_by),
                    'store_name': exp.responsible_store.store_name if exp.responsible_store else (exp.ticket.store.store_name if exp.ticket and exp.ticket.store else None),
                    'store_type': exp.responsible_store.type if exp.responsible_store else (exp.ticket.store.type if exp.ticket and exp.ticket.store else None),
                    'ticket': t_info,
                    'ticket_details': t_info,
                    'receipts': [serialize_receipt_summary(r) for r in exp.receipts.all()] if hasattr(exp, 'receipts') else []
                })

            return {
                'type': 'Ledger',
                'id': obj.ledger.ledger_id,
                'label': f"Ledger Batch #{obj.ledger.ledger_id}",
                'amount': str(obj.ledger.total_amount),
                'store_name': obj.ledger.store.store_name if obj.ledger.store else 'General Location',
                'tickets': tickets_list,
                'remarks': obj.ledger.remarks or '',
                'bundles': bundles_list,
                'expenses': expenses_list,
            }
        elif obj.expense:
            exp = obj.expense
            st = exp.responsible_store or (
                exp.ticket.store if exp.ticket else None)
            ticket_info = None
            if exp.ticket:
                ticket_info = {
                    'ticket_id': exp.ticket.ticket_id,
                    'work_order_no': exp.ticket.work_order_no,
                    'title': exp.ticket.title,
                }

            receipts_data = []
            if hasattr(exp, 'receipts'):
                receipts_data = [serialize_receipt_summary(
                    r) for r in exp.receipts.all()]

            ticket_attachments = []
            if exp.ticket and hasattr(exp.ticket, 'attachments'):
                ticket_attachments = [serialize_receipt_summary(
                    a) for a in exp.ticket.attachments.all()]

            return {
                'type': 'Expense',
                'id': exp.expense_id,
                'label': f"Single Expense {exp.expense_id}",
                'worker': exp.worker.full_name or exp.worker.username if exp.worker else 'N/A',
                'amount': str(exp.amount),
                'store_name': st.store_name if st else 'General Location',
                'expense_date': str(exp.expense_date) if exp.expense_date else None,
                'expense_type_name': exp.expense_type.expense_name if exp.expense_type else '',
                'remarks': exp.remarks or '',
                'ticket': ticket_info,
                'receipts': receipts_data,
                'ticket_attachments': ticket_attachments,
            }
        return None


class AuditEventSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(
        source='actor.username', read_only=True)
    actor_full_name = serializers.SerializerMethodField()
    actor_role = serializers.SerializerMethodField()
    step_names = serializers.SerializerMethodField()

    class Meta:
        model = AuditEvent
        fields = '__all__'

    def get_actor_full_name(self, obj):
        actor = getattr(obj, 'actor', None)
        if not actor:
            return None
        return getattr(actor, 'full_name', None) or actor.username

    def get_actor_role(self, obj):
        actor = getattr(obj, 'actor', None)
        role = getattr(actor, 'role', None) if actor else None
        return getattr(role, 'role_name', None) if role else None

    def get_step_names(self, obj):
        """Resolve approval step ids referenced in the payload to readable step names."""
        payload = obj.payload if isinstance(obj.payload, dict) else {}
        step_map = self.context.get('approval_step_names')
        if step_map is None:
            step_map = {
                s.step_id: s.step_name
                for s in ApprovalStep.objects.only('step_id', 'step_name')
            }
            self.context['approval_step_names'] = step_map
        resolved = {}
        for key in ('step_id', 'next_step_id'):
            raw = payload.get(key)
            try:
                sid = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                sid = None
            if sid is not None and sid in step_map:
                resolved[key] = step_map[sid]
        return resolved


class PaymentSettingsSerializer(serializers.ModelSerializer):
    default_collection_store_detail = serializers.SerializerMethodField()
    updated_by_detail = serializers.SerializerMethodField()

    class Meta:
        model = PaymentSettings
        fields = [
            'settings_id',
            'default_collection_store',
            'default_collection_store_detail',
            'otp_expiry_minutes',
            'otp_length',
            'max_otp_attempts',
            'worker_poll_interval_seconds',
            'require_otp_for_single_payment',
            'auto_generate_receipt',
            'require_signatures_for_auto_receipt',
            'enable_manual_receipt_upload',
            'cash_officer_visibility_mode',
            'strict_cash_officer_assignment',
            'allow_main_cash_office_override',
            'allow_self_signature_setup',
            'enable_print_all_unsigned_slips',
            'enable_download_all_signed_slips',
            'updated_at',
            'updated_by',
            'updated_by_detail',
        ]
        read_only_fields = ['settings_id', 'updated_at', 'updated_by']

    def get_default_collection_store_detail(self, obj):
        return serialize_store_summary(getattr(obj, 'default_collection_store', None))

    def get_updated_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'updated_by', None))

    def validate_otp_expiry_minutes(self, value):
        if value < 1 or value > 120:
            raise serializers.ValidationError(
                "OTP expiry must be between 1 and 120 minutes.")
        return value

    def validate_otp_length(self, value):
        if value < 4 or value > 12:
            raise serializers.ValidationError(
                "OTP length must be between 4 and 12 digits.")
        return value

    def validate_max_otp_attempts(self, value):
        if value < 1 or value > 20:
            raise serializers.ValidationError(
                "Max OTP attempts must be between 1 and 20.")
        return value

    def validate_worker_poll_interval_seconds(self, value):
        if value < 2 or value > 120:
            raise serializers.ValidationError(
                "Worker polling interval must be between 2 and 120 seconds.")
        return value


class BundleTransferLogSerializer(serializers.ModelSerializer):
    from_cash_office_detail = serializers.SerializerMethodField()
    from_cash_officer_detail = serializers.SerializerMethodField()
    to_cash_office_detail = serializers.SerializerMethodField()
    to_cash_officer_detail = serializers.SerializerMethodField()
    transferred_by_detail = serializers.SerializerMethodField()

    class Meta:
        model = BundleTransferLog
        fields = '__all__'

    def get_from_cash_office_detail(self, obj):
        return serialize_store_summary(getattr(obj, 'from_cash_office', None))

    def get_from_cash_officer_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'from_cash_officer', None))

    def get_to_cash_office_detail(self, obj):
        return serialize_store_summary(getattr(obj, 'to_cash_office', None))

    def get_to_cash_officer_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'to_cash_officer', None))

    def get_transferred_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'transferred_by', None))


class PaymentSerializer(serializers.ModelSerializer):
    paid_by_username = serializers.CharField(
        source='paid_by.username', read_only=True)
    paid_by_detail = serializers.SerializerMethodField()
    collected_by_detail = serializers.SerializerMethodField()
    cash_office_detail = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = '__all__'

    def get_paid_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'paid_by', None))

    def get_collected_by_detail(self, obj):
        return serialize_user_summary(getattr(obj, 'collected_by', None))

    def get_cash_office_detail(self, obj):
        return serialize_store_summary(getattr(obj, 'cash_office', None))
