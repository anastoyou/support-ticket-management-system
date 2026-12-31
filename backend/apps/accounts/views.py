from django.db.models import Q
from django.contrib.auth import authenticate, get_user_model
from rest_framework import viewsets, exceptions
from rest_framework.decorators import action
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.authtoken.models import Token
import re
from .models import Role, CustomUser, PasswordResetOTP, WhatsAppLog
from .serializers import (
    RoleSerializer,
    CustomUserSerializer,
    prefetch_user_relations,
    save_user_signature,
    clear_user_signature,
    is_administrator_actor,
    _serialize_store_brief,
)


def _serialize_auth_user_payload(user, use_subdept_dicts=True):
    profile_image_url = None
    if user.profile_image:
        try:
            profile_image_url = user.profile_image.url
        except Exception:
            profile_image_url = None

    signature_url = None
    if getattr(user, 'signature', None):
        try:
            signature_url = user.signature.url
        except Exception:
            signature_url = None
    has_sig = bool(getattr(user, 'has_signature', False) and signature_url)
    sig_verified = bool(has_sig and getattr(user, 'signature_verified', False))
    verified_by = getattr(user, 'signature_verified_by', None) if sig_verified else None

    managed_store_data = None
    managed_store = getattr(user, 'managed_store', None)
    if managed_store:
        managed_store_data = {
            'store_id': managed_store.store_id,
            'store_name': managed_store.store_name,
            'type': managed_store.type,
            'area_name': managed_store.area.area_name if managed_store.area else None,
            'address': managed_store.address,
            'phone': managed_store.phone,
            'whatsapp_number': managed_store.whatsapp_number,
            'longitude': str(managed_store.longitude) if managed_store.longitude is not None else None,
            'latitude': str(managed_store.latitude) if managed_store.latitude is not None else None,
            'store_updated_at': managed_store.store_updated_at.isoformat() if managed_store.store_updated_at else None,
        }

    pref_store = getattr(user, 'preferred_collection_store', None)
    sec_store = getattr(user, 'secondary_collection_store', None)
    if pref_store is None:
        from apps.finance.models import PaymentSettings
        pref_store = PaymentSettings.get_settings().default_collection_store
    effective_store = sec_store or pref_store

    collectable = []
    seen_ids = set()
    for s in (pref_store, sec_store):
        if s and s.store_id not in seen_ids:
            seen_ids.add(s.store_id)
            collectable.append(_serialize_store_brief(s))

    if use_subdept_dicts:
        sub_depts_data = [
            {
                "sub_department_id": sd.sub_department_id,
                "sub_department_name": sd.sub_department_name,
                "department": {
                    "department_id": sd.department.department_id,
                    "department_name": sd.department.department_name,
                    "short_code": sd.department.short_code,
                }
            }
            for sd in user.sub_departments.select_related('department').all()
        ]
    else:
        sub_depts_data = [sd.sub_department_name for sd in user.sub_departments.all()]

    return {
        "user_id": user.user_id,
        "username": user.username,
        "email": user.email,
        "employee_no": user.employee_no,
        "full_name": user.full_name,
        "phone": user.phone,
        "whatsapp_number": user.whatsapp_number,
        "role": user.role.role_name if user.role else None,
        "active": user.active,
        "is_superuser": user.is_superuser,
        "profile_image": profile_image_url,
        "profile_updated_at": user.profile_updated_at.isoformat() if user.profile_updated_at else None,
        "signature": signature_url,
        "has_signature": has_sig,
        "signature_verified": sig_verified,
        "signature_verified_by": verified_by.pk if verified_by else None,
        "signature_verified_by_name": (verified_by.full_name or verified_by.username) if verified_by else None,
        "signature_verified_at": (
            user.signature_verified_at.isoformat()
            if (sig_verified and getattr(user, 'signature_verified_at', None))
            else None
        ),
        "signature_status": (
            "verified" if sig_verified else ("pending_verification" if has_sig else "missing")
        ),
        "preferred_collection_store": pref_store.store_id if pref_store else None,
        "preferred_collection_store_detail": _serialize_store_brief(pref_store),
        "secondary_collection_store": sec_store.store_id if sec_store else None,
        "secondary_collection_store_detail": _serialize_store_brief(sec_store),
        "effective_collection_store_detail": _serialize_store_brief(effective_store),
        "collectable_cash_offices": collectable,
        "last_login": user.last_login.isoformat() if user.last_login else None,
        "sub_departments": sub_depts_data,
        "natures": [sn.nature.nature_name for sn in user.skilled_natures.select_related('nature').all()],
        "tickets_created_count": user.created_tickets.count(),
        "tickets_assigned_count": user.allocations.count(),
        "managed_store": managed_store_data,
    }


