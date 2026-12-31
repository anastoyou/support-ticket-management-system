from rest_framework import serializers
from .models import Role, CustomUser


class RoleSerializer(serializers.ModelSerializer):
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = ['role_id', 'role_name', 'permissions']

    def get_permissions(self, obj):
        from django.contrib.auth.models import Group
        # A list repeats the same few roles on every row, so look each one up once per response.
        cache = self.context.setdefault('_role_permissions', {})
        if obj.role_name not in cache:
            try:
                group = Group.objects.get(name=obj.role_name)
                cache[obj.role_name] = list(
                    group.permissions.values_list('codename', flat=True))
            except Group.DoesNotExist:
                cache[obj.role_name] = []
        return cache[obj.role_name]


def ensure_office_admin_default_nature(user, department_id=None):
    """
    If user role is Office Administrator, ensure default 'Office' SubDepartment 
    and 'Office Related' WorkNature are assigned under the selected department.
    """
    if not user or not user.role:
        return
    role_name = (user.role.role_name or '').strip().lower()
    if 'office admin' not in role_name and 'office administrator' not in role_name:
        return

    from apps.stores.models import SubDepartment, Department
    from apps.maintenance.models import WorkNature, NatureWorker

    target_dept = None
    if department_id:
        try:
            target_dept = Department.objects.get(pk=department_id)
        except Department.DoesNotExist:
            pass

    if not target_dept:
        # Check if user already has a subdepartment assigned
        first_sub = user.sub_departments.select_related('department').first()
        if first_sub and first_sub.department:
            target_dept = first_sub.department

    if not target_dept:
        target_dept = Department.objects.filter(
            department_name__icontains='admin').first()
    if not target_dept:
        target_dept = Department.objects.first()
    if not target_dept:
        target_dept = Department.objects.create(
            department_name='Administration')

    # 1. Get or create 'Office' SubDepartment under target_dept
    office_subdept = SubDepartment.objects.filter(
        department=target_dept,
        sub_department_name__iexact='office'
    ).first()
    if not office_subdept:
        office_subdept = SubDepartment.objects.filter(
            department=target_dept,
            sub_department_name__icontains='office'
        ).first()
    if not office_subdept:
        office_subdept = SubDepartment.objects.create(
            sub_department_name='Office',
            department=target_dept
        )

    # 2. Add Office subdepartment exclusively to user's sub_departments
    user.sub_departments.set([office_subdept])

    # 3. Get or create 'Office Related' WorkNature under this specific office_subdept
    office_nature = WorkNature.objects.filter(
        sub_department=office_subdept,
        nature_name__iexact='office related'
    ).first()
    if not office_nature:
        office_nature = WorkNature.objects.filter(
            sub_department=office_subdept,
            nature_name__icontains='office'
        ).first()
    if not office_nature:
        office_nature = WorkNature.objects.create(
            nature_name='Office Related',
            sub_department=office_subdept,
            active=True
        )

    # 4. Remove any existing nature links for this user that belong to other non-office subdepartments
    NatureWorker.objects.filter(worker=user).exclude(
        nature__sub_department=office_subdept).delete()

    # 5. Assign NatureWorker to link user to office_nature
    NatureWorker.objects.get_or_create(nature=office_nature, worker=user)


def assign_role_group(user):
    if user.role:
        from django.contrib.auth.models import Group
        group_name = user.role.role_name
        group, created = Group.objects.get_or_create(name=group_name)
        user.groups.set([group])
        ensure_office_admin_default_nature(user)


