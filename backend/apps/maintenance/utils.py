from django.db import transaction
from django.core.exceptions import ValidationError


def is_admin_or_office_admin(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_staff', False):
        return True
    role_name = (getattr(user.role, 'role_name', '') or '').lower(
    ).strip() if hasattr(user, 'role') and user.role else ''
    if any(r in role_name for r in ('office administrator', 'office admin', 'administrator', 'admin', 'main_admin', 'main administrator')):
        return True
    if getattr(user, 'pk', None):
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        if any(any(r in g for r in ('office administrator', 'office admin', 'administrator', 'admin', 'main_admin', 'main administrator')) for g in user_groups_lower):
            return True
    return False


def get_value_from_path(obj, path):
    """
    Recursively extracts the value from the object given a nested path.
    e.g. 'store.name', 'created_by.username', 'allocations.status', 'attachments'.

    If path points to ManyToMany or reverse ForeignKey:
        - Return the related manager.
    """
    if not path:
        return obj
    parts = path.split('.')
    return _get_value_from_path_parts(obj, parts)


def _get_value_from_path_parts(obj, parts):
    if obj is None:
        return None
    if not parts:
        return obj

    current_part = parts[0]
    remaining_parts = parts[1:]

    from django.db.models import Manager
    from django.db.models.query import QuerySet

    # If the object is a manager or queryset, evaluate subsequent parts on all items
    if isinstance(obj, (Manager, QuerySet)):
        results = []
        for item in obj.all():
            val = _get_value_from_path_parts(item, parts)
            if isinstance(val, list):
                results.extend(val)
            else:
                results.append(val)
        return results

    try:
        if isinstance(obj, dict):
            val = obj.get(current_part)
        else:
            val = getattr(obj, current_part)
    except AttributeError:
        return None

    return _get_value_from_path_parts(val, remaining_parts)


def compare_values(obj_value, rule_value):
    """
    Normalizes types and checks if obj_value matches rule_value.
    - If obj_value is an iterable/manager (excluding strings/dicts), checks if rule_value is in it.
    - Otherwise compares string representation.
    """
    rule_str = str(rule_value) if rule_value is not None else ""

    from django.db.models import Manager
    from django.db.models.query import QuerySet
    if isinstance(obj_value, (Manager, QuerySet)):
        obj_value = list(obj_value.all())

    if isinstance(obj_value, (list, tuple, set)):
        return any(str(item) == rule_str for item in obj_value)

    return str(obj_value) == rule_str


def set_value_on_path(obj, path, value):
    """
    Sets a value on an object given a nested or flat path.
    If the path is flat, e.g. 'priority':
        - Check if the field is a ForeignKey/relation. If so, query/resolve it.
        - Otherwise, set the attribute directly.
    If path is nested, e.g. 'store.name', navigate to the parent object and set it there.
    """
    if not path:
        return

    parts = path.split('.')
    parent = obj
    for part in parts[:-1]:
        parent = getattr(parent, part, None)
        if parent is None:
            return

    field_name = parts[-1]

    # Check if field is a relation (e.g. ForeignKey) on parent
    from django.db.models import fields
    try:
        model_field = parent._meta.get_field(field_name)
    except Exception:
        model_field = None

    if model_field and model_field.is_relation:
        # Resolve the related model
        related_model = model_field.related_model

        # Try to find a matching object
        related_obj = None
        if value:
            # 1. Try finding by primary key (ID)
            try:
                related_obj = related_model.objects.get(pk=value)
            except (related_model.DoesNotExist, ValueError):
                # 2. Try finding by name field (e.g., status_name, priority_name, username, etc.)
                name_fields = [f.name for f in related_model._meta.get_fields(
                ) if isinstance(f, (fields.CharField, fields.TextField))]
                for name_field in name_fields:
                    try:
                        related_obj = related_model.objects.get(
                            **{name_field: value})
                        break
                    except (related_model.DoesNotExist, ValueError, TypeError):
                        continue
        setattr(parent, field_name, related_obj)
    else:
        # Standard field: set type appropriately
        if isinstance(model_field, fields.BooleanField):
            if str(value).lower() in ('true', '1', 'yes'):
                value = True
            elif str(value).lower() in ('false', '0', 'no'):
                value = False
        setattr(parent, field_name, value)


def change_status(obj, new_status, changed_by=None, remarks=None):
    """
    Applies the active status change rules for transitioning from obj.status to new_status.
    Runs delete rules and then check rules.
    If all checks pass, updates status and saves obj.
    """
    current_status = obj.status
    if not current_status:
        # No current status, just save
        obj.status = new_status
        if changed_by:
            obj._changed_by = changed_by
        if remarks:
            obj._remarks = remarks
        obj.save()
        return

    from apps.maintenance.models import StatusChangeRule, Status

    # Resolve new_status if it's a PK or status name
    if not isinstance(new_status, Status):
        try:
            new_status = Status.objects.get(pk=new_status)
        except (Status.DoesNotExist, ValueError):
            new_status = Status.objects.get(status_name=new_status)

    rules = StatusChangeRule.objects.filter(
        from_status=current_status,
        to_status=new_status,
        is_active=True
    )

    from .drafts import is_ticket_draft
    was_draft = is_ticket_draft(obj)

    with transaction.atomic():
        # 1. Run delete rules
        deleted_warnings = []
        for rule in rules.filter(mode="delete"):
            related_val = get_value_from_path(obj, rule.path)
            from django.db.models import Manager
            from django.db.models.query import QuerySet
            deleted_any = False
            if isinstance(related_val, (Manager, QuerySet)):
                if related_val.exists():
                    related_val.all().delete()
                    deleted_any = True
            elif hasattr(related_val, 'all') and callable(getattr(related_val, 'all')):
                if related_val.all().exists():
                    related_val.all().delete()
                    deleted_any = True
            elif hasattr(related_val, 'delete') and callable(getattr(related_val, 'delete')):
                if related_val:
                    related_val.delete()
                    deleted_any = True
            if deleted_any and rule.message:
                deleted_warnings.append(rule.message)

        obj._deleted_warnings = deleted_warnings

        # 2. Run set rules
        for rule in rules.filter(mode="set"):
            set_value_on_path(obj, rule.path, rule.value)

        # 3. Run warning rules
        for rule in rules.filter(mode="warning"):
            val = get_value_from_path(obj, rule.path)
            failed = False
            if rule.value is None or rule.value == "":
                if rule.type == "field":
                    if val is None or val == "":
                        failed = True
                elif rule.type == "related":
                    exists = False
                    if hasattr(val, 'exists') and callable(val.exists):
                        exists = val.exists()
                    elif isinstance(val, (list, tuple, set)):
                        exists = len(val) > 0
                    elif val:
                        exists = True
                    if not exists:
                        failed = True
            else:
                if not compare_values(val, rule.value):
                    failed = True
            if failed and rule.message:
                deleted_warnings.append(rule.message)

        # 4. Run check rules
        acting_user = changed_by or getattr(obj, '_changed_by', None)
        is_exempt = is_admin_or_office_admin(acting_user)

        for rule in rules.filter(mode="check"):
            # Office Admin & Administrator can bypass work_logs check rule when moving to Location Approval
            if is_exempt and rule.path == 'work_logs' and new_status.status_name.lower().strip() == 'location approval':
                continue

            val = get_value_from_path(obj, rule.path)

            # Check if rule.value is empty/null
            if rule.value is None or rule.value == "":
                if rule.type == "field":
                    if val is None or val == "":
                        raise ValidationError(rule.message)
                elif rule.type == "related":
                    exists = False
                    if hasattr(val, 'exists') and callable(val.exists):
                        exists = val.exists()
                    elif isinstance(val, (list, tuple, set)):
                        exists = len(val) > 0
                    elif val:
                        exists = True
                    if not exists:
                        raise ValidationError(rule.message)
            else:
                # Compare the object value with rule.value
                if not compare_values(val, rule.value):
                    raise ValidationError(rule.message)

        # Validation: Strictly prohibit moving to Location Approval if any allocated worker has not logged work hours (exempt Office Admin & Administrator)
        if new_status.status_name.lower().strip() == 'location approval' and not is_exempt:
            allocations = obj.allocations.all()
            if not allocations.exists():
                raise ValidationError(
                    "Cannot move ticket to Location Approval: No workers are allocated to this ticket. At least one worker must be assigned and have logged work hours.")
            missing_workers = []
            for alloc in allocations:
                if not obj.work_logs.filter(worker=alloc.worker).exists():
                    name = alloc.worker.full_name or alloc.worker.username or f"Worker #{alloc.worker.pk}"
                    missing_workers.append(name)
            if missing_workers:
                raise ValidationError(
                    f"Cannot move ticket to Location Approval: The following allocated worker(s) have not logged their work hours: {', '.join(missing_workers)}. All allocated workers must log their work hours before applying for location approval.")

        # Update status and save
        obj._bypass_status_rule = True
        try:
            obj.status = new_status
            if new_status.status_name.lower() == 'in progress':
                if not obj.approved_by and changed_by:
                    obj.approved_by = changed_by
                    from django.utils import timezone
                    obj.approved_date = timezone.now()
            elif new_status.status_name.lower() == 'rejected':
                if not obj.rejected_by and changed_by:
                    obj.rejected_by = changed_by
                    from django.utils import timezone
                    obj.rejected_date = timezone.now()
            if changed_by:
                obj._changed_by = changed_by
            if remarks:
                obj._remarks = remarks
            obj.save()
        finally:
            obj._bypass_status_rule = False

        # Approving an emergency ticket turns its draft work into counted work.
        from .drafts import is_ticket_draft, activate_ticket_drafts
        if was_draft and not is_ticket_draft(obj):
            transaction.on_commit(
                lambda: activate_ticket_drafts(obj, actor=changed_by))


def can_change_ticket_created_date(user):
    """Only super admins, or users given the permission explicitly."""
    if not user or getattr(user, 'is_anonymous', True):
        return False
    return bool(user.is_superuser or user.has_perm('maintenance.can_change_ticket_created_date'))


def generate_work_order_no(store=None, nature=None, at=None):
    """
    Generates a unique work order number for a ticket.
    mode = 1 (before 01-01-2027): [store_short_code]-[DDMMYY]-[hhmmA/P]
    mode = 2 (from 01-01-2027):   [store_short_code]-[DDMMYY]-[subdept_short_code][count]
    `at` is the ticket's created date and time (defaults to now).
    """
    import re
    import uuid
    import time
    from datetime import datetime
    from django.utils import timezone
    from apps.maintenance.models import Ticket

    if at is not None:
        now = timezone.localtime(at) if timezone.is_aware(at) else at
    else:
        now = timezone.localtime(timezone.now()) if timezone.is_aware(
            timezone.now()) else datetime.now()

    # Automatically switch to mode = 2 from 01-01-2027 (change condition to `if True:` to force mode 2)
    mode = 2 if now.date() >= datetime(2027, 1, 1).date() else 1

    store_obj = store
    if isinstance(store, (int, str)):
        from apps.stores.models import Store
        store_obj = Store.objects.filter(pk=store).first()

    if mode == 1:
        if store_obj and getattr(store_obj, 'short_code', None) and str(store_obj.short_code).strip():
            short_code = str(store_obj.short_code).strip().upper()

            date_str = now.strftime("%d%m%y")
            am_pm = now.strftime("%p")[0].upper()  # 'A' for AM, 'P' for PM
            # hhmmA/P, e.g. 1026A
            time_no_sec = f"{now.strftime('%I%M')}{am_pm}"

            candidate = f"{short_code}-{date_str}-{time_no_sec}"

            if not Ticket.objects.filter(work_order_no=candidate).exists():
                return candidate

            # If work order number is repeating, add seconds
            # hhmmssA/P, e.g. 102645A
            time_with_sec = f"{now.strftime('%I%M%S')}{am_pm}"
            candidate_sec = f"{short_code}-{date_str}-{time_with_sec}"

            if not Ticket.objects.filter(work_order_no=candidate_sec).exists():
                return candidate_sec

            # If still repeating (same second collision), append suffix
            counter = 1
            while True:
                candidate_suffix = f"{short_code}-{date_str}-{time_with_sec}-{counter}"
                if not Ticket.objects.filter(work_order_no=candidate_suffix).exists():
                    return candidate_suffix
                counter += 1

    elif mode == 2:
        store_code = (
            str(store_obj.short_code).strip().upper()
            if store_obj and getattr(store_obj, 'short_code', None) and str(store_obj.short_code).strip()
            else 'WO'
        )

        nature_obj = nature
        if isinstance(nature, (int, str)):
            from apps.maintenance.models import WorkNature
            nature_obj = WorkNature.objects.select_related(
                'sub_department').filter(pk=nature).first()

        sub_dept = getattr(nature_obj, 'sub_department',
                           None) if nature_obj else None
        if sub_dept:
            raw_sd_code = getattr(sub_dept, 'short_code', None)
            if raw_sd_code and str(raw_sd_code).strip():
                subdept_code = str(raw_sd_code).strip().upper()
            else:
                cleaned = re.sub(r'[^A-Za-z0-9]', '',
                                 sub_dept.sub_department_name or '').upper()
                subdept_code = cleaned[:2] or 'GE'
        else:
            subdept_code = 'GEN'

        # Running counter per sub-department: take the highest number already
        # issued for this sub-department code (across all stores/dates) and add 1.
        suffix_re = re.compile(
            rf'-{re.escape(subdept_code)}(\d+)$', re.IGNORECASE)
        existing = Ticket.objects.filter(
            work_order_no__iregex=rf'-{re.escape(subdept_code)}[0-9]+$'
        ).values_list('work_order_no', flat=True)
        last_no = 0
        for wo in existing:
            m = suffix_re.search(wo or '')
            if m:
                last_no = max(last_no, int(m.group(1)))
        count = last_no + 1

        date_str = now.strftime("%d%m%y")
        while True:
            candidate = f"{store_code}-{date_str}-{subdept_code}{count}"
            if not Ticket.objects.filter(work_order_no=candidate).exists():
                return candidate
            count += 1

    return f"WO-{int(time.time())}-{uuid.uuid4().hex[:4].upper()}"
