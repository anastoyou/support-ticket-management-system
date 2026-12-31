from rest_framework import viewsets, exceptions
from .models import Store, Department, SubDepartment, Area, StoreDepartmentThrottle
from .serializers import (
    StoreSerializer, DepartmentSerializer, SubDepartmentSerializer, AreaSerializer,
    SubDepartmentWriteSerializer, StoreDepartmentThrottleSerializer
)

from django.db.models import Count


class AreaViewSet(viewsets.ModelViewSet):
    queryset = Area.objects.annotate(
        store_count=Count('stores')
    )
    serializer_class = AreaSerializer


class StoreViewSet(viewsets.ModelViewSet):
    serializer_class = StoreSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or user.is_anonymous:
            return Store.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list('name', flat=True)]

        query_params = getattr(self.request, 'query_params', getattr(self.request, 'GET', {}))
        all_param = str(query_params.get('all', '')).lower() in ('true', '1')

        is_admin_or_office = (
            user.is_superuser or
            any(r in role_name for r in ['office', 'admin', 'management']) or
            any('office' in g or 'admin' in g or 'management' in g for g in user_groups_lower) or
            user.has_perm('accounts.change_customuser') or
            user.has_perm('accounts.add_customuser') or
            user.has_perm('stores.add_store') or
            all_param
        )

        if is_admin_or_office:
            return Store.objects.all().select_related('area', 'manager').order_by('store_name')

        accessible_store_ids = list(
            user.accessible_stores.values_list('store_id', flat=True)
        )
        # Always include the store the user manages, even if it was never added
        # to their accessible_stores (otherwise the store-completion PATCH 404s).
        from django.db.models import Q
        return Store.objects.filter(
            Q(store_id__in=accessible_store_ids) | Q(manager=user)
        ).select_related('area', 'manager').distinct().order_by('store_name')


class DepartmentViewSet(viewsets.ModelViewSet):
    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer


class SubDepartmentViewSet(viewsets.ModelViewSet):
    queryset = SubDepartment.objects.all().select_related('department')
    serializer_class = SubDepartmentSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return SubDepartmentWriteSerializer
        return SubDepartmentSerializer

    def get_queryset(self):
        return super().get_queryset()

    def perform_update(self, serializer):
        if serializer.instance.sub_department_name.lower().strip() == 'office':
            raise exceptions.ValidationError(
                {'detail': 'System sub-department "Office" cannot be modified or updated.'})
        serializer.save()

    def perform_destroy(self, instance):
        if instance.sub_department_name.lower().strip() == 'office':
            raise exceptions.ValidationError(
                {'detail': 'System sub-department "Office" cannot be deleted.'})
        instance.delete()


class ManagerViewSet(viewsets.ModelViewSet):
    from .serializers import ManagerSerializer
    serializer_class = ManagerSerializer

    def get_queryset(self):
        from apps.accounts.models import CustomUser
        from django.db.models import Q
        qs = CustomUser.objects.filter(
            role__role_name__icontains='Store Manager'
        ).select_related('role', 'managed_store').prefetch_related(
            'accessible_stores__area', 'accessible_stores__manager'
        ).order_by('full_name')

        store = self.request.query_params.get('store')
        if store:
            qs = qs.filter(Q(managed_store__store_id=store) | Q(accessible_stores__store_id=store)).distinct()
        return qs


class StoreDepartmentThrottleViewSet(viewsets.ModelViewSet):
    from .models import StoreDepartmentThrottle
    from .serializers import StoreDepartmentThrottleSerializer
    queryset = StoreDepartmentThrottle.objects.all().select_related('store', 'department')
    serializer_class = StoreDepartmentThrottleSerializer


from rest_framework.decorators import api_view, permission_classes, action
from rest_framework import permissions, mixins, status as http_status
from rest_framework.response import Response
from django.db import transaction
from django.utils import timezone


def _is_system_admin(user):
    role_name = (user.role.role_name.lower().strip() if getattr(user, 'role', None) else '')
    return user.is_superuser or role_name == 'administrator'


def can_approve_store_transfer(user):
    return _is_system_admin(user) or user.has_perm('stores.can_approve_store_transfer')


def can_request_store_transfer(user):
    """Self transfer is for the Store Manager role only (not admins/superusers)."""
    role_name = (user.role.role_name.lower() if getattr(user, 'role', None) else '')
    return 'store manager' in role_name


def _notify(users, title, message, notification_type='store_transfer_request'):
    from apps.common.models import Notification
    for u in users:
        try:
            Notification.objects.create(
                user=u, notification_type=notification_type, title=title, message=message)
        except Exception as err:  # notifications must never block the workflow
            print("Failed to create store transfer notification:", err)