def is_administrator_actor(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.strip().lower()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    return role_name in ('administrator', 'admin', 'office admin', 'office administrator')


def save_user_signature(user, signature_file=None, actor=None, auto_verify=False):
    """
    Validates, normalizes (transparent ink PNG), and saves an uploaded user signature image
    directly to media on CustomUser.signature. Digital canvas drawings are rejected; only real
    image file uploads are permitted. Sets verification status according to `auto_verify`.
    """
    import io
    import uuid
    from PIL import Image
    from django.core.files.base import ContentFile
    from django.core.exceptions import ValidationError
    from django.utils import timezone

    if signature_file is None or not hasattr(signature_file, 'read'):
        raise ValidationError(
            "Please upload a signature image file (PNG, JPG, WEBP). Digital drawing is not accepted."
        )

    raw_bytes = signature_file.read()
    if not raw_bytes:
        raise ValidationError("Uploaded signature image file is empty.")

    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except Exception:
        raise ValidationError("Uploaded signature is not a valid image file.")

    from apps.accounts.signature_utils import strip_signature_background

    img = img.convert('RGBA')
    width, height = img.size
    if width < 10 or height < 10:
        raise ValidationError("Signature image is too small.")

    # Convert bright/white and shaded paper backgrounds to transparent so uploaded scans layer cleanly onto receipts
    img, has_ink, _ = strip_signature_background(img)

    if not has_ink:
        raise ValidationError(
            "Signature image appears blank. Please upload a clear signature image.")

    bbox = img.getchannel('A').getbbox()
    if bbox:
        pad = 8
        crop_box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(width, bbox[2] + pad),
            min(height, bbox[3] + pad),
        )
        img = img.crop(crop_box)

    max_w, max_h = 600, 220
    if img.width > max_w or img.height > max_h:
        img.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    img.save(out, format='PNG')
    out.seek(0)

    if user.signature:
        try:
            user.signature.delete(save=False)
        except Exception:
            pass

    filename = f"sig_{user.pk or 'user'}_{uuid.uuid4().hex[:8]}.png"
    user.signature.save(filename, ContentFile(out.getvalue()), save=False)
    user.has_signature = True
    if auto_verify:
        user.signature_verified = True
        user.signature_verified_by = actor
        user.signature_verified_at = timezone.now()
    else:
        user.signature_verified = False
        user.signature_verified_by = None
        user.signature_verified_at = None
    user.save(update_fields=[
        'signature',
        'has_signature',
        'signature_verified',
        'signature_verified_by',
        'signature_verified_at',
    ])
    try:
        from apps.finance.serializers import clear_user_summary_cache
        clear_user_summary_cache(user.pk)
    except Exception:
        pass
    return user


def clear_user_signature(user):
    if user.signature:
        try:
            user.signature.delete(save=False)
        except Exception:
            pass
    user.signature = None
    user.has_signature = False
    user.signature_verified = False
    user.signature_verified_by = None
    user.signature_verified_at = None
    user.save(update_fields=[
        'signature',
        'has_signature',
        'signature_verified',
        'signature_verified_by',
        'signature_verified_at',
    ])
    try:
        from apps.finance.serializers import clear_user_summary_cache
        clear_user_summary_cache(user.pk)
    except Exception:
        pass
    return user


def _serialize_store_brief(store):
    if not store:
        return None
    return {
        'store_id': store.store_id,
        'store_name': str(store),
        'raw_store_name': store.store_name,
        'short_code': store.short_code,
        'type': store.type,
        'address': store.address,
    }


def prefetch_user_relations(queryset):
    """
    Load everything CustomUserSerializer reads in bulk. Without this a user list
    runs dozens of queries per user and can exceed the IIS proxy timeout.
    """
    from django.db.models import Prefetch
    from apps.maintenance.models import Allocation
    return queryset.prefetch_related(
        'role',
        'signature_verified_by',
        'preferred_collection_store',
        'secondary_collection_store',
        'accessible_stores__area',
        'accessible_stores__manager',
        'sub_departments__department',
        'rates',
        'skilled_natures__nature__sub_department__department',
        'skilled_natures__nature__default_priority',
        'managed_store__area',
        Prefetch(
            'allocations',
            queryset=Allocation.objects.filter(
                ticket__status__status_name__iexact='in progress'
            ).only('allocation_id', 'worker_id'),
            to_attr='prefetched_in_progress_allocations',
        ),
    )


