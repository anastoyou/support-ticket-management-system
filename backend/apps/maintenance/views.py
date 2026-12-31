from django.db.models import Q, Prefetch, F
from rest_framework import viewsets, exceptions
from rest_framework.decorators import action
from rest_framework.response import Response
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from .models import (
    Priority, Status, WorkNature, NatureWorker, Ticket, Allocation,
    WorkLog, TicketHistory, TicketChatMessage, ComplaintIssueType, Complaint,
    WorkerLeave
)
from .serializers import (
    PrioritySerializer, StatusSerializer, WorkNatureSerializer,
    NatureWorkerSerializer, TicketSerializer, AllocationSerializer,
    WorkLogSerializer, TicketHistorySerializer, TicketChatMessageSerializer,
    AllocationWriteSerializer, WorkLogWriteSerializer, TicketWriteSerializer,
    WorkNatureWriteSerializer, NatureWorkerWriteSerializer,
    ComplaintIssueTypeSerializer, ComplaintSerializer, WorkerLeaveSerializer,
    user_lookups
)
from .drafts import draft_ticket_q, ensure_creator_allocated, is_record_draft
from apps.common.pagination import UnfilteredListPagination


class ReadPrefetchMixin:
    """
    Loads the relations a read serializer needs in bulk. Without this a list runs several
    queries per row. Applied to reads only, so writes keep working on plain instances.
    """
    read_prefetch = ()

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action in ('list', 'retrieve'):
            queryset = queryset.prefetch_related(*self.read_prefetch)
        return queryset


class TicketPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 10000

    def paginate_queryset(self, queryset, request, view=None):
        if (request.query_params.get('all') == 'true' or
                request.query_params.get('no_page') == 'true' or
                request.query_params.get('page_size') == 'all'):
            return None
        return super().paginate_queryset(queryset, request, view)


class PriorityViewSet(viewsets.ModelViewSet):
    queryset = Priority.objects.all().select_related('department')
    serializer_class = PrioritySerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        department = self.request.query_params.get('department')
        if department:
            queryset = queryset.filter(department_id=department)
        return queryset


class StatusViewSet(viewsets.ModelViewSet):
    queryset = Status.objects.all()
    serializer_class = StatusSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        department = self.request.query_params.get('department')
        if department:
            queryset = queryset.filter(department_id=department)
        return queryset


class WorkNatureViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    read_prefetch = (
        'default_priority__department',
    )
    queryset = WorkNature.objects.all().select_related(
        'sub_department', 'sub_department__department')
    serializer_class = WorkNatureSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return WorkNatureWriteSerializer
        return WorkNatureSerializer

    def perform_update(self, serializer):
        instance = serializer.instance
        is_office_nature = instance.nature_name.lower().strip() == 'office related' or (
            instance.sub_department and instance.sub_department.sub_department_name.lower(
            ).strip() == 'office'
        )
        if is_office_nature:
            raise exceptions.ValidationError(
                {'detail': 'System work nature "Office Related" cannot be modified or updated.'})
        serializer.save()

    def perform_destroy(self, instance):
        is_office_nature = instance.nature_name.lower().strip() == 'office related' or (
            instance.sub_department and instance.sub_department.sub_department_name.lower(
            ).strip() == 'office'
        )
        if is_office_nature:
            raise exceptions.ValidationError(
                {'detail': 'System work nature "Office Related" cannot be deleted.'})
        instance.delete()

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return WorkNature.objects.none()

        department = self.request.query_params.get('department')
        if department:
            queryset = queryset.filter(
                sub_department__department_id=department)

        exclude_office = self.request.query_params.get('exclude_office')
        if exclude_office == 'true' or (department and self.request.query_params.get('include_office') != 'true'):
            queryset = queryset.exclude(
                sub_department__sub_department_name__iexact='office')

        if not user.is_superuser:
            user_groups_lower = [g.lower().strip()
                                 for g in user.groups.values_list('name', flat=True)]
            can_view_all_depts = (
                user.has_perm('maintenance.view_all_department_tickets') or
                user.has_perm('maintenance.create_ticket_all_departments') or
                'main_admin' in user_groups_lower or
                'main administrator' in user_groups_lower or
                'administrator' in user_groups_lower
            )
            if not can_view_all_depts:
                user_dept_ids = list(user.sub_departments.values_list(
                    'department_id', flat=True))
                if user_dept_ids:
                    queryset = queryset.filter(
                        sub_department__department_id__in=user_dept_ids)
                else:
                    return WorkNature.objects.none()

        return queryset


class NatureWorkerViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    read_prefetch = (
        *user_lookups('worker'),
        'nature__sub_department__department',
        'nature__default_priority__department',
    )
    queryset = NatureWorker.objects.all().select_related(
        'nature',
        'nature__sub_department',
        'worker',
        'worker__role'
    )
    serializer_class = NatureWorkerSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return NatureWorkerWriteSerializer
        return NatureWorkerSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        nature = self.request.query_params.get('nature')
        if nature:
            queryset = queryset.filter(nature_id=nature)
        return queryset.filter(worker__active=True)


class TicketViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    # Loaded separately, not joined: Postgres plans a query again on every request, and with
    # many joins planning takes far longer than running it.
    read_prefetch = (
        'complaints',
        'store__area',
        'store__manager',
        'department',
        'nature__sub_department__department',
        'nature__default_priority__department',
        'priority__department',
        *user_lookups('allocations__worker'),
        *user_lookups('created_by'),
        *user_lookups('approved_by'),
        *user_lookups('rejected_by'),
        *user_lookups('closed_by'),
        *user_lookups('location_approved_by'),
    )
    queryset = Ticket.objects.all().order_by('-created_date').select_related(
        'status'
    ).prefetch_related(
        'allocations',
        'allocations__worker',
        # Only the date of the latest change is read, for age_days.
        Prefetch('history', queryset=TicketHistory.objects.only(
            'ticket_id', 'changed_date').order_by('-changed_date'), to_attr='cached_history')
    )
    serializer_class = TicketSerializer
    pagination_class = TicketPagination

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return TicketWriteSerializer
        return TicketSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return Ticket.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower

        if user.is_superuser or is_management:
            pass
        else:
            # Filter by ticket status permissions.
            user_perms = user.get_all_permissions()
            disallowed_status_ids = []
            for s in Status.objects.all():
                codename = 'can_view_{}_ticket'.format(
                    s.status_name.lower().replace(' ', '_')
                )
                perm = 'maintenance.{}'.format(codename)
                if perm not in user_perms:
                    disallowed_status_ids.append(s.status_id)

            if disallowed_status_ids:
                hidden = Q(status_id__in=disallowed_status_ids)
                if role_name == 'technician':
                    # A worker always sees the emergency (draft) tickets they raised.
                    hidden &= ~(Q(created_by=user) & draft_ticket_q())
                queryset = queryset.exclude(hidden)

            # Technicians only see tickets allocated to them
            if role_name == 'technician':
                queryset = queryset.filter(allocations__worker=user).distinct()
            else:
                # Filter non-superusers by accessible stores
                accessible_store_ids = list(
                    user.accessible_stores.values_list('store_id', flat=True))
                if accessible_store_ids:
                    queryset = queryset.filter(
                        store_id__in=accessible_store_ids).distinct()
                else:
                    return Ticket.objects.none()

                # Check department level restriction
                can_view_all_depts = (
                    user.has_perm('maintenance.view_all_department_tickets') or
                    user.has_perm('maintenance.create_ticket_all_departments') or
                    'main_admin' in user_groups_lower or
                    'main administrator' in user_groups_lower or
                    'administrator' in user_groups_lower
                )

                if not can_view_all_depts:
                    user_dept_ids = list(user.sub_departments.values_list(
                        'department_id', flat=True))
                    if user_dept_ids:
                        queryset = queryset.filter(
                            department_id__in=user_dept_ids)
                    else:
                        return Ticket.objects.none()

        # Query parameter filters
        params = self.request.query_params
        search = (params.get('search') or '').strip()
        if search:
            clean_search = search.lstrip('#')
            search_q = (
                Q(title__icontains=search) |
                Q(work_order_no__icontains=search) |
                Q(description__icontains=search) |
                Q(store__store_name__icontains=search) |
                Q(department__department_name__icontains=search) |
                Q(nature__nature_name__icontains=search) |
                Q(nature__sub_department__sub_department_name__icontains=search) |
                Q(created_by__full_name__icontains=search) |
                Q(created_by__employee_no__icontains=search) |
                Q(created_by__username__icontains=search) |
                Q(allocations__worker__full_name__icontains=search) |
                Q(allocations__worker__username__icontains=search)
            )
            if clean_search.isdigit():
                search_q |= Q(ticket_id=int(clean_search)) | Q(
                    store_id=int(clean_search))
            queryset = queryset.filter(search_q).distinct()

        store = params.get('store')
        if store:
            store_str = store.strip()
            queryset = queryset.filter(
                Q(store__store_id__iexact=store_str) |
                Q(store__store_name__iexact=store_str) |
                Q(store__short_code__iexact=store_str)
            )

        # Non-numeric ids (e.g. a hand-edited URL) must not crash the query: they match nothing.
        department = (params.get('department') or '').strip()
        if department:
            if department.isdigit():
                queryset = queryset.filter(department_id=department)
            else:
                queryset = queryset.none()

        sub_department = (params.get('sub_department') or '').strip()
        if sub_department:
            if sub_department.isdigit():
                queryset = queryset.filter(
                    nature__sub_department_id=sub_department)
            else:
                queryset = queryset.none()

        status = params.get('status')
        if status:
            clean_status = status.strip()
            if clean_status.isdigit():
                queryset = queryset.filter(status_id=clean_status)
            else:
                clean_status_normalized = clean_status.replace('_', ' ')
                queryset = queryset.filter(
                    Q(status__status_name__iexact=clean_status) |
                    Q(status__status_name__iexact=clean_status_normalized)
                )

        priority = params.get('priority')
        if priority:
            if priority.isdigit():
                queryset = queryset.filter(priority_id=priority)
            else:
                queryset = queryset.filter(priority__priority_name=priority)

        worker = (params.get('worker') or '').strip()
        if worker:
            if worker.isdigit():
                queryset = queryset.filter(
                    allocations__worker_id=worker).distinct()
            else:
                queryset = queryset.none()

        # Emergency jobs: Open, unapproved, creator auto-assigned when raising it.
        if (params.get('emergency') or '').strip().lower() in ('1', 'true', 'yes'):
            from .drafts import AUTO_ALLOCATION_REMARK
            queryset = queryset.filter(
                approved_by__isnull=True,
                status__status_name__iexact='open',
                allocations__worker_id=F('created_by_id'),
                allocations__remarks=AUTO_ALLOCATION_REMARK,
            ).distinct()

        # Normalise date params: invalid values are ignored instead of raising a 500, and
        # date-only values are zero-padded to YYYY-MM-DD so the end-of-day handling below
        # always applies (e.g. "2026-12-1" would otherwise exclude the whole last day).
        def _clean_date_param(value):
            value = (value or '').strip()
            if not value:
                return None
            try:
                as_date = parse_date(value)
                if as_date:
                    return as_date.isoformat()
                if parse_datetime(value):
                    return value
            except ValueError:
                pass
            return None

        from_date = _clean_date_param(params.get('from_date'))
        to_date = _clean_date_param(params.get('to_date'))
        date_type = (params.get('date_type') or 'created').lower().strip()

        if from_date or to_date:
            to_date_val = to_date
            if to_date_val and len(to_date_val) == 10:
                # Include the entire last day (no 1-second gap before midnight).
                to_date_val = f"{to_date_val} 23:59:59.999999"

            if date_type in ('open', 'approved'):
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        Q(approved_date__gte=from_date, approved_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Open', history__changed_date__gte=from_date,
                          history__changed_date__lte=to_date_val, history__changed_date__gt=F('created_date'))
                    )
                elif from_date:
                    queryset = queryset.filter(
                        Q(approved_date__gte=from_date) |
                        Q(history__status__status_name__iexact='Open',
                          history__changed_date__gte=from_date, history__changed_date__gt=F('created_date'))
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        Q(approved_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Open',
                          history__changed_date__lte=to_date_val, history__changed_date__gt=F('created_date'))
                    )
                queryset = queryset.distinct()

            elif date_type in ('rejected', 'relected'):
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        Q(rejected_date__gte=from_date, rejected_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Rejected',
                          history__changed_date__gte=from_date, history__changed_date__lte=to_date_val)
                    )
                elif from_date:
                    queryset = queryset.filter(
                        Q(rejected_date__gte=from_date) |
                        Q(history__status__status_name__iexact='Rejected',
                          history__changed_date__gte=from_date)
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        Q(rejected_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Rejected',
                          history__changed_date__lte=to_date_val)
                    )
                queryset = queryset.distinct()

            elif date_type == 'blocked':
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='Blocked',
                        history__changed_date__gte=from_date,
                        history__changed_date__lte=to_date_val
                    )
                elif from_date:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='Blocked',
                        history__changed_date__gte=from_date
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='Blocked',
                        history__changed_date__lte=to_date_val
                    )
                queryset = queryset.distinct()

            elif date_type in ('in_progress', 'in progress'):
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='In Progress',
                        history__changed_date__gte=from_date,
                        history__changed_date__lte=to_date_val
                    )
                elif from_date:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='In Progress',
                        history__changed_date__gte=from_date
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        history__status__status_name__iexact='In Progress',
                        history__changed_date__lte=to_date_val
                    )
                queryset = queryset.distinct()

            elif date_type in ('location_approval', 'location approval', 'location_approved'):
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        Q(location_approved_date__gte=from_date, location_approved_date__lte=to_date_val) |
                        Q(history__location_approved_date__gte=from_date,
                          history__location_approved_date__lte=to_date_val)
                    )
                elif from_date:
                    queryset = queryset.filter(
                        Q(location_approved_date__gte=from_date) |
                        Q(history__location_approved_date__gte=from_date)
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        Q(location_approved_date__lte=to_date_val) |
                        Q(history__location_approved_date__lte=to_date_val)
                    )
                queryset = queryset.distinct()

            elif date_type in ('closed', 'completed'):
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        Q(closed_date__gte=from_date, closed_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Completed', history__changed_date__gte=from_date, history__changed_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Closed',
                          history__changed_date__gte=from_date, history__changed_date__lte=to_date_val)
                    )
                elif from_date:
                    queryset = queryset.filter(
                        Q(closed_date__gte=from_date) |
                        Q(history__status__status_name__iexact='Completed', history__changed_date__gte=from_date) |
                        Q(history__status__status_name__iexact='Closed',
                          history__changed_date__gte=from_date)
                    )
                elif to_date_val:
                    queryset = queryset.filter(
                        Q(closed_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Completed', history__changed_date__lte=to_date_val) |
                        Q(history__status__status_name__iexact='Closed',
                          history__changed_date__lte=to_date_val)
                    )
                queryset = queryset.distinct()

            else:
                # Default: created date
                if from_date and to_date_val:
                    queryset = queryset.filter(
                        created_date__gte=from_date, created_date__lte=to_date_val)
                elif from_date:
                    queryset = queryset.filter(created_date__gte=from_date)
                elif to_date_val:
                    queryset = queryset.filter(created_date__lte=to_date_val)
        elif not status and date_type and date_type != 'created':
            # When from_date and to_date are not specified and status is not explicitly passed, filter by date_type stage/status
            if date_type in ('open', 'approved'):
                queryset = queryset.filter(
                    Q(approved_date__isnull=False) | Q(
                        status__status_name__iexact='Open')
                ).distinct()
            elif date_type in ('rejected', 'relected'):
                queryset = queryset.filter(
                    Q(rejected_date__isnull=False) | Q(
                        status__status_name__iexact='Rejected')
                ).distinct()
            elif date_type == 'blocked':
                queryset = queryset.filter(
                    status__status_name__iexact='Blocked').distinct()
            elif date_type in ('in_progress', 'in progress'):
                queryset = queryset.filter(
                    status__status_name__iexact='In Progress').distinct()
            elif date_type in ('location_approval', 'location approval', 'location_approved'):
                queryset = queryset.filter(
                    Q(location_approved_date__isnull=False) | Q(
                        status__status_name__iexact='Location Approval')
                ).distinct()
            elif date_type in ('closed', 'completed'):
                queryset = queryset.filter(
                    Q(closed_date__isnull=False) | Q(
                        status__status_name__in=['Closed', 'Completed'])
                ).distinct()

        return queryset

    def perform_create(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only and cannot raise or create tickets.'})

        kwargs = {}
        if user and not user.is_anonymous:
            kwargs['created_by'] = user
        ticket = serializer.save(**kwargs)
        # A worker raising an emergency ticket is put on it right away, so they
        # can upload media, log hours and add expenses before it is approved.
        # The worker picks Emergency or Normal when raising the ticket.
        if str(self.request.data.get('emergency', '')).strip().lower() in ('1', 'true', 'yes'):
            ensure_creator_allocated(ticket, user)

    def perform_update(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is read-only and cannot edit tickets.'})
        serializer.save()

    @action(detail=False, methods=['get'], url_path='check-throttle')
    def check_throttle(self, request):
        user = request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user and user.is_authenticated else []
        if role_name in ('technician', 'worker') or any(g in ('technician', 'worker') for g in user_groups_lower):
            return Response({'throttled': False, 'is_throttled': False})

        store_id = request.query_params.get('store_id')
        dept_id = request.query_params.get('department_id')
        if not store_id or not dept_id:
            return Response({'error': 'store_id and department_id are required.'}, status=400)
        from apps.stores.models import Store, Department, check_location_approval_throttle
        try:
            store = Store.objects.get(pk=store_id)
            dept = Department.objects.get(pk=dept_id)
        except (Store.DoesNotExist, Department.DoesNotExist):
            return Response({'error': 'Invalid store or department ID.'}, status=404)

        result = check_location_approval_throttle(store, dept)
        return Response(result)

    def destroy(self, request, *args, **kwargs):
        raise exceptions.PermissionDenied(
            {'detail': 'Tickets cannot be deleted to preserve system audit log and tracking integrity.'})

    def perform_destroy(self, instance):
        raise exceptions.PermissionDenied(
            {'detail': 'Tickets cannot be deleted to preserve system audit log and tracking integrity.'})


class AllocationViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    pagination_class = UnfilteredListPagination
    unpaged_filters = (('ticket',),)
    read_prefetch = (
        'ticket__store',
        *user_lookups('worker'),
    )
    queryset = Allocation.objects.all().select_related('ticket', 'worker')
    serializer_class = AllocationSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return AllocationWriteSerializer
        return AllocationSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return Allocation.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower

        if not user.is_superuser and not is_management:
            accessible_store_ids = list(
                user.accessible_stores.values_list('store_id', flat=True))
            if accessible_store_ids:
                queryset = queryset.filter(
                    ticket__store_id__in=accessible_store_ids)

        ticket = self.request.query_params.get("ticket")
        if ticket:
            queryset = queryset.filter(ticket_id=ticket)

        return queryset

    def perform_create(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only and cannot perform create operations.'})

        kwargs = {}
        if user and not user.is_anonymous:
            kwargs['assigned_by'] = user
        allocation = serializer.save(**kwargs)
        if allocation.worker and allocation.ticket and allocation.ticket.store:
            allocation.worker.accessible_stores.add(allocation.ticket.store)

    def perform_update(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only and cannot perform update operations.'})

        allocation = serializer.save()
        if allocation.worker and allocation.ticket and allocation.ticket.store:
            allocation.worker.accessible_stores.add(allocation.ticket.store)


class WorkLogViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    pagination_class = UnfilteredListPagination
    unpaged_filters = (
        ('ticket',), ('worker',), ('date',), ('work_date',),
        ('from_date', 'to_date'), ('date_from', 'date_to'), ('start_date', 'end_date'),
    )
    read_prefetch = (
        'allocation__ticket__store',
        *user_lookups('worker'),
        *user_lookups('allocation__worker'),
    )
    queryset = WorkLog.objects.all().select_related('ticket', 'ticket__store', 'ticket__status',
                                                    'worker', 'allocation').prefetch_related('stores')
    serializer_class = WorkLogSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return WorkLogWriteSerializer
        return WorkLogSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return WorkLog.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower
        is_admin = user.is_superuser or any(x in role_name for x in ['admin', 'administrator', 'office']) or any(
            x in ' '.join(user_groups_lower) for x in ['admin', 'office'])

        if not is_admin and not is_management:
            accessible_store_ids = list(
                user.accessible_stores.values_list('store_id', flat=True))
            cond = Q(worker=user)
            if accessible_store_ids:
                cond |= Q(ticket__store_id__in=accessible_store_ids) | Q(
                    stores__store_id__in=accessible_store_ids)
            queryset = queryset.filter(cond).distinct()

        ticket = self.request.query_params.get("ticket")
        if ticket:
            queryset = queryset.filter(ticket_id=ticket)

        worker = self.request.query_params.get("worker")
        if worker:
            queryset = queryset.filter(worker_id=worker)

        work_date = self.request.query_params.get(
            "date") or self.request.query_params.get("work_date")
        if work_date:
            queryset = queryset.filter(work_date=work_date)

        from_date = self.request.query_params.get("from_date") or self.request.query_params.get(
            "date_from") or self.request.query_params.get("start_date")
        if from_date:
            queryset = queryset.filter(work_date__gte=from_date)

        to_date = self.request.query_params.get("to_date") or self.request.query_params.get(
            "date_to") or self.request.query_params.get("end_date")
        if to_date:
            queryset = queryset.filter(work_date__lte=to_date)

        log_type = self.request.query_params.get("log_type")
        if log_type:
            queryset = queryset.filter(log_type=log_type)

        return queryset.order_by('work_date', 'from_time', 'created_date')

    def perform_create(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is read-only.'})
        from decimal import Decimal
        worker = serializer.validated_data.get('worker') or user
        if serializer.validated_data.get('hourly_rate') is None:
            rate = serializer._get_rate(worker) if hasattr(
                serializer, '_get_rate') else None
            hourly_rate = rate.hourly_rate if rate else Decimal('0.00')
            serializer.validated_data['hourly_rate'] = hourly_rate
            hours = serializer.validated_data.get('hours') or Decimal('0.00')
            serializer.validated_data['labour_amount'] = Decimal(
                str(hours)) * hourly_rate
        if 'worker' not in serializer.validated_data and user and not user.is_anonymous:
            instance = serializer.save(worker=user)
        else:
            instance = serializer.save()
        if instance.worker and instance.stores.exists():
            for st in instance.stores.all():
                instance.worker.accessible_stores.add(st)

    def perform_update(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is read-only.'})
        if serializer.instance.is_claimed:
            raise exceptions.PermissionDenied(
                {'detail': 'This work log has been claimed and cannot be modified.'})
        instance = serializer.save()
        if instance.worker and instance.stores.exists():
            for st in instance.stores.all():
                instance.worker.accessible_stores.add(st)

    def perform_destroy(self, instance):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is read-only.'})
        if instance.is_claimed:
            raise exceptions.PermissionDenied(
                {'detail': 'This work log has been claimed and cannot be deleted.'})
        instance.delete()

    @action(detail=False, methods=['get'])
    def timesheet(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({'error': 'Authentication required.'}, status=401)

        worker_id = request.query_params.get('worker')
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_admin_or_mgmt = user.is_superuser or any(x in role_name for x in ['admin', 'office', 'management']) or any(
            x in ' '.join(user_groups_lower) for x in ['admin', 'office', 'management'])

        if worker_id and is_admin_or_mgmt:
            from apps.accounts.models import CustomUser
            worker = CustomUser.objects.filter(pk=worker_id).first() or user
        else:
            worker = user

        date_str = request.query_params.get('date')
        if date_str:
            try:
                from datetime import datetime
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                target_date = timezone.localdate()
        else:
            target_date = timezone.localdate()

        logs = WorkLog.objects.filter(
            worker=worker,
            work_date=target_date
        ).select_related('ticket', 'ticket__store', 'ticket__status', 'worker').prefetch_related('stores').order_by('from_time', 'created_date')

        from datetime import timedelta, time
        next_date = target_date + timedelta(days=1)
        next_day_logs = WorkLog.objects.filter(
            worker=worker,
            work_date=next_date,
            from_time__lt=time(8, 0)
        ).select_related('ticket', 'ticket__store', 'ticket__status', 'worker').prefetch_related('stores').order_by('from_time', 'created_date')

        daily_goal_hours = 10.0
        total_hours = sum([float(log.hours or 0) for log in logs])
        total_minutes = int(round(total_hours * 60))
        completion_pct = min(
            100, int(round((total_hours / daily_goal_hours) * 100)))

        sessions = []
        for log in logs:
            is_ticket = bool(log.ticket_id)
            start_mins = None
            end_mins = None
            if log.from_time and log.to_time:
                start_mins = log.from_time.hour * 60 + log.from_time.minute
                raw_end = log.to_time.hour * 60 + log.to_time.minute
                if raw_end <= start_mins and (log.hours or 0) > 0:
                    raw_end += 1440
                end_mins = raw_end

            loc_list = []
            if is_ticket and log.ticket and log.ticket.store:
                loc_list.append({
                    'id': log.ticket.store.store_id,
                    'name': log.ticket.store.store_name,
                    'short_code': log.ticket.store.short_code
                })
            else:
                for st in log.stores.all():
                    loc_list.append({
                        'id': st.store_id,
                        'name': st.store_name,
                        'short_code': st.short_code
                    })

            sessions.append({
                'id': log.worklog_id,
                'worklog_id': log.worklog_id,
                'log_type': log.log_type or ('ticket' if is_ticket else 'timesheet'),
                'is_ticket': is_ticket,
                'ticket_id': log.ticket_id,
                'ticket_work_order_no': log.ticket.work_order_no if log.ticket else None,
                'ticket_title': log.ticket.title if log.ticket else None,
                'dateKey': target_date.strftime('%Y-%m-%d'),
                'work_date': target_date.strftime('%Y-%m-%d'),
                'from_time': log.from_time.strftime('%H:%M') if log.from_time else None,
                'to_time': log.to_time.strftime('%H:%M') if log.to_time else None,
                'start': start_mins,
                'end': end_mins,
                'hours': float(log.hours or 0),
                'work_done': log.work_done or '',
                'remarks': log.work_done or '',
                'locations': loc_list,
                'locationIds': [l['id'] for l in loc_list],
                'is_claimed': log.is_claimed,
                'is_draft': is_record_draft(log),
                'is_locked': bool(is_ticket or log.is_claimed)
            })

        for log in next_day_logs:
            is_ticket = bool(log.ticket_id)
            start_mins = None
            end_mins = None
            if log.from_time and log.to_time:
                start_mins = 1440 + log.from_time.hour * 60 + log.from_time.minute
                raw_end = 1440 + log.to_time.hour * 60 + log.to_time.minute
                if raw_end <= start_mins and (log.hours or 0) > 0:
                    raw_end += 1440
                end_mins = raw_end

            loc_list = []
            if is_ticket and log.ticket and log.ticket.store:
                loc_list.append({
                    'id': log.ticket.store.store_id,
                    'name': log.ticket.store.store_name,
                    'short_code': log.ticket.store.short_code
                })
            else:
                for st in log.stores.all():
                    loc_list.append({
                        'id': st.store_id,
                        'name': st.store_name,
                        'short_code': st.short_code
                    })

            sessions.append({
                'id': log.worklog_id,
                'worklog_id': log.worklog_id,
                'log_type': log.log_type or ('ticket' if is_ticket else 'timesheet'),
                'is_ticket': is_ticket,
                'ticket_id': log.ticket_id,
                'ticket_work_order_no': log.ticket.work_order_no if log.ticket else None,
                'ticket_title': log.ticket.title if log.ticket else None,
                'dateKey': next_date.strftime('%Y-%m-%d'),
                'work_date': next_date.strftime('%Y-%m-%d'),
                'from_time': log.from_time.strftime('%H:%M') if log.from_time else None,
                'to_time': log.to_time.strftime('%H:%M') if log.to_time else None,
                'start': start_mins,
                'end': end_mins,
                'hours': float(log.hours or 0),
                'work_done': log.work_done or '',
                'remarks': log.work_done or '',
                'locations': loc_list,
                'locationIds': [l['id'] for l in loc_list],
                'is_claimed': log.is_claimed,
                'is_draft': is_record_draft(log),
                'is_locked': bool(is_ticket or log.is_claimed)
            })

        # Check if worker has an active leave covering target_date
        leave_entry = WorkerLeave.objects.filter(
            worker=worker,
            start_date__lte=target_date,
            end_date__gte=target_date,
            status__in=['approved', 'pending']
        ).first()

        return Response({
            'date': target_date.strftime('%Y-%m-%d'),
            'today': timezone.localdate().strftime('%Y-%m-%d'),
            'worker_id': getattr(worker, 'user_id', worker.pk),
            'worker_name': worker.get_full_name() or worker.username,
            'daily_goal_hours': daily_goal_hours,
            'total_booked_hours': round(total_hours, 2),
            'total_booked_minutes': total_minutes,
            'completion_percentage': completion_pct,
            'is_on_leave': bool(leave_entry),
            'leave': {
                'leave_id': leave_entry.leave_id,
                'leave_type': leave_entry.leave_type,
                'leave_type_display': leave_entry.get_leave_type_display(),
                'status': leave_entry.status,
                'is_half_day': leave_entry.is_half_day,
                'half_day_slot': getattr(leave_entry, 'half_day_slot', ''),
                'half_day_slot_display': leave_entry.get_half_day_slot_display() if getattr(leave_entry, 'half_day_slot', '') else '',
                'hours': float(leave_entry.hours),
                'start_date': str(leave_entry.start_date),
                'end_date': str(leave_entry.end_date),
                'reason': leave_entry.reason,
            } if leave_entry else None,
            'sessions': sessions
        })

    @action(detail=False, methods=['get'])
    def timesheet_calendar(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({'error': 'Authentication required.'}, status=401)

        worker_id = request.query_params.get('worker')
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_admin_or_mgmt = user.is_superuser or any(x in role_name for x in ['admin', 'office', 'management']) or any(
            x in ' '.join(user_groups_lower) for x in ['admin', 'office', 'management'])

        if worker_id and is_admin_or_mgmt:
            from apps.accounts.models import CustomUser
            worker = CustomUser.objects.filter(pk=worker_id).first() or user
        else:
            worker = user

        today = timezone.localdate()
        try:
            year = int(request.query_params.get('year', today.year))
            month = int(request.query_params.get('month', today.month))
        except (ValueError, TypeError):
            year = today.year
            month = today.month

        from django.db.models import Sum

        logs = WorkLog.objects.filter(
            worker=worker,
            work_date__year=year,
            work_date__month=month
        ).values('work_date').annotate(total_hours=Sum('hours'))

        daily_goal = 10.0
        days_map = {}
        for entry in logs:
            dt_key = entry['work_date'].strftime('%Y-%m-%d')
            h = float(entry['total_hours'] or 0)
            pct = min(100, int(round((h / daily_goal) * 100)))
            days_map[dt_key] = {
                'total_hours': round(h, 2),
                'completion_percentage': pct
            }

        # Integrate leaves across this month
        import calendar
        from datetime import date, timedelta
        _, last_day = calendar.monthrange(year, month)
        month_start = date(year, month, 1)
        month_end = date(year, month, last_day)

        month_leaves = WorkerLeave.objects.filter(
            worker=worker,
            start_date__lte=month_end,
            end_date__gte=month_start,
            status__in=['approved', 'pending']
        )
        for l in month_leaves:
            cur = max(l.start_date, month_start)
            end_cur = min(l.end_date, month_end)
            while cur <= end_cur:
                dt_key = cur.strftime('%Y-%m-%d')
                if dt_key not in days_map:
                    days_map[dt_key] = {
                        'total_hours': 0.0,
                        'completion_percentage': 0,
                    }
                days_map[dt_key]['is_leave'] = True
                days_map[dt_key]['leave_id'] = l.leave_id
                days_map[dt_key]['leave_type'] = l.leave_type
                days_map[dt_key]['leave_type_display'] = l.get_leave_type_display()
                days_map[dt_key]['leave_status'] = l.status
                days_map[dt_key]['leave_reason'] = l.reason
                days_map[dt_key]['is_half_day'] = l.is_half_day
                days_map[dt_key]['half_day_slot'] = getattr(
                    l, 'half_day_slot', '')
                days_map[dt_key]['half_day_slot_display'] = l.get_half_day_slot_display(
                ) if getattr(l, 'half_day_slot', '') else ''
                cur += timedelta(days=1)

        return Response({
            'year': year,
            'month': month,
            'today': today.strftime('%Y-%m-%d'),
            'days': days_map
        })

    @action(detail=False, methods=['post'])
    def timesheet_reset(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({'error': 'Authentication required.'}, status=401)

        date_str = request.data.get('date')
        if not date_str:
            return Response({'error': 'Date is required.'}, status=400)

        location_ids = request.data.get('location_ids', [])

        qs = WorkLog.objects.filter(
            worker=user,
            work_date=date_str,
            ticket__isnull=True,
            is_claimed=False
        )
        if location_ids:
            qs = qs.filter(stores__store_id__in=location_ids).distinct()

        deleted_count = qs.count()
        qs.delete()
        return Response({
            'message': f'Successfully reset {deleted_count} timesheet session(s).',
            'deleted_count': deleted_count
        })


class TicketHistoryViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    pagination_class = UnfilteredListPagination
    unpaged_filters = (('ticket',),)
    read_prefetch = (
        'ticket__store',
        *user_lookups('changed_by'),
    )
    queryset = TicketHistory.objects.all().select_related('ticket', 'changed_by')
    serializer_class = TicketHistorySerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return TicketHistory.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower

        if not user.is_superuser and not is_management:
            accessible_store_ids = list(
                user.accessible_stores.values_list('store_id', flat=True))
            if accessible_store_ids:
                queryset = queryset.filter(
                    ticket__store_id__in=accessible_store_ids)

        ticket = self.request.query_params.get("ticket")
        if ticket:
            queryset = queryset.filter(ticket_id=ticket)

        return queryset


class TicketChatPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class TicketChatMessageViewSet(viewsets.ModelViewSet):
    queryset = TicketChatMessage.objects.all()
    serializer_class = TicketChatMessageSerializer
    pagination_class = TicketChatPagination

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return TicketChatMessage.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower

        if not user.is_superuser and not is_management:
            accessible_store_ids = list(
                user.accessible_stores.values_list('store_id', flat=True))
            if accessible_store_ids:
                queryset = queryset.filter(
                    ticket__store_id__in=accessible_store_ids)
            else:
                return TicketChatMessage.objects.none()

        ticket_id = self.request.query_params.get("ticket")
        if ticket_id:
            queryset = queryset.filter(ticket_id=ticket_id)
        else:
            return TicketChatMessage.objects.none()

        return queryset.order_by('-created_date')


class ComplaintIssueTypeViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ComplaintIssueType.objects.filter(
        is_active=True).order_by('name')
    serializer_class = ComplaintIssueTypeSerializer
    pagination_class = None

    def get_queryset(self):
        queryset = super().get_queryset()
        role_type = self.request.query_params.get('role_type')
        if role_type:
            queryset = queryset.filter(
                Q(role_type=role_type) | Q(role_type='all'))
        return queryset


class ComplaintViewSet(ReadPrefetchMixin, viewsets.ModelViewSet):
    read_prefetch = (
        'related_tickets__store',
        'related_tickets__department',
        'related_tickets__status',
        *user_lookups('complainant'),
        *user_lookups('against_user'),
    )
    queryset = Complaint.objects.all()
    serializer_class = ComplaintSerializer

    def get_queryset(self):
        user = self.request.user
        if not user or user.is_anonymous:
            return Complaint.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_admin = user.is_superuser or role_name in ('administrator', 'admin')
        is_office_admin = 'office' in role_name or any(
            'office' in g for g in user_groups_lower)
        is_management = role_name in (
            'management', 'management team') or 'management' in user_groups_lower

        queryset = Complaint.objects.select_related(
            'ticket', 'ticket__store', 'ticket__department', 'ticket__status', 'ticket__nature',
            'complainant', 'complainant__role',
            'against_user', 'against_user__role',
            'issue_type'
        ).prefetch_related('related_tickets', 'media_files')

        # Check all-complaint-view permissions
        has_all_view = (
            user.is_superuser or
            user.has_perm('maintenance.can_view_all_complaint') or
            user.has_perm('maintenance.all_complaint_view') or
            role_name in ('administrator', 'admin') or
            is_management or
            is_office_admin
        )

        can_view_mgr = user.has_perm(
            'maintenance.can_view_manager_complaint') or has_all_view
        can_view_wkr = user.has_perm(
            'maintenance.can_view_worker_complaint') or has_all_view

        if has_all_view:
            # Users with all_complaint_view can see complaints across all profiles
            if can_view_mgr and not can_view_wkr:
                queryset = queryset.filter(
                    complaint_type='manager_against_worker')
            elif can_view_wkr and not can_view_mgr:
                queryset = queryset.filter(
                    complaint_type='worker_against_manager')
        else:
            # Workers and managers only see complaints created in their own accounts
            queryset = queryset.filter(complainant=user)

        # Query filters
        ticket_id = self.request.query_params.get('ticket_id')
        if ticket_id:
            queryset = queryset.filter(Q(ticket_id=ticket_id) | Q(
                related_tickets__ticket_id=ticket_id)).distinct()

        complaint_type = self.request.query_params.get('complaint_type')
        if complaint_type:
            queryset = queryset.filter(complaint_type=complaint_type)

        status_val = self.request.query_params.get('status')
        if status_val:
            queryset = queryset.filter(status=status_val)

        search = self.request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(ticket__work_order_no__icontains=search) |
                Q(ticket__title__icontains=search) |
                Q(complainant__full_name__icontains=search) |
                Q(complainant__username__icontains=search) |
                Q(against_user__full_name__icontains=search) |
                Q(against_user__username__icontains=search) |
                Q(issue_type__name__icontains=search) |
                Q(custom_issue__icontains=search) |
                Q(description__icontains=search)
            ).distinct()

        return queryset.order_by('-created_at')

    def perform_create(self, serializer):
        complaint = serializer.save(complainant=self.request.user)
        # Handle media upload attached directly in multipart request
        files = self.request.FILES.getlist(
            'files') or self.request.FILES.getlist('media')
        if files:
            from apps.common.models import Media
            for f in files:
                Media.objects.create(
                    complaint=complaint,
                    ticket=complaint.ticket,
                    uploaded_by=self.request.user,
                    file_name=f.name[:250],
                    file_url=f
                )

    @action(detail=True, methods=['post'])
    def update_status(self, request, pk=None):
        complaint = self.get_object()
        new_status = request.data.get('status')
        resolution_notes = request.data.get('resolution_notes')

        if new_status:
            complaint.status = new_status
        if resolution_notes is not None:
            complaint.resolution_notes = resolution_notes
        complaint.save()
        return Response(ComplaintSerializer(complaint).data)

    @action(detail=True, methods=['post'])
    def add_media(self, request, pk=None):
        complaint = self.get_object()
        files = request.FILES.getlist(
            'files') or request.FILES.getlist('media')
        if not files:
            return Response({'error': 'No files uploaded'}, status=400)

        from apps.common.models import Media
        created_media = []
        for f in files:
            m = Media.objects.create(
                complaint=complaint,
                ticket=complaint.ticket,
                uploaded_by=request.user,
                file_name=f.name[:250],
                file_url=f
            )
            created_media.append(m)

        return Response(ComplaintSerializer(complaint).data)

    @action(detail=True, methods=['delete'], url_path='delete_media/(?P<media_id>[^/.]+)')
    def delete_media(self, request, pk=None, media_id=None):
        complaint = self.get_object()
        from apps.common.models import Media
        try:
            m = Media.objects.get(media_id=media_id, complaint=complaint)
            m.delete()
            return Response({'status': 'deleted'})
        except Media.DoesNotExist:
            return Response({'error': 'Media not found'}, status=404)


class WorkerLeaveViewSet(viewsets.ModelViewSet):
    serializer_class = WorkerLeaveSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_admin_or_mgmt = user.is_superuser or any(x in role_name for x in ['admin', 'office', 'management']) or any(
            x in ' '.join(user_groups_lower) for x in ['admin', 'office', 'management'])

        worker_param = self.request.query_params.get('worker')
        mine_param = self.request.query_params.get('mine')

        if not is_admin_or_mgmt or mine_param == 'true':
            qs = WorkerLeave.objects.filter(worker=user)
        elif worker_param:
            qs = WorkerLeave.objects.filter(worker_id=worker_param)
        else:
            qs = WorkerLeave.objects.all()

        status_param = self.request.query_params.get('status')
        if status_param and status_param != 'all':
            qs = qs.filter(status=status_param)

        leave_type_param = self.request.query_params.get('leave_type')
        if leave_type_param and leave_type_param != 'all':
            qs = qs.filter(leave_type=leave_type_param)

        search_param = self.request.query_params.get('search')
        if search_param:
            from django.db.models import Q
            qs = qs.filter(
                Q(worker__first_name__icontains=search_param) |
                Q(worker__last_name__icontains=search_param) |
                Q(worker__username__icontains=search_param) |
                Q(worker__employee_no__icontains=search_param) |
                Q(reason__icontains=search_param) |
                Q(admin_notes__icontains=search_param)
            )

        from_date = self.request.query_params.get('from_date')
        to_date = self.request.query_params.get('to_date')
        if from_date:
            qs = qs.filter(end_date__gte=from_date)
        if to_date:
            qs = qs.filter(start_date__lte=to_date)

        year = self.request.query_params.get('year')
        month = self.request.query_params.get('month')
        if year and month:
            try:
                import calendar
                from datetime import date
                y, m = int(year), int(month)
                _, last_day = calendar.monthrange(y, m)
                qs = qs.filter(start_date__lte=date(
                    y, m, last_day), end_date__gte=date(y, m, 1))
            except (ValueError, TypeError):
                pass

        return qs.select_related('worker', 'worker__role', 'approved_by').prefetch_related('worker__sub_departments').order_by('-created_at', '-start_date')

    def perform_create(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        is_admin_or_mgmt = user.is_superuser or any(
            x in role_name for x in ['admin', 'office', 'management'])
        worker = user
        worker_id = self.request.data.get(
            'worker_id') or self.request.data.get('worker')
        if worker_id and is_admin_or_mgmt:
            from apps.accounts.models import CustomUser
            target_worker = CustomUser.objects.filter(pk=worker_id).first()
            if target_worker:
                worker = target_worker

        status_val = self.request.data.get('status') or 'pending'
        serializer.save(
            worker=worker,
            status=status_val,
            approved_by=user if status_val == 'approved' and is_admin_or_mgmt else None
        )

    @action(detail=False, methods=['get'])
    def stats(self, request):
        from datetime import date
        today = date.today()
        first_day_of_month = date(today.year, today.month, 1)

        user = request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_admin_or_mgmt = user.is_superuser or any(x in role_name for x in ['admin', 'office', 'management']) or any(
            x in ' '.join(user_groups_lower) for x in ['admin', 'office', 'management']
        )

        base_qs = WorkerLeave.objects.all(
        ) if is_admin_or_mgmt else WorkerLeave.objects.filter(worker=user)

        pending_count = base_qs.filter(status='pending').count()
        approved_this_month = base_qs.filter(
            status='approved', start_date__gte=first_day_of_month).count()
        active_today = base_qs.filter(
            status='approved', start_date__lte=today, end_date__gte=today).count()
        rejected_count = base_qs.filter(status='rejected').count()
        all_count = base_qs.count()

        return Response({
            'total': all_count,
            'pending': pending_count,
            'approved_this_month': approved_this_month,
            'active_today': active_today,
            'rejected': rejected_count,
        })

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        leave = self.get_object()
        # Verify no conflicting approved leave exists
        conflicting = WorkerLeave.objects.filter(
            worker=leave.worker,
            status='approved',
            start_date__lte=leave.end_date,
            end_date__gte=leave.start_date,
        ).exclude(pk=leave.pk)

        has_conflict = False
        for c in conflicting:
            if not leave.is_half_day or not c.is_half_day:
                has_conflict = True
                break
            elif not leave.half_day_slot or not c.half_day_slot or leave.half_day_slot == c.half_day_slot:
                has_conflict = True
                break

        if has_conflict:
            return Response(
                {'error': 'Cannot approve: An already approved leave overlaps with this period.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        leave.status = 'approved'
        leave.approved_by = request.user
        if 'admin_notes' in request.data:
            leave.admin_notes = request.data.get('admin_notes', '')
        leave.save()
        return Response(WorkerLeaveSerializer(leave).data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        leave = self.get_object()
        leave.status = 'rejected'
        leave.admin_notes = request.data.get('admin_notes', '')
        leave.approved_by = request.user
        leave.save()
        return Response(WorkerLeaveSerializer(leave).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        leave = self.get_object()
        leave.status = 'cancelled'
        leave.save()
        return Response(WorkerLeaveSerializer(leave).data)

    @action(detail=False, methods=['post'])
    def bulk_approve(self, request):
        leave_ids = request.data.get('leave_ids', [])
        if not isinstance(leave_ids, list) or not leave_ids:
            return Response({'error': 'No leave IDs provided'}, status=status.HTTP_400_BAD_REQUEST)

        leaves = list(WorkerLeave.objects.filter(
            leave_id__in=leave_ids, status='pending').select_related('worker'))
        approved_count = 0
        skipped_conflicts = 0

        for leave in leaves:
            conflicting = WorkerLeave.objects.filter(
                worker=leave.worker,
                status='approved',
                start_date__lte=leave.end_date,
                end_date__gte=leave.start_date,
            ).exclude(pk=leave.pk)

            conflict = False
            for c in conflicting:
                if not leave.is_half_day or not c.is_half_day:
                    conflict = True
                    break
                elif not leave.half_day_slot or not c.half_day_slot or leave.half_day_slot == c.half_day_slot:
                    conflict = True
                    break

            if conflict:
                skipped_conflicts += 1
            else:
                leave.status = 'approved'
                leave.approved_by = request.user
                leave.save()
                approved_count += 1

        return Response({
            'approved_count': approved_count,
            'skipped_conflicts': skipped_conflicts,
        })