def _transfer_approvers():
    from apps.accounts.models import CustomUser
    from django.contrib.auth.models import Permission
    from django.db.models import Q
    cond = Q(is_superuser=True) | Q(role__role_name__iexact='Administrator')
    perm = Permission.objects.filter(
        codename='can_approve_store_transfer', content_type__app_label='stores').first()
    if perm:
        cond |= Q(groups__permissions=perm) | Q(user_permissions=perm)
    return CustomUser.objects.filter(cond, is_active=True).distinct()


def _broadcast_pending_count():
    """Push the pending transfer count to approvers over their open WebSocket."""
    from .models import StoreTransferRequest
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        channel_layer = get_channel_layer()
        if not channel_layer:
            return
        pending = StoreTransferRequest.objects.filter(
            status=StoreTransferRequest.Status.PENDING).count()
        for user_id in _transfer_approvers().values_list('user_id', flat=True):
            async_to_sync(channel_layer.group_send)(
                f'user_{user_id}', {'type': 'transfer_request_count', 'pending': pending})
    except Exception as err:  # live updates must never block the workflow
        print("Failed to broadcast pending transfer count:", err)


class StoreTransferRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                                  mixins.CreateModelMixin, viewsets.GenericViewSet):
    """
    Store managers raise self-transfer requests; administrators review them.
    Approvers see every request, everyone else sees only their own.
    """
    from .serializers import StoreTransferRequestSerializer
    serializer_class = StoreTransferRequestSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        from .models import StoreTransferRequest
        user = self.request.user
        qs = StoreTransferRequest.objects.select_related(
            'requester', 'requester__managed_store', 'reviewed_by',
            'previous_store__area', 'requested_store__area', 'requested_store__manager',
        ).prefetch_related(
            'previous_accessible_stores__area', 'requested_accessible_stores__area',
            'requester__accessible_stores__area',
        )
        mine = str(self.request.query_params.get('mine', '')).lower() in ('true', '1')
        if mine or not can_approve_store_transfer(user):
            qs = qs.filter(requester=user)
        status_param = self.request.query_params.get('status')
        if status_param:
            qs = qs.filter(status=status_param.upper())
        return qs

    def create(self, request, *args, **kwargs):
        from .models import StoreTransferRequest
        user = request.user
        if not can_request_store_transfer(user):
            return Response({'detail': 'Only store managers can request a store transfer.'},
                            status=http_status.HTTP_403_FORBIDDEN)
        if StoreTransferRequest.objects.filter(
                requester=user, status=StoreTransferRequest.Status.PENDING).exists():
            return Response({'detail': 'You already have a pending transfer request. '
                                       'Cancel it before raising a new one.'},
                            status=http_status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            obj = serializer.save(
                requester=user, previous_store=getattr(user, 'managed_store', None))
            obj.previous_accessible_stores.set(user.accessible_stores.all())

        target = obj.requested_store
        _notify(
            _transfer_approvers(),
            'New store transfer request',
            f"{user.full_name} requested a transfer"
            + (f" to {target}" if target else " of store access") + '.',
        )
        _broadcast_pending_count()
        return Response(self.get_serializer(obj).data, status=http_status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='pending-count')
    def pending_count(self, request):
        from .models import StoreTransferRequest
        if not can_approve_store_transfer(request.user):
            return Response({'pending': 0})
        count = StoreTransferRequest.objects.filter(
            status=StoreTransferRequest.Status.PENDING).count()
        return Response({'pending': count})

    def _get_pending_for_review(self, pk):
        from .models import StoreTransferRequest
        obj = StoreTransferRequest.objects.select_for_update().filter(pk=pk).first()
        if not obj:
            return None, Response({'detail': 'Transfer request not found.'}, status=404)
        if obj.status != StoreTransferRequest.Status.PENDING:
            return None, Response(
                {'detail': f'This request is already {obj.get_status_display().lower()}.'},
                status=400)
        return obj, None

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """
        Approve a request, optionally overriding the selections first:
        { requested_store, requested_accessible_stores: [...], admin_remarks }.
        requested_accessible_stores is the full list of stores the manager will access;
        the managed store is always included.
        """
        from .models import StoreTransferRequest
        if not can_approve_store_transfer(request.user):
            return Response({'detail': 'You do not have permission to approve transfer requests.'},
                            status=403)

        with transaction.atomic():
            obj, error = self._get_pending_for_review(pk)
            if error:
                return error

            before_store = obj.requested_store_id
            before_access = set(obj.requested_accessible_stores.values_list('store_id', flat=True))

            override = {k: request.data[k] for k in ('requested_store', 'requested_accessible_stores')
                        if k in request.data}
            if override:
                serializer = self.get_serializer(obj, data=override, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()
                obj.refresh_from_db()

            after_access = set(obj.requested_accessible_stores.values_list('store_id', flat=True))
            if not obj.requested_store_id and not after_access:
                return Response({'detail': 'Select a store or at least one accessible store.'},
                                status=400)
            modified = (obj.requested_store_id != before_store) or (after_access != before_access)

            manager = obj.requester
            target = obj.requested_store
            displaced = None
            if target:
                target = Store.objects.select_for_update().get(pk=target.pk)
                if target.manager_id and target.manager_id != manager.pk:
                    displaced = target.manager
                if target.manager_id != manager.pk:
                    # Store signals unassign the manager's previous store and the
                    # displaced manager, keeping one manager per store.
                    target.manager = manager
                    target.save()

            managed = Store.objects.filter(manager=manager).first()
            final_access = set(after_access)
            if managed:
                final_access.add(managed.pk)
            manager.accessible_stores.set(Store.objects.filter(pk__in=final_access))

            obj.status = StoreTransferRequest.Status.APPROVED
            obj.modified_by_admin = obj.modified_by_admin or modified
            obj.admin_remarks = request.data.get('admin_remarks') or obj.admin_remarks
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
            obj.save()

        _notify([manager], 'Store transfer approved',
                'Your store transfer request was approved'
                + (' with changes by the administrator' if obj.modified_by_admin else '')
                + (f'. You now manage {managed}.' if managed else '.'),
                notification_type='store_transfer_decision')
        if displaced:
            _notify([displaced], 'Store assignment changed',
                    f'You are no longer the manager of {target}. '
                    'Contact your administrator for your new assignment.',
                    notification_type='store_transfer_decision')
        _broadcast_pending_count()

        return Response(self.get_serializer(obj).data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        from .models import StoreTransferRequest
        if not can_approve_store_transfer(request.user):
            return Response({'detail': 'You do not have permission to reject transfer requests.'},
                            status=403)
        with transaction.atomic():
            obj, error = self._get_pending_for_review(pk)
            if error:
                return error
            obj.status = StoreTransferRequest.Status.REJECTED
            obj.admin_remarks = request.data.get('admin_remarks') or None
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
            obj.save()

        _notify([obj.requester], 'Store transfer rejected',
                'Your store transfer request was rejected'
                + (f': {obj.admin_remarks}' if obj.admin_remarks else '.'),
                notification_type='store_transfer_decision')
        _broadcast_pending_count()
        return Response(self.get_serializer(obj).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        from .models import StoreTransferRequest
        with transaction.atomic():
            obj, error = self._get_pending_for_review(pk)
            if error:
                return error
            if obj.requester_id != request.user.pk:
                return Response({'detail': 'You can only cancel your own requests.'}, status=403)
            obj.status = StoreTransferRequest.Status.CANCELLED
            obj.save(update_fields=['status', 'updated_at'])
        _broadcast_pending_count()
        return Response(self.get_serializer(obj).data)


@api_view(['GET', 'POST', 'DELETE'])
@permission_classes([permissions.IsAuthenticated])
def throttle_settings(request):
    """
    Get or update Location Approval Throttle settings across departments,
    stores, and custom store-department overrides.
    - System Administrators can configure all departments, stores, and custom overrides.
    - Office Administrators can only configure throttle limits for their assigned department(s).
    """
    user = request.user
    role_name = (user.role.role_name.lower() if hasattr(user, 'role') and user.role else '')
    user_groups_lower = [g.lower().strip() for g in user.groups.values_list('name', flat=True)]
    
    is_full_admin = (
        user.is_superuser or
        ('admin' in role_name and 'office' not in role_name) or
        any(g == 'administrator' or g == 'admin' for g in user_groups_lower)
    )
    is_office_admin = ('office' in role_name) or any('office' in g for g in user_groups_lower)

    is_admin_or_office = is_full_admin or is_office_admin or (
        user.has_perm('stores.change_department') or
        user.has_perm('stores.change_store')
    )

    if not is_admin_or_office:
        return Response({'detail': 'Only Office Administrators and System Administrators can configure throttle limits.'}, status=403)

    user_dept_ids = list(user.sub_departments.values_list('department_id', flat=True).distinct())

    if request.method == 'GET':
        departments = Department.objects.all().order_by('department_name')
        stores = Store.objects.filter(active=True).order_by('store_name')
        custom_throttles = StoreDepartmentThrottle.objects.all().select_related('store', 'department')

        dept_data = [
            {
                'department_id': d.department_id,
                'department_name': d.department_name,
                'location_approval_throttle': d.location_approval_throttle if d.location_approval_throttle is not None else 5,
                'can_edit': is_full_admin or (d.department_id in user_dept_ids)
            }
            for d in departments
        ]

        store_data = [
            {
                'store_id': s.store_id,
                'store_name': s.store_name,
                'location_approval_throttle': s.location_approval_throttle
            }
            for s in stores
        ]

        custom_data = StoreDepartmentThrottleSerializer(custom_throttles, many=True).data
        for cd in custom_data:
            cd['can_edit'] = is_full_admin or (cd.get('department') in user_dept_ids)

        return Response({
            'departments': dept_data,
            'stores': store_data,
            'custom_throttles': custom_data,
            'is_full_admin': is_full_admin,
            'allowed_department_ids': None if is_full_admin else user_dept_ids
        })

    if request.method == 'POST':
        data = request.data
        target_type = data.get('type')  # 'department' | 'store' | 'store_department'

        if target_type == 'department':
            dept_id = data.get('department_id')
            limit = data.get('throttle_limit')
            if dept_id is None:
                return Response({'error': 'department_id is required.'}, status=400)
            
            # Restrict Office Admin to their department only
            if not is_full_admin and int(dept_id) not in user_dept_ids:
                return Response({'error': 'Office Administrators can only configure throttle limits for their own assigned department.'}, status=403)

            try:
                dept = Department.objects.get(pk=dept_id)
                dept.location_approval_throttle = int(limit) if limit is not None and str(limit).strip() != '' else None
                dept.save(update_fields=['location_approval_throttle'])
                return Response({'success': True, 'department_id': dept.department_id, 'location_approval_throttle': dept.location_approval_throttle})
            except Department.DoesNotExist:
                return Response({'error': 'Department not found.'}, status=404)

        elif target_type == 'store':
            # Global store overrides can only be set by full administrators
            if not is_full_admin:
                return Response({'error': 'Global store overrides can only be set by System Administrators. As an Office Administrator, please select your department to set a store override.'}, status=403)

            store_id = data.get('store_id')
            limit = data.get('throttle_limit')
            if not store_id:
                return Response({'error': 'store_id is required.'}, status=400)
            try:
                store = Store.objects.get(pk=store_id)
                store.location_approval_throttle = int(limit) if limit is not None and str(limit).strip() != '' else None
                store.save(update_fields=['location_approval_throttle'])
                return Response({'success': True, 'store_id': store.store_id, 'location_approval_throttle': store.location_approval_throttle})
            except Store.DoesNotExist:
                return Response({'error': 'Store not found.'}, status=404)

        elif target_type == 'store_department':
            store_id = data.get('store_id')
            dept_id = data.get('department_id')
            limit = data.get('throttle_limit')
            if not store_id or not dept_id or limit is None:
                return Response({'error': 'store_id, department_id, and throttle_limit are required.'}, status=400)

            # Restrict Office Admin to their department only
            if not is_full_admin and int(dept_id) not in user_dept_ids:
                return Response({'error': 'Office Administrators can only configure throttle overrides for their own assigned department.'}, status=403)

            try:
                store = Store.objects.get(pk=store_id)
                dept = Department.objects.get(pk=dept_id)
                obj, _ = StoreDepartmentThrottle.objects.update_or_create(
                    store=store,
                    department=dept,
                    defaults={'throttle_limit': int(limit)}
                )
                res_data = StoreDepartmentThrottleSerializer(obj).data
                res_data['can_edit'] = True
                return Response(res_data)
            except (Store.DoesNotExist, Department.DoesNotExist):
                return Response({'error': 'Invalid store or department ID.'}, status=404)

        return Response({'error': 'Invalid throttle target type. Use "department", "store", or "store_department".'}, status=400)

    if request.method == 'DELETE':
        data = request.data if request.data else request.query_params
        target_type = data.get('type')

        if target_type == 'store':
            if not is_full_admin:
                return Response({'error': 'Global store throttle overrides can only be removed by System Administrators.'}, status=403)
            store_id = data.get('store_id')
            if not store_id:
                return Response({'error': 'store_id is required.'}, status=400)
            Store.objects.filter(pk=store_id).update(location_approval_throttle=None)
            return Response({'success': True, 'message': 'Custom store throttle removed.'})

        elif target_type == 'store_department':
            throttle_id = data.get('id')
            store_id = data.get('store_id')
            dept_id = data.get('department_id')

            qs = StoreDepartmentThrottle.objects.all()
            if throttle_id:
                qs = qs.filter(pk=throttle_id)
            elif store_id and dept_id:
                qs = qs.filter(store_id=store_id, department_id=dept_id)
            else:
                return Response({'error': 'id or (store_id and department_id) is required.'}, status=400)

            instance = qs.first()
            if not instance:
                return Response({'error': 'Throttle override not found.'}, status=404)

            # Restrict Office Admin to their department only
            if not is_full_admin and instance.department_id not in user_dept_ids:
                return Response({'error': 'Office Administrators can only remove throttle overrides for their own assigned department.'}, status=403)

            instance.delete()
            return Response({'success': True, 'message': 'Custom store-department throttle removed.'})

        return Response({'error': 'Invalid delete target type.'}, status=400)