class CustomUserSerializer(serializers.ModelSerializer):
    hourly_rate = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, write_only=True, allow_null=True)
    skills = serializers.ListField(
        child=serializers.IntegerField(), required=False, write_only=True)
    effective_from = serializers.DateField(
        required=False, write_only=True, allow_null=True)
    effective_to = serializers.DateField(
        required=False, write_only=True, allow_null=True)

    class Meta:
        model = CustomUser
        extra_kwargs = {
            'password': {'write_only': True},
            'signature': {'required': False, 'allow_null': True},
            'has_signature': {'read_only': True},
            'signature_verified': {'read_only': True},
            'signature_verified_at': {'read_only': True},
            'signature_verified_by': {'read_only': True},
        }
        fields = [
            'user_id', 'username', 'email', 'first_name', 'last_name',
            'employee_no', 'full_name', 'phone', 'whatsapp_number', 'profile_image',
            'signature', 'has_signature',
            'signature_verified', 'signature_verified_by', 'signature_verified_at',
            'preferred_collection_store', 'secondary_collection_store',
            'role', 'accessible_stores', 'sub_departments', 'active', 'password',
            'hourly_rate', 'skills', 'effective_from', 'effective_to'
        ]

    def validate_profile_image(self, value):
        if value:
            from apps.accounts.validators import validate_profile_image_is_human
            from django.core.exceptions import ValidationError
            try:
                validate_profile_image_is_human(value)
            except ValidationError as e:
                raise serializers.ValidationError(e.messages[0])
        return value

    def validate(self, attrs):
        active = attrs.get(
            'active', self.instance.active if self.instance else True)
        if active:
            # 1. Role is required
            role = attrs.get(
                'role', self.instance.role if self.instance else None)
            if not role:
                raise serializers.ValidationError(
                    {"role": "Role is required to approve this employee."}
                )

            # 2. Accessible store is required (except for Management and global administrative roles)
            role_name = (role.role_name or '').strip().lower() if role else ''
            is_global_role = any(r in role_name for r in [
                'management', 'office admin', 'office administrator',
                'administrator', 'main admin', 'main administrator'
            ])

            stores = attrs.get('accessible_stores', [])
            if self.instance and 'accessible_stores' not in attrs:
                stores = list(self.instance.accessible_stores.all())

            if not stores and not is_global_role:
                raise serializers.ValidationError(
                    {"accessible_stores": "To approve this employee, you must assign at least one store allocation."}
                )

            # 3. Check if Office vs Technical employee
            sub_depts = attrs.get('sub_departments', [])
            if self.instance and 'sub_departments' not in attrs:
                sub_depts = list(self.instance.sub_departments.all())

            sd_names = [sd.sub_department_name.strip().lower()
                        for sd in sub_depts]
            has_technical_dept = any(name != 'office' for name in sd_names)

            # Check if role has technician permissions
            from django.contrib.auth.models import Group
            group_perms = []
            if role:
                try:
                    group = Group.objects.get(name=role.role_name)
                    group_perms = list(
                        group.permissions.values_list('codename', flat=True))
                except Group.DoesNotExist:
                    pass
            is_tech_role = 'complete_ticket' in group_perms or 'technician' in (
                role.role_name or '').lower()

            is_office_admin = role and ('office admin' in role.role_name.lower(
            ) or 'office administrator' in role.role_name.lower())

            acts_as_tech = is_tech_role or has_technical_dept

            if acts_as_tech and not is_office_admin:
                # Skills required
                skills = attrs.get('skills', None)
                if skills is None and self.instance:
                    skills = list(self.instance.skilled_natures.all())
                if not skills:
                    raise serializers.ValidationError(
                        {"skills": "To approve this employee, you must assign at least one technical skill."}
                    )

                # Hourly rate required
                hourly_rate = attrs.get('hourly_rate', None)
                if hourly_rate is None and self.instance:
                    latest_rate = self.instance.rates.order_by(
                        '-effective_from', '-rate_id').first()
                    hourly_rate = latest_rate.hourly_rate if latest_rate else None
                if 'office' not in sd_names and hourly_rate in [None, '']:
                    raise serializers.ValidationError(
                        {"hourly_rate": "Hourly wage rate is required to approve this employee."}
                    )

        return attrs

    @staticmethod
    def _can_edit_collection_store(user):
        if not user or not getattr(user, 'is_authenticated', False):
            return False
        if getattr(user, 'is_superuser', False):
            return True
        role_name = (user.role.role_name or '').strip(
        ).lower() if getattr(user, 'role', None) else ''
        if any(r in role_name for r in ('administrator', 'admin', 'office admin', 'office administrator')):
            return True
        return user.has_perm('accounts.change_collection_store') or user.has_perm('accounts.change_customuser')

    def create(self, validated_data):
        hourly_rate = validated_data.pop('hourly_rate', None)
        skills = validated_data.pop('skills', None)
        password = validated_data.pop('password', None)
        effective_from = validated_data.pop('effective_from', None)
        effective_to = validated_data.pop('effective_to', None)
        signature_file = validated_data.pop('signature', None)

        request = self.context.get('request')
        req_user = getattr(request, 'user', None) if request else None
        if not self._can_edit_collection_store(req_user):
            validated_data.pop('preferred_collection_store', None)
            validated_data.pop('secondary_collection_store', None)

        if not validated_data.get('preferred_collection_store'):
            from apps.finance.models import PaymentSettings
            default_store = PaymentSettings.get_settings().default_collection_store
            if default_store is not None:
                validated_data['preferred_collection_store'] = default_store

        # Enforce department restriction for non-superusers
        if request and request.user and not request.user.is_superuser:
            from apps.maintenance.models import WorkNature
            req_user = request.user
            req_dept_ids = set(
                sd.department_id for sd in req_user.sub_departments.all())
            if req_dept_ids:
                if 'sub_departments' in validated_data:
                    validated_data['sub_departments'] = [
                        sd for sd in validated_data['sub_departments']
                        if sd.department_id in req_dept_ids
                    ]
                if skills:
                    skills = [
                        sid for sid in skills
                        if WorkNature.objects.filter(pk=sid, sub_department__department_id__in=req_dept_ids).exists()
                    ]

        # Ensure username defaults to employee_no if not present
        if 'username' not in validated_data and 'employee_no' in validated_data:
            validated_data['username'] = validated_data['employee_no']

        user = super().create(validated_data)
        if password:
            user.set_password(password)
            user.save()

        if signature_file:
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                save_user_signature(
                    user,
                    signature_file=signature_file,
                    actor=req_user,
                    auto_verify=is_administrator_actor(req_user),
                )
            except DjangoValidationError as e:
                raise serializers.ValidationError({'signature': e.messages[0]})

        # Assign role-based permission group
        assign_role_group(user)
        try:
            from apps.finance.serializers import clear_user_summary_cache
            clear_user_summary_cache(user.pk)
        except Exception:
            pass

        # Create EmployeeRate if hourly_rate is provided
        if hourly_rate not in [None, '']:
            from apps.finance.models import EmployeeRate
            from django.utils import timezone
            eff_from = effective_from or timezone.now().date()
            EmployeeRate.objects.create(
                worker=user,
                hourly_rate=hourly_rate,
                effective_from=eff_from,
                effective_to=effective_to
            )

        # Associate multiple worker skills (NatureWorker)
        if skills:
            from apps.maintenance.models import NatureWorker, WorkNature
            for skill_id in skills:
                try:
                    nature = WorkNature.objects.get(pk=skill_id)
                    NatureWorker.objects.get_or_create(
                        worker=user, nature=nature)
                except WorkNature.DoesNotExist:
                    pass

        return user

    def update(self, instance, validated_data):
        hourly_rate = validated_data.pop('hourly_rate', None)
        skills = validated_data.pop('skills', None)
        password = validated_data.pop('password', None)
        effective_from = validated_data.pop('effective_from', None)
        effective_to = validated_data.pop('effective_to', None)
        signature_file = validated_data.pop('signature', None)

        request = self.context.get('request')
        req_user = getattr(request, 'user', None) if request else None
        if not self._can_edit_collection_store(req_user):
            validated_data.pop('preferred_collection_store', None)
            validated_data.pop('secondary_collection_store', None)

        collection_store_changed = (
            'preferred_collection_store' in validated_data
            or 'secondary_collection_store' in validated_data
        )
        if 'preferred_collection_store' in validated_data and validated_data['preferred_collection_store'] is None:
            from apps.finance.models import PaymentSettings
            default_store = PaymentSettings.get_settings().default_collection_store
            if default_store is not None:
                validated_data['preferred_collection_store'] = default_store

        # Enforce department restriction for non-superusers
        if request and request.user and not request.user.is_superuser:
            from apps.maintenance.models import WorkNature
            req_user = request.user
            req_dept_ids = set(
                sd.department_id for sd in req_user.sub_departments.all())
            if req_dept_ids:
                if 'sub_departments' in validated_data:
                    validated_data['sub_departments'] = [
                        sd for sd in validated_data['sub_departments']
                        if sd.department_id in req_dept_ids
                    ]
                if skills:
                    skills = [
                        sid for sid in skills
                        if WorkNature.objects.filter(pk=sid, sub_department__department_id__in=req_dept_ids).exists()
                    ]

        user = super().update(instance, validated_data)
        if password:
            user.set_password(password)
            user.save()

        if signature_file:
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                save_user_signature(
                    user,
                    signature_file=signature_file,
                    actor=req_user,
                    auto_verify=is_administrator_actor(req_user),
                )
            except DjangoValidationError as e:
                raise serializers.ValidationError({'signature': e.messages[0]})

        # Assign role-based permission group
        assign_role_group(user)
        try:
            from apps.finance.serializers import clear_user_summary_cache
            clear_user_summary_cache(user.pk)
        except Exception:
            pass

        if collection_store_changed:
            try:
                from apps.finance.services import sync_worker_untransferred_bundles
                sync_worker_untransferred_bundles(user)
            except Exception:
                pass

        # Manage employee rate update
        if hourly_rate not in [None, '']:
            from apps.finance.models import EmployeeRate
            from django.utils import timezone
            from decimal import Decimal
            # Check current active rate
            latest_rate = instance.rates.order_by(
                '-effective_from', '-rate_id').first()
            if not latest_rate or latest_rate.hourly_rate != Decimal(str(hourly_rate)):
                eff_from = effective_from or timezone.now().date()
                EmployeeRate.objects.create(
                    worker=instance,
                    hourly_rate=Decimal(str(hourly_rate)),
                    effective_from=eff_from,
                    effective_to=effective_to
                )

        # Manage worker skills update
        if skills is not None:
            from apps.maintenance.models import NatureWorker, WorkNature
            # Exclude/delete removed skills
            instance.skilled_natures.exclude(nature_id__in=skills).delete()
            # Add new skills
            for skill_id in skills:
                try:
                    nature = WorkNature.objects.get(pk=skill_id)
                    NatureWorker.objects.get_or_create(
                        worker=instance, nature=nature)
                except WorkNature.DoesNotExist:
                    pass

        return user

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        # Import serializers locally to avoid circular dependencies
        from apps.accounts.serializers import RoleSerializer
        from apps.stores.serializers import StoreSerializer, SubDepartmentSerializer
        from apps.maintenance.serializers import WorkNatureSerializer

        # Populate nested objects for reads
        # Roles and stores repeat across users, so serialize each one once per response.
        role_cache = self.context.setdefault('_role_representations', {})
        if instance.role and instance.role_id not in role_cache:
            role_cache[instance.role_id] = RoleSerializer(instance.role).data
        representation['role'] = role_cache[instance.role_id] if instance.role else None

        store_cache = self.context.setdefault('_store_representations', {})
        accessible_stores = []
        for store in instance.accessible_stores.all():
            if store.pk not in store_cache:
                store_cache[store.pk] = StoreSerializer(store).data
            accessible_stores.append(store_cache[store.pk])
        representation['accessible_stores'] = accessible_stores
        sub_department_cache = self.context.setdefault(
            '_sub_department_representations', {})
        sub_departments = []
        for sub_department in instance.sub_departments.all():
            if sub_department.pk not in sub_department_cache:
                sub_department_cache[sub_department.pk] = SubDepartmentSerializer(
                    sub_department).data
            sub_departments.append(sub_department_cache[sub_department.pk])
        representation['sub_departments'] = sub_departments

        sig_url = None
        if getattr(instance, 'signature', None):
            try:
                sig_url = instance.signature.url
            except Exception:
                sig_url = None
        has_sig = bool(getattr(instance, 'has_signature', False) and sig_url)
        sig_verified = bool(has_sig and getattr(
            instance, 'signature_verified', False))
        vb = getattr(instance, 'signature_verified_by',
                     None) if sig_verified else None
        representation['signature'] = sig_url
        representation['has_signature'] = has_sig
        representation['signature_verified'] = sig_verified
        representation['signature_verified_by'] = vb.pk if vb else None
        representation['signature_verified_by_name'] = (
            vb.full_name or vb.username) if vb else None
        representation['signature_verified_at'] = (
            instance.signature_verified_at.isoformat()
            if (sig_verified and getattr(instance, 'signature_verified_at', None))
            else None
        )
        representation['signature_status'] = (
            'verified' if sig_verified else (
                'pending_verification' if has_sig else 'missing')
        )

        pref_store = getattr(instance, 'preferred_collection_store', None)
        sec_store = getattr(instance, 'secondary_collection_store', None)
        if pref_store is None:
            if '_default_collection_store' not in self.context:
                from apps.finance.models import PaymentSettings
                self.context['_default_collection_store'] = (
                    PaymentSettings.get_settings().default_collection_store)
            pref_store = self.context['_default_collection_store']
            representation['preferred_collection_store'] = pref_store.store_id if pref_store else None
        effective_store = sec_store or pref_store
        representation['preferred_collection_store_detail'] = _serialize_store_brief(
            pref_store)
        representation['secondary_collection_store_detail'] = _serialize_store_brief(
            sec_store)
        representation['effective_collection_store_detail'] = _serialize_store_brief(
            effective_store)

        collectable = []
        seen_store_ids = set()
        for s in (pref_store, sec_store):
            if s and s.store_id not in seen_store_ids:
                seen_store_ids.add(s.store_id)
                collectable.append(_serialize_store_brief(s))
        representation['collectable_cash_offices'] = collectable

        # Add current hourly rate
        rates = sorted(
            instance.rates.all(),
            key=lambda r: (r.effective_from, r.rate_id), reverse=True)
        latest_rate = rates[0] if rates else None
        representation['hourly_rate'] = str(
            latest_rate.hourly_rate) if latest_rate else None

        # Add rates history
        representation['rates'] = [
            {
                "rate_id": r.rate_id,
                "hourly_rate": str(r.hourly_rate),
                "effective_from": str(r.effective_from),
                "effective_to": str(r.effective_to) if r.effective_to else None
            }
            for r in rates
        ]

        # Add skills
        nature_cache = self.context.setdefault('_nature_representations', {})
        skills = []
        for skill in instance.skilled_natures.all():
            if skill.nature_id not in nature_cache:
                nature_cache[skill.nature_id] = WorkNatureSerializer(skill.nature).data
            skills.append(nature_cache[skill.nature_id])
        representation['skills'] = skills

        # Add managed store details if exists
        managed_store = getattr(instance, 'managed_store', None)
        if managed_store:
            representation['managed_store'] = {
                'store_id': managed_store.store_id,
                'store_name': managed_store.store_name,
                'type': managed_store.type,
                'area_name': managed_store.area.area_name if managed_store.area else None,
                'address': managed_store.address,
                'phone': managed_store.phone,
                'whatsapp_number': managed_store.whatsapp_number,
                'longitude': str(managed_store.longitude) if managed_store.longitude is not None else None,
                'latitude': str(managed_store.latitude) if managed_store.latitude is not None else None,
            }
        else:
            representation['managed_store'] = None

        # Count active tickets in 'In Progress' state for this worker
        in_progress = getattr(
            instance, 'prefetched_in_progress_allocations', None)
        if in_progress is not None:
            representation['in_progress_count'] = len(in_progress)
        else:
            from apps.maintenance.models import Allocation
            representation['in_progress_count'] = Allocation.objects.filter(
                worker=instance,
                ticket__status__status_name__iexact='in progress'
            ).count()

        return representation