class RoleViewSet(viewsets.ModelViewSet):
    queryset = Role.objects.exclude(pk=1)
    serializer_class = RoleSerializer


class CustomUserViewSet(viewsets.ModelViewSet):
    queryset = CustomUser.objects.all()
    serializer_class = CustomUserSerializer

    @staticmethod
    def _get_user_department_ids(user):
        return list(
            user.sub_departments.values_list('department_id', flat=True).distinct()
        )

    @staticmethod
    def _is_global_admin_actor(user):
        if not user or user.is_anonymous:
            return False
        if user.is_superuser:
            return True
        role_name = (
            user.role.role_name.strip().lower()
            if hasattr(user, 'role') and user.role and user.role.role_name
            else ''
        )
        user_groups_lower = {g.name.strip().lower() for g in user.groups.all()}
        return (
            role_name in ('administrator', 'admin', 'main administrator', 'main_admin', 'management', 'management team')
            or bool(user_groups_lower & {'administrator', 'admin', 'main administrator', 'main_admin', 'management'})
        )

    def get_queryset(self):
        user = self.request.user
        if not user or user.is_anonymous:
            return CustomUser.objects.none()

        if user.is_superuser:
            return CustomUser.objects.all()

        role_name = (user.role.role_name.lower() if hasattr(user, 'role') and user.role else '')
        user_groups_lower = set(g.name.lower() for g in user.groups.all())
        can_view_all = (
            user.has_perm('maintenance.view_all_department_tickets') or
            user.has_perm('maintenance.create_ticket_all_departments') or
            'administrator' in user_groups_lower or
            'main administrator' in user_groups_lower or
            'management' in user_groups_lower or
            role_name in ('management', 'management team')
        )
        user_dept_ids = self._get_user_department_ids(user)
        if can_view_all:
            qs = CustomUser.objects.all()
        elif user_dept_ids:
            qs = CustomUser.objects.filter(sub_departments__department_id__in=user_dept_ids)
        else:
            qs = CustomUser.objects.filter(pk=user.pk)

        ticket_from_date = self.request.query_params.get('ticket_from_date')
        if ticket_from_date:
            qs = qs.filter(allocations__ticket__created_date__gte=ticket_from_date)

        ticket_to_date = self.request.query_params.get('ticket_to_date')
        if ticket_to_date:
            if len(ticket_to_date) == 10:
                ticket_to_date = f"{ticket_to_date} 23:59:59"
            qs = qs.filter(allocations__ticket__created_date__lte=ticket_to_date)

        active_param = self.request.query_params.get('active')
        if active_param is not None:
            if active_param.lower() in ('true', '1'):
                qs = qs.filter(active=True)
            elif active_param.lower() in ('false', '0'):
                qs = qs.filter(active=False)

        search = self.request.query_params.get('search') or self.request.query_params.get('q')
        if search:
            search = search.strip()
            qs = qs.filter(
                Q(full_name__icontains=search) |
                Q(username__icontains=search) |
                Q(employee_no__icontains=search) |
                Q(phone__icontains=search)
            )

        return qs.distinct()

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action == 'list':
            queryset = prefetch_user_relations(queryset)
        return queryset

    @action(detail=False, methods=['get'], url_path='signature-verification')
    def signature_verification(self, request):
        """Return department-scoped technician signature list and counts (verified vs unverified)."""
        user = request.user
        if not user or user.is_anonymous:
            return Response({'detail': 'Unauthorized'}, status=status.HTTP_401_UNAUTHORIZED)

        role_name = (
            user.role.role_name.strip().lower()
            if hasattr(user, 'role') and user.role and user.role.role_name
            else ''
        )
        can_access = (
            user.is_superuser
            or is_administrator_actor(user)
            or self._is_global_admin_actor(user)
            or any(r in role_name for r in ('administrator', 'admin', 'office admin', 'office administrator', 'management'))
            or user.has_perm('accounts.verify_user_signature')
            or user.has_perm('accounts.view_customuser')
            or user.has_perm('accounts.change_customuser')
        )
        if not can_access:
            return Response(
                {'detail': 'Permission denied.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        user_dept_ids = self._get_user_department_ids(user)
        is_global_admin = self._is_global_admin_actor(user)

        base_qs = CustomUser.objects.filter(active=True).filter(
            Q(role__role_name__icontains='technician')
            | Q(role__role_name__icontains='worker')
            | Q(role__role_name__icontains='office admin')
        )

        effective_dept_ids = list(user_dept_ids)
        if user_dept_ids:
            # Scope strictly to the requesting user's assigned department(s)
            base_qs = base_qs.filter(sub_departments__department_id__in=user_dept_ids)
        elif is_global_admin:
            dept_param = (request.query_params.get('department') or '').strip()
            if dept_param.isdigit():
                dept_id = int(dept_param)
                base_qs = base_qs.filter(sub_departments__department_id=dept_id)
                effective_dept_ids = [dept_id]
        else:
            base_qs = CustomUser.objects.none()

        base_qs = base_qs.distinct()

        verified_q = (
            Q(has_signature=True, signature_verified=True)
            & ~Q(signature='')
            & Q(signature__isnull=False)
        )
        pending_q = (
            Q(has_signature=True, signature_verified=False)
            & ~Q(signature='')
            & Q(signature__isnull=False)
        )
        missing_q = Q(has_signature=False) | Q(signature='') | Q(signature__isnull=True)

        total_count = base_qs.count()
        verified_count = base_qs.filter(verified_q).count()
        pending_count = base_qs.filter(pending_q).count()
        missing_count = base_qs.filter(missing_q).count()
        unverified_count = pending_count + missing_count

        status_filter = (request.query_params.get('status') or 'unverified').strip().lower()
        if status_filter == 'verified':
            qs = base_qs.filter(verified_q).order_by('-signature_verified_at', 'full_name', 'username')
        elif status_filter in ('pending', 'pending_verification'):
            qs = base_qs.filter(pending_q).order_by('full_name', 'username')
        elif status_filter == 'missing':
            qs = base_qs.filter(missing_q).order_by('full_name', 'username')
        elif status_filter == 'all':
            qs = base_qs.order_by('signature_verified', '-has_signature', 'full_name', 'username')
        else:
            # Default: unverified workers (uploaded pending verification first, then missing)
            qs = base_qs.filter(~verified_q).order_by('-has_signature', 'full_name', 'username')

        search = (request.query_params.get('search') or request.query_params.get('q') or '').strip()
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(username__icontains=search)
                | Q(employee_no__icontains=search)
                | Q(phone__icontains=search)
                | Q(email__icontains=search)
            )

        qs = qs.select_related(
            'role',
            'signature_verified_by',
            'preferred_collection_store',
            'secondary_collection_store',
        ).prefetch_related(
            'sub_departments__department',
            'accessible_stores',
            'rates',
            'skilled_natures__nature',
        )

        departments_meta = []
        if effective_dept_ids:
            from apps.stores.models import Department
            departments_meta = list(
                Department.objects.filter(department_id__in=effective_dept_ids)
                .values('department_id', 'department_name')
                .order_by('department_name')
            )

        return Response({
            'results': CustomUserSerializer(prefetch_user_relations(qs), many=True, context={'request': request}).data,
            'counts': {
                'all': total_count,
                'unverified': unverified_count,
                'verified': verified_count,
                'pending_verification': pending_count,
                'missing': missing_count,
            },
            'department_ids': effective_dept_ids,
            'departments': departments_meta,
        }, status=status.HTTP_200_OK)

    def _check_signature_target_scope(self, actor, target_user):
        """Enforce department isolation when managing or verifying another user's signature."""
        if actor.pk == target_user.pk:
            return None
        actor_dept_ids = self._get_user_department_ids(actor)
        is_global_admin = self._is_global_admin_actor(actor)
        if actor_dept_ids:
            if not is_global_admin and not target_user.sub_departments.filter(
                department_id__in=actor_dept_ids
            ).exists():
                return Response(
                    {'detail': 'Permission denied. You can only manage signatures for your department.'},
                    status=status.HTTP_403_FORBIDDEN,
                )
        elif not is_global_admin:
            return Response(
                {'detail': 'Permission denied. No department assigned to your account.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    @action(detail=True, methods=['post', 'delete'], url_path='signature')
    def signature_action(self, request, pk=None):
        actor = request.user
        if not actor or actor.is_anonymous:
            return Response({'detail': 'Unauthorized'}, status=status.HTTP_401_UNAUTHORIZED)

        role_name = (actor.role.role_name.lower() if hasattr(actor, 'role') and actor.role else '')
        can_manage = (
            actor.is_superuser or
            any(r in role_name for r in ('administrator', 'admin', 'office admin', 'office administrator')) or
            actor.has_perm('accounts.change_customuser')
        )
        target_user = self.get_object()
        if not can_manage and actor.pk != target_user.pk:
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        scope_denied = self._check_signature_target_scope(actor, target_user)
        if scope_denied is not None:
            return scope_denied

        if request.method == 'DELETE':
            clear_user_signature(target_user)
            return Response({
                'has_signature': False,
                'signature': None,
                'signature_verified': False,
                'signature_verified_by': None,
                'signature_verified_by_name': None,
                'signature_verified_at': None,
                'signature_status': 'missing',
                'user_id': target_user.pk,
            }, status=status.HTTP_200_OK)

        sig_file = request.FILES.get('signature')
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            save_user_signature(
                target_user,
                signature_file=sig_file,
                actor=actor,
                auto_verify=is_administrator_actor(actor),
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

        vb = target_user.signature_verified_by if target_user.signature_verified else None
        return Response({
            'has_signature': bool(target_user.has_signature),
            'signature': target_user.signature.url if target_user.signature else None,
            'signature_verified': bool(target_user.signature_verified),
            'signature_verified_by': vb.pk if vb else None,
            'signature_verified_by_name': (vb.full_name or vb.username) if vb else None,
            'signature_verified_at': (
                target_user.signature_verified_at.isoformat()
                if (target_user.signature_verified and target_user.signature_verified_at)
                else None
            ),
            'signature_status': target_user.get_signature_status(),
            'user_id': target_user.pk,
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='verify-signature')
    def verify_signature_action(self, request, pk=None):
        actor = request.user
        if not actor or actor.is_anonymous:
            return Response({'detail': 'Unauthorized'}, status=status.HTTP_401_UNAUTHORIZED)

        if not is_administrator_actor(actor) and not actor.has_perm('accounts.verify_user_signature'):
            return Response(
                {'detail': 'Permission denied. Only Administrators can verify uploaded signatures.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        target_user = self.get_object()
        scope_denied = self._check_signature_target_scope(actor, target_user)
        if scope_denied is not None:
            return scope_denied
        raw_verified = request.data.get('verified', True)
        verified = raw_verified if isinstance(raw_verified, bool) else str(raw_verified).strip().lower() in ('1', 'true', 'yes', 'on')
        clear_sig = request.data.get('clear_signature', False)
        if not isinstance(clear_sig, bool):
            clear_sig = str(clear_sig).strip().lower() in ('1', 'true', 'yes', 'on')

        from django.utils import timezone
        if verified:
            if not target_user.has_signature or not target_user.signature:
                return Response(
                    {'detail': 'Cannot verify signature because no signature image has been uploaded yet.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            target_user.signature_verified = True
            target_user.signature_verified_by = actor
            target_user.signature_verified_at = timezone.now()
            target_user.save(update_fields=[
                'signature_verified',
                'signature_verified_by',
                'signature_verified_at',
            ])
        else:
            if clear_sig:
                clear_user_signature(target_user)
            else:
                target_user.signature_verified = False
                target_user.signature_verified_by = None
                target_user.signature_verified_at = None
                target_user.save(update_fields=[
                    'signature_verified',
                    'signature_verified_by',
                    'signature_verified_at',
                ])

        try:
            from apps.finance.serializers import clear_user_summary_cache
            clear_user_summary_cache(target_user.pk)
        except Exception:
            pass

        vb = target_user.signature_verified_by if target_user.signature_verified else None
        return Response({
            'user_id': target_user.pk,
            'has_signature': bool(target_user.has_signature and target_user.signature),
            'signature': target_user.signature.url if target_user.signature else None,
            'signature_verified': bool(target_user.signature_verified),
            'signature_verified_by': vb.pk if vb else None,
            'signature_verified_by_name': (vb.full_name or vb.username) if vb else None,
            'signature_verified_at': (
                target_user.signature_verified_at.isoformat()
                if (target_user.signature_verified and target_user.signature_verified_at)
                else None
            ),
            'signature_status': target_user.get_signature_status(),
        }, status=status.HTTP_200_OK)


class SignupView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        from apps.stores.models import Store, Department
        from apps.maintenance.models import WorkNature
        roles = Role.objects.exclude(pk=1).values('role_id', 'role_name')
        stores = Store.objects.all().values('store_id', 'store_name', 'manager')
        departments = Department.objects.all().values(
            'department_id', 'department_name')

        natures = []
        for n in WorkNature.objects.filter(active=True).select_related('sub_department'):
            natures.append({
                'nature_id': n.nature_id,
                'nature_name': n.nature_name,
                'department_id': n.sub_department.department_id,
                'sub_department_name': n.sub_department.sub_department_name
            })

        return Response({
            "roles": list(roles),
            "stores": list(stores),
            "departments": list(departments),
            "natures": natures
        })

    def post(self, request):
        from apps.stores.models import Store, SubDepartment
        employee_no = request.data.get('employee_no')
        full_name = request.data.get('full_name')
        email = request.data.get('email')
        phone = request.data.get('phone')
        whatsapp_number = request.data.get('whatsapp_number')
        password = request.data.get('password')
        profile_image = request.FILES.get('profile_image')
        role_id = request.data.get('role')
        store_id = request.data.get('store')
        department_id = request.data.get('department')
        nature_id = request.data.get('nature')

        # Validation checks
        if not all([employee_no, full_name, email, phone, whatsapp_number, password]) or not profile_image:
            return Response(
                {"error": "All fields including the profile image are required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate profile image contains a valid human portrait
        from apps.accounts.validators import validate_profile_image_is_human
        from django.core.exceptions import ValidationError
        try:
            validate_profile_image_is_human(profile_image)
        except ValidationError as e:
            return Response(
                {"error": e.messages[0]},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate phone (exactly 8 digits)
        if not re.match(r'^\d{8}$', phone):
            return Response(
                {"error": "Phone number must be exactly 8 digits."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate whatsapp_number (8 or 10 digits)
        if not re.match(r'^\d{8}$|^\d{10}$', whatsapp_number):
            return Response(
                {"error": "WhatsApp number must be either 8 or 10 digits."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if employee_no already exists
        if CustomUser.objects.filter(employee_no=employee_no).exists():
            return Response(
                {"error": "User with this Employee Number already exists."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if email already exists
        if CustomUser.objects.filter(email=email).exists():
            return Response(
                {"error": "User with this Email Address already exists."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create user
        try:
            from django.utils import timezone
            role = Role.objects.get(pk=role_id) if role_id else None

            user = CustomUser.objects.create(
                username=employee_no,
                employee_no=employee_no,
                full_name=full_name,
                email=email,
                phone=phone,
                whatsapp_number=whatsapp_number,
                role=role,
                active=False,  # Defaults to inactive / waiting approval
                profile_updated_at=timezone.now()
            )
            user.set_password(password)
            if profile_image:
                user.profile_image = profile_image
            user.save()

            # Assign role-based permission group
            from apps.accounts.serializers import assign_role_group
            assign_role_group(user)

            store_id = request.data.get('store') or request.data.get('store_id')
            if store_id:
                from apps.stores.models import Store
                try:
                    store_obj = Store.objects.get(pk=store_id)
                    store_obj.manager = user
                    store_obj.save()
                    user.accessible_stores.add(store_obj)
                except Store.DoesNotExist:
                    pass

            selected_sub_depts = set()
            if nature_id:
                from apps.maintenance.models import WorkNature, NatureWorker
                id_list = [nid.strip() for nid in str(
                    nature_id).split(',') if nid.strip().isdigit()]
                for nid in id_list:
                    try:
                        nature_obj = WorkNature.objects.get(pk=nid)
                        NatureWorker.objects.get_or_create(
                            nature=nature_obj, worker=user)
                        if nature_obj.sub_department:
                            selected_sub_depts.add(nature_obj.sub_department)
                    except WorkNature.DoesNotExist:
                        pass

            role_name = (role.role_name or '').lower() if role else ''
            is_tech = 'technician' in role_name or str(role_id) == '5'
            is_office_admin = 'office admin' in role_name or 'office administrator' in role_name

            # Disconnect the m2m_changed signal temporarily to prevent auto-activation of the user
            from django.db.models.signals import m2m_changed
            from apps.accounts.models import update_user_approval
            m2m_changed.disconnect(update_user_approval,
                                   sender=CustomUser.sub_departments.through)

            try:
                if is_tech and selected_sub_depts:
                    user.sub_departments.set(list(selected_sub_depts))
                elif not is_office_admin and department_id:
                    sub_depts = SubDepartment.objects.filter(
                        department_id=department_id)
                    user.sub_departments.set(sub_depts)
            finally:
                # Reconnect the signal
                m2m_changed.connect(update_user_approval,
                                    sender=CustomUser.sub_departments.through)

            from apps.accounts.serializers import ensure_office_admin_default_nature
            ensure_office_admin_default_nature(user, department_id=department_id)

            return Response(
                {"message": "Waiting for the approval.", "approved": False},
                status=status.HTTP_201_CREATED
            )
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


User = get_user_model()


class LoginView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        # accepts username or employee_no
        login_value = request.data.get('employee_no')
        password = request.data.get('password')

        if not login_value or not password:
            return Response(
                {"error": "Please provide username/employee number and password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Find user using username OR employee number
        try:
            user_obj = User.objects.get(
                Q(username=login_value) | Q(employee_no=login_value)
            )
        except User.DoesNotExist:
            return Response(
                {"error": "Invalid username/employee number or password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Authenticate using Django's username field
        user = authenticate(
            username=user_obj.username,
            password=password
        )

        if user is None:
            return Response(
                {"error": "Invalid username/employee number or password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check active status
        if not user.active:
            return Response(
                {
                    "error": "Waiting for the approval.",
                    "approved": False
                },
                status=status.HTTP_403_FORBIDDEN
            )

        from django.contrib.auth.models import update_last_login
        update_last_login(None, user)

        # Generate or get token
        token, created = Token.objects.get_or_create(user=user)

        return Response({
            "token": token.key,
            "permissions": list(user.get_all_permissions()),
            "accessible_stores": [{"store_id": s.store_id, "store_name": s.store_name} for s in user.accessible_stores.all()],
            "user": _serialize_auth_user_payload(user, use_subdept_dicts=True),
        }, status=status.HTTP_200_OK)


class ProfileView(APIView):
    def get(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response(
                {"error": "Unauthorized"},
                status=status.HTTP_401_UNAUTHORIZED
            )

        return Response({
            "permissions": list(user.get_all_permissions()),
            "accessible_stores": [{"store_id": s.store_id, "store_name": s.store_name} for s in user.accessible_stores.all()],
            "user": _serialize_auth_user_payload(user, use_subdept_dicts=True),
        }, status=status.HTTP_200_OK)

    def patch(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response(
                {"error": "Unauthorized"},
                status=status.HTTP_401_UNAUTHORIZED
            )

        employee_no = request.data.get('employee_no')
        full_name = request.data.get('full_name')
        phone = request.data.get('phone')
        whatsapp_number = request.data.get('whatsapp_number')
        password = request.data.get('password')
        profile_image = request.FILES.get('profile_image')

        # Validation
        if phone is not None:
            phone = str(phone).strip()
            if not re.match(r'^\d{8}$', phone):
                return Response({"error": "Phone number must be exactly 8 digits."}, status=status.HTTP_400_BAD_REQUEST)
        if whatsapp_number is not None:
            whatsapp_number = str(whatsapp_number).strip()
            if not re.match(r'^\d{8}$|^\d{10}$', whatsapp_number):
                return Response({"error": "WhatsApp number must be either 8 or 10 digits."}, status=status.HTTP_400_BAD_REQUEST)

        # Check unique constraint on employee_no if changing
        if employee_no is not None and employee_no != user.employee_no:
            if get_user_model().objects.filter(employee_no=employee_no).exclude(pk=user.pk).exists():
                return Response({"error": "Employee number is already in use by another user."}, status=status.HTTP_400_BAD_REQUEST)

        from django.utils import timezone
        if employee_no is not None:
            user.employee_no = employee_no
        if full_name is not None:
            user.full_name = full_name
        if phone is not None:
            user.phone = phone
        if whatsapp_number is not None:
            user.whatsapp_number = whatsapp_number
        if password and str(password).strip():
            user.set_password(str(password).strip())
        if profile_image is not None:
            from apps.accounts.validators import validate_profile_image_is_human
            from django.core.exceptions import ValidationError
            try:
                validate_profile_image_is_human(profile_image)
            except ValidationError as e:
                return Response(
                    {"error": e.messages[0]},
                    status=status.HTTP_400_BAD_REQUEST
                )
            user.profile_image = profile_image

        user.profile_updated_at = timezone.now()
        user.save()

        return Response({
            "permissions": list(user.get_all_permissions()),
            "accessible_stores": [{"store_id": s.store_id, "store_name": s.store_name} for s in user.accessible_stores.all()],
            "user": _serialize_auth_user_payload(user, use_subdept_dicts=False),
        }, status=status.HTTP_200_OK)


class ProfileSignatureView(APIView):
    def post(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({"detail": "Unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

        from apps.finance.models import PaymentSettings
        pay_settings = PaymentSettings.get_settings()
        role_name = (user.role.role_name.lower() if hasattr(user, 'role') and user.role else '')
        is_admin = user.is_superuser or any(
            r in role_name for r in ('administrator', 'admin', 'office admin', 'office administrator')
        )
        if not pay_settings.allow_self_signature_setup and not is_admin:
            return Response(
                {"detail": "Self-service signature update is disabled. Please ask an Administrator to save your signature in Workforce."},
                status=status.HTTP_403_FORBIDDEN,
            )

        sig_file = request.FILES.get('signature')
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            save_user_signature(
                user,
                signature_file=sig_file,
                actor=user,
                auto_verify=is_administrator_actor(user),
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            return Response({"detail": msg}, status=status.HTTP_400_BAD_REQUEST)

        vb = user.signature_verified_by if user.signature_verified else None
        return Response({
            "has_signature": bool(user.has_signature),
            "signature": user.signature.url if user.signature else None,
            "signature_verified": bool(user.signature_verified),
            "signature_verified_by": vb.pk if vb else None,
            "signature_verified_by_name": (vb.full_name or vb.username) if vb else None,
            "signature_verified_at": (
                user.signature_verified_at.isoformat()
                if (user.signature_verified and user.signature_verified_at)
                else None
            ),
            "signature_status": user.get_signature_status(),
            "user": _serialize_auth_user_payload(user, use_subdept_dicts=True),
        }, status=status.HTTP_200_OK)

    def delete(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({"detail": "Unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

        from apps.finance.models import PaymentSettings
        pay_settings = PaymentSettings.get_settings()
        role_name = (user.role.role_name.lower() if hasattr(user, 'role') and user.role else '')
        is_admin = user.is_superuser or any(
            r in role_name for r in ('administrator', 'admin', 'office admin', 'office administrator')
        )
        if not pay_settings.allow_self_signature_setup and not is_admin:
            return Response(
                {"detail": "Self-service signature removal is disabled."},
                status=status.HTTP_403_FORBIDDEN,
            )

        clear_user_signature(user)
        return Response({
            "has_signature": False,
            "signature": None,
            "signature_verified": False,
            "signature_verified_by": None,
            "signature_verified_by_name": None,
            "signature_verified_at": None,
            "signature_status": "missing",
            "user": _serialize_auth_user_payload(user, use_subdept_dicts=True),
        }, status=status.HTTP_200_OK)


def send_whatsapp_otp(whatsapp_number, otp, user=None):
    import urllib.request
    import urllib.error
    import json
    import ssl
    from django.conf import settings
    import os
    from django.utils import timezone

    # Format phone number for Kuwait (+965, 8 digits) and India (+91, 10 digits)
    raw_num = str(whatsapp_number).strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if raw_num.startswith('+'):
        to_number = raw_num
    elif raw_num.startswith('00'):
        to_number = f"+{raw_num[2:]}"
    elif len(raw_num) == 8:
        # 8 digits -> Kuwait (+965)
        to_number = f"+965{raw_num}"
    elif len(raw_num) == 10:
        # 10 digits -> India (+91)
        to_number = f"+91{raw_num}"
    elif len(raw_num) == 11 and raw_num.startswith('0'):
        # 11 digits starting with 0 (e.g. 07902932085) -> India (+91)
        to_number = f"+91{raw_num[1:]}"
    elif len(raw_num) == 11 and raw_num.startswith('965'):
        to_number = f"+{raw_num}"
    elif len(raw_num) == 12 and raw_num.startswith('91'):
        to_number = f"+{raw_num}"
    else:
        to_number = f"+965{raw_num}"

    url = "https://rcmapi.instaalerts.zone/services/rcm/sendMessage"
    token = os.getenv("WHATSAPP_API_TOKEN", "Bearer 4MQK252vVnF8HaO0tfqTXQ==")
    headers = {
        "Content-Type": "application/json",
        "Authentication": token
    }

    payload = {
        "message": {
            "channel": "WABA",
            "content": {
                "preview_url": True,
                "shorten_url": False,
                "type": "MEDIA_TEMPLATE",
                "mediaTemplate": {
                    "templateId": "grandhyperotp",
                    "bodyParameterValues": {
                        "0": f"SMS - {otp}"
                    },
                    "buttons": {
                        "actions": [
                            {
                                "type": "url",
                                "index": "0",
                                "payload": otp
                            }
                        ]
                    }
                }
            },
            "recipient": {
                "to": to_number,
                "recipient_type": "individual",
                "reference": {
                    "cust_ref": f"cust_{to_number.replace('+', '')}",
                    "messageTag1": "Message Tag 001",
                    "conversationId": f"Conv_{otp}"
                }
            },
            "sender": {
                "from": "96566302741"
            },
            "smsFallback": {
                "sender": "Grand Hyper",
                "destination": to_number,
                "message": f"Your GrandHyper OTP code is - {otp}"
            }
        },
        "metaData": {
            "version": "v1.0.9"
        }
    }

    # Prepare SSL context with fallback for production SSL certificate verification failures
    ssl_context = None
    try:
        ssl_context = ssl.create_default_context()
        try:
            import certifi
            ssl_context.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
    except Exception:
        ssl_context = ssl._create_unverified_context()

    try:
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(
            url, data=data, headers=headers, method='POST')
        
        try:
            resp_cm = urllib.request.urlopen(req, timeout=10, context=ssl_context)
        except urllib.error.URLError as url_err:
            err_str = str(url_err)
            if "CERTIFICATE_VERIFY_FAILED" in err_str or "certificate verify failed" in err_str:
                unverified_ctx = ssl._create_unverified_context()
                resp_cm = urllib.request.urlopen(req, timeout=10, context=unverified_ctx)
            else:
                raise

        with resp_cm as response:
            res_body = response.read().decode('utf-8')
            print(
                f"\n========================================\n[WHATSAPP SENT via InstaAlerts to {to_number}]\nResponse: {res_body}\n========================================\n")

            # Log locally for reference/fallback
            log_path = os.path.join(settings.BASE_DIR, 'whatsapp_messages.log')
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(
                    f"{timezone.now()} - To: {to_number} - OTP: {otp} - Response: {res_body}\n")

            # Save log in the database
            WhatsAppLog.objects.create(
                user=user,
                whatsapp_number=to_number,
                otp=otp,
                payload=json.dumps(payload),
                response=res_body,
                status='success'
            )

            return True, res_body
    except Exception as e:
        error_msg = str(e)
        if hasattr(e, 'read'):
            try:
                error_body = e.read().decode('utf-8')
                error_msg += f" - Body: {error_body}"
            except Exception:
                pass
        print(f"\nError sending WhatsApp OTP to {to_number}: {error_msg}\n")

        # Log error locally
        try:
            log_path = os.path.join(settings.BASE_DIR, 'whatsapp_messages.log')
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(
                    f"{timezone.now()} - To: {to_number} - OTP: {otp} - Error: {error_msg}\n")
        except Exception:
            pass

        # Save failed log in the database
        try:
            WhatsAppLog.objects.create(
                user=user,
                whatsapp_number=to_number,
                otp=otp,
                payload=json.dumps(payload),
                response=error_msg,
                status='failed'
            )
        except Exception as db_err:
            print(f"Failed to save WhatsAppLog to DB: {db_err}")

        return False, error_msg


class ForgotPasswordView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        employee_no = request.data.get('employee_no')
        if not employee_no:
            return Response(
                {"error": "Please provide employee number."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            user = CustomUser.objects.get(employee_no=employee_no)
        except CustomUser.DoesNotExist:
            return Response(
                {"error": "User with this Employee Number does not exist."},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not user.whatsapp_number:
            return Response(
                {"error": "No WhatsApp number configured for this account. Please contact an admin."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Deactivate previous OTPs
        PasswordResetOTP.objects.filter(
            user=user, is_used=False).update(is_used=True)

        # Generate new OTP
        import random
        otp = str(random.randint(100000, 999999))
        PasswordResetOTP.objects.create(user=user, otp=otp)

        # Send WhatsApp message
        send_whatsapp_otp(user.whatsapp_number, otp, user=user)

        # Mask WhatsApp number for privacy, e.g. 98765432 -> ******32
        num_str = str(user.whatsapp_number)
        masked_number = "*" * (len(num_str) - 2) + \
            num_str[-2:] if len(num_str) > 2 else num_str

        return Response({
            "message": "Verification code sent to your registered WhatsApp number.",
            "whatsapp_number_masked": masked_number
        }, status=status.HTTP_200_OK)


class ResetPasswordView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        employee_no = request.data.get('employee_no')
        otp = request.data.get('otp')
        new_password = request.data.get('new_password')

        if not all([employee_no, otp, new_password]):
            return Response(
                {"error": "Please provide employee number, verification code, and new password."},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            user = CustomUser.objects.get(employee_no=employee_no)
        except CustomUser.DoesNotExist:
            return Response(
                {"error": "User with this Employee Number does not exist."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Find the latest unused OTP
        otp_record = PasswordResetOTP.objects.filter(
            user=user, otp=otp, is_used=False).first()

        if not otp_record or not otp_record.is_valid():
            return Response(
                {"error": "Invalid or expired verification code."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update password
        user.set_password(new_password)
        user.save()

        # Mark OTP as used
        otp_record.is_used = True
        otp_record.save()

        return Response({
            "message": "Password reset successful. You can now login with your new password."
        }, status=status.HTTP_200_OK)
