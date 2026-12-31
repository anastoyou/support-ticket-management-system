import re
from django.db.models import Q, Prefetch, Count, F, Case, When, Value, IntegerField
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets, exceptions, status, mixins, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from decimal import Decimal

from rest_framework.views import APIView
from .models import (
    ExpenseType, EmployeeRate, Expense, Reconciliation, WorkerClaim,
    LedgerBatch, LedgerGroup, Ledger, ApprovalWorkflow, ApprovalStep,
    ApprovalInstance, AuditEvent, Payment,
    PaymentSettings, BundleTransferLog, BundlePaymentOTP, Vendor
)
from .serializers import (
    ExpenseTypeSerializer, EmployeeRateSerializer, ExpenseSerializer,
    ReconciliationSerializer, ExpenseWriteSerializer, ExpenseTypeWriteSerializer,
    WorkerClaimSerializer, WorkerClaimWriteSerializer,
    LedgerBatchSerializer, LedgerBatchWriteSerializer,
    LedgerGroupSerializer, LedgerSerializer, LedgerWriteSerializer,
    ApprovalWorkflowSerializer, ApprovalStepSerializer, ApprovalInstanceSerializer,
    AuditEventSerializer, PaymentSerializer,
    PaymentSettingsSerializer, BundleTransferLogSerializer,
    serialize_store_summary, serialize_user_summary, VendorSerializer
)
from .services import (
    BundleService, LedgerService, ApprovalService, PaymentService,
    create_audit_event, resolve_worker_collection_store,
    assign_default_cash_office_on_approval, _is_finance_admin,
    _is_cash_officer_capable, classify_cash_officer_scope,
    get_cash_officer_allocated_claim_q, get_cash_officer_allocated_claims_qs,
    apply_expense_credit_mark, _is_office_admin_or_finance_admin, is_credit_claim
)
from apps.maintenance.drafts import exclude_drafts, is_record_draft, draft_block_message


def _parse_optional_bool(val):
    if val is None or val == '':
        return None
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ('true', '1', 'yes', 'on'):
        return True
    if s in ('false', '0', 'no', 'off'):
        return False
    return None


def _require_vendor_for_credit(mark_as_credit, vendor):
    """
    Reject a move to Credit Bills without a valid vendor *before* any approval is saved,
    so an expense is never left approved but not marked as credit.
    """
    if not mark_as_credit:
        return
    from django.core.exceptions import ValidationError as DjangoValidationError
    from .services import resolve_credit_vendor
    try:
        resolve_credit_vendor(vendor)
    except DjangoValidationError as e:
        raise exceptions.ValidationError({'detail': e.messages[0] if e.messages else str(e)})


# Everything ExpenseSerializer reads. A relation missing here costs queries per expense.
EXPENSE_SELECT_RELATED = (
    'worker', 'worker__role',
    'ticket', 'ticket__store', 'ticket__nature__sub_department__department',
    'ticket__department', 'ticket__status',
    'expense_type', 'expense_type__parent', 'expense_type__department',
    'responsible_store', 'added_by', 'added_by__role',
    'credit_assigned_to', 'credit_assigned_to__role',
    'credit_marked_by', 'credit_marked_by__role',
    'vendor', 'claim',
)
EXPENSE_PREFETCH = (
    'receipts',
    'worker__sub_departments',
    'worker__preferred_collection_store__area',
    'worker__secondary_collection_store__area',
    'added_by__sub_departments',
    'added_by__preferred_collection_store__area',
    'added_by__secondary_collection_store__area',
    'ledgers__ledger_group',
    'claim__ledgers__ledger_group',
    'approval_instances__step__assigned_role',
    'approval_instances__step__assigned_users',
    'approval_instances__action_by',
)


class FinancePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 1000

    def paginate_queryset(self, queryset, request, view=None):
        if (request.query_params.get('all') == 'true' or
                request.query_params.get('no_page') == 'true' or
                request.query_params.get('page_size') == 'all'):
            return None
        self.queryset = queryset
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        total_amount = None
        stats = {}
        if hasattr(self, 'queryset'):
            try:
                from django.db.models import Sum, Count, Q
                if hasattr(self.queryset.model, 'amount'):
                    if hasattr(self.queryset.model, 'approved'):
                        agg = self.queryset.aggregate(
                            total_sum=Sum('amount'),
                            approved_count=Count('pk', filter=Q(approved=True) | Q(
                                expense_type__approve_required=False)),
                            pending_count=Count('pk', filter=Q(approved=False) & (
                                Q(expense_type__isnull=True) | Q(expense_type__approve_required=True))),
                            unclaimed_count=Count('pk', filter=Q(is_claimed=False, claim__isnull=True) & (
                                Q(approved=True) | Q(expense_type__approve_required=False)))
                        )
                        stats['approved_count'] = agg.get('approved_count', 0)
                        stats['pending_count'] = agg.get('pending_count', 0)
                        stats['unclaimed_count'] = agg.get(
                            'unclaimed_count', 0)
                    else:
                        agg = self.queryset.aggregate(total_sum=Sum('amount'))

                    if agg.get('total_sum') is not None:
                        total_amount = float(agg['total_sum'])
                elif self.queryset.model.__name__ == 'WorkerClaim':
                    agg = self.queryset.aggregate(
                        total_bundles=Count('pk'),
                        pending_bundles=Count('pk', filter=Q(
                            status__in=['Submitted', 'In Review'])),
                        approved_bundles=Count(
                            'pk', filter=Q(status='Approved'))
                    )
                    from apps.finance.models import Expense
                    eligible_qs = exclude_drafts(Expense.objects.filter(
                        is_claimed=False,
                        claim__isnull=True
                    ).filter(
                        Q(approved=True) | Q(expense_type__approve_required=False)
                    ))
                    req = getattr(self, 'request', None)
                    if req:
                        from_date = req.query_params.get(
                            'from_date') or req.query_params.get('date_from')
                        to_date = req.query_params.get(
                            'to_date') or req.query_params.get('date_to')
                        if from_date:
                            eligible_qs = eligible_qs.filter(
                                expense_date__gte=from_date)
                        if to_date:
                            eligible_qs = eligible_qs.filter(
                                expense_date__lte=to_date)

                        user = getattr(req, 'user', None)
                        if user and not user.is_anonymous and not getattr(user, 'is_superuser', False):
                            user_dept_ids = list(user.sub_departments.filter(
                                department__isnull=False).values_list('department_id', flat=True).distinct())
                            if not user_dept_ids and hasattr(user, 'department') and user.department:
                                user_dept_ids = [user.department.pk]
                            if user_dept_ids:
                                eligible_qs = eligible_qs.filter(
                                    worker__sub_departments__department_id__in=user_dept_ids)

                    stats['total_bundles_count'] = agg.get('total_bundles', 0)
                    stats['pending_bundles_count'] = agg.get(
                        'pending_bundles', 0)
                    stats['approved_bundles_count'] = agg.get(
                        'approved_bundles', 0)
                    stats['unclaimed_expenses_count'] = eligible_qs.count()
            except Exception:
                pass

        res = {
            'count': self.page.paginator.count,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'results': data
        }
        if total_amount is not None:
            res['total_amount'] = total_amount
        res.update(stats)
        return Response(res)


class LedgerPagination(FinancePagination):
    # A ledger carries all its bundles and expenses (about 0.6 MB each), so the default page is small.
    page_size = 10


class ExpenseTypeViewSet(viewsets.ModelViewSet):
    queryset = ExpenseType.objects.all().select_related('parent', 'department')
    serializer_class = ExpenseTypeSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return ExpenseTypeWriteSerializer
        return ExpenseTypeSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        department = self.request.query_params.get('department')
        if department:
            queryset = queryset.filter(department_id=department)

        has_parent = self.request.query_params.get('has_parent')
        if has_parent is not None:
            if has_parent.lower() in ['true', '1']:
                queryset = queryset.filter(parent__isnull=False)
            elif has_parent.lower() in ['false', '0']:
                queryset = queryset.filter(parent__isnull=True)
        elif self.action == 'list':
            queryset = queryset.filter(parent__isnull=False)

        return queryset


class EmployeeRateViewSet(viewsets.ModelViewSet):
    queryset = EmployeeRate.objects.all().select_related(
        'worker', 'worker__role',
        'worker__preferred_collection_store__area', 'worker__secondary_collection_store__area'
    ).prefetch_related('worker__sub_departments')
    serializer_class = EmployeeRateSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return EmployeeRate.objects.none()

        if user.is_superuser or user.has_perm('finance.view_employeerate') or user.has_perm('accounts.view_customuser'):
            return queryset

        return queryset.filter(worker=user)


class VendorViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                    mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """
    Vendors for Credit Bills. Any signed-in user can list them; users who can mark expenses
    as Credit Bills can add a vendor on the spot or correct its name / phone.
    """
    queryset = Vendor.objects.filter(is_active=True).order_by('vendor_name')
    serializer_class = VendorSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        queryset = super().get_queryset()
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(Q(vendor_name__icontains=search) | Q(phone__icontains=search))
        return queryset

    def _check_manage_permission(self, perm, message):
        user = self.request.user
        allowed = (
            _is_office_admin_or_finance_admin(user)
            or user.has_perm(perm)
            or user.has_perm('finance.approve_expense')
            or user.has_perm('finance.mark_credit_expense')
        )
        if not allowed:
            raise exceptions.PermissionDenied({'detail': message})

    def perform_create(self, serializer):
        self._check_manage_permission('finance.add_vendor', 'You do not have permission to add vendors.')
        user = self.request.user
        vendor = serializer.save(created_by=user)
        create_audit_event('Vendor', vendor.vendor_id, 'VENDOR_CREATED', actor=user, payload={
            'vendor_name': vendor.vendor_name, 'phone': vendor.phone}, ip_address=self.request.META.get('REMOTE_ADDR'))

    def perform_update(self, serializer):
        self._check_manage_permission('finance.change_vendor', 'You do not have permission to edit vendors.')
        before = {'vendor_name': serializer.instance.vendor_name, 'phone': serializer.instance.phone}
        vendor = serializer.save()
        after = {'vendor_name': vendor.vendor_name, 'phone': vendor.phone}
        if before != after:
            create_audit_event('Vendor', vendor.vendor_id, 'VENDOR_UPDATED', actor=self.request.user, payload={
                'before': before, 'after': after}, ip_address=self.request.META.get('REMOTE_ADDR'))


class ExpenseViewSet(viewsets.ModelViewSet):
    queryset = Expense.objects.all().order_by('-expense_date', '-expense_id').select_related('worker',
                                                                                             'worker__role').prefetch_related('worker__sub_departments')
    serializer_class = ExpenseSerializer
    pagination_class = FinancePagination

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return ExpenseWriteSerializer
        return ExpenseSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return Expense.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]
        is_management_or_admin = (
            role_name in (
                'management', 'management team', 'administrator', 'admin',
                'office administrator', 'finance', 'accountant', 'accounts', 'auditor'
            ) or any(g in user_groups_lower for g in ('management', 'administrator', 'admin', 'office administrator', 'finance', 'accountant', 'accounts'))
        )

        has_finance_perms = (
            user.has_perm('finance.approve_workerclaim') or
            user.has_perm('finance.view_workerclaim') or
            user.has_perm('finance.change_workerclaim') or
            user.has_perm('finance.create_bundle') or
            user.has_perm('finance.submit_bundle') or
            user.has_perm('finance.view_expense') or
            user.has_perm('finance.change_expense') or
            user.has_perm('finance.approve_expense')
        )

        if not user.is_superuser and not getattr(user, 'is_staff', False) and not is_management_or_admin and not has_finance_perms:
            accessible_store_ids = list(
                user.accessible_stores.values_list('store_id', flat=True))
            if accessible_store_ids:
                queryset = queryset.filter(
                    Q(ticket__store_id__in=accessible_store_ids) |
                    Q(responsible_store_id__in=accessible_store_ids) |
                    Q(ticket__isnull=True, responsible_store__isnull=True)
                )

        ticket = self.request.query_params.get("ticket")
        if ticket:
            # A ticket's own screen shows its draft expenses too.
            queryset = queryset.filter(ticket_id=ticket)
        elif self.action == 'list' and _parse_optional_bool(
                self.request.query_params.get("include_drafts")) is not True:
            # Expenses of unapproved emergency tickets stay out of finance lists.
            queryset = exclude_drafts(queryset)

        is_claimed = self.request.query_params.get("is_claimed")
        if is_claimed is not None:
            if is_claimed.lower() in ('false', '0', 'no'):
                queryset = queryset.filter(
                    is_claimed=False, claim__isnull=True)
            elif is_claimed.lower() in ('true', '1', 'yes'):
                queryset = queryset.filter(is_claimed=True)

        bundle_filter = self.request.query_params.get("bundle_filter")
        if bundle_filter and bundle_filter.upper() != 'ALL':
            if bundle_filter.upper() == 'IN_BUNDLE':
                queryset = queryset.filter(
                    Q(is_claimed=True) | Q(claim__isnull=False))
            elif bundle_filter.upper() == 'NOT_IN_BUNDLE':
                queryset = queryset.filter(
                    is_claimed=False, claim__isnull=True)

        is_credit_param = _parse_optional_bool(
            self.request.query_params.get("is_credit")
        )
        if is_credit_param is not None:
            queryset = queryset.filter(is_credit=is_credit_param)

        credit_filter = self.request.query_params.get("credit_filter")
        if credit_filter and credit_filter.upper() != 'ALL':
            cf_upper = credit_filter.upper().strip()
            if cf_upper in ('CREDIT', 'CREDIT_BILLS', 'OFFICE_CREDIT'):
                queryset = queryset.filter(is_credit=True)
            elif cf_upper in ('WORKER', 'REGULAR', 'WORKER_EXPENSES'):
                queryset = queryset.filter(is_credit=False)

        credit_assigned_to_param = self.request.query_params.get("credit_assigned_to")
        if credit_assigned_to_param and str(credit_assigned_to_param).isdigit():
            queryset = queryset.filter(
                is_credit=True,
                credit_assigned_to_id=int(credit_assigned_to_param),
            )

        vendor_param = self.request.query_params.get("vendor")
        if vendor_param and str(vendor_param).isdigit():
            queryset = queryset.filter(is_credit=True, vendor_id=int(vendor_param))

        payee_param = self.request.query_params.get("payee")
        if payee_param and str(payee_param).isdigit():
            payee_id = int(payee_param)
            queryset = queryset.filter(
                Q(is_credit=False, worker_id=payee_id)
                | Q(is_credit=True, credit_assigned_to_id=payee_id)
            )

        approved = self.request.query_params.get("approved")
        if approved is not None:
            if approved.lower() in ('true', '1', 'yes'):
                queryset = queryset.filter(Q(approved=True) | Q(
                    expense_type__approve_required=False))
            elif approved.lower() in ('false', '0', 'no'):
                queryset = queryset.filter(
                    approved=False, expense_type__approve_required=True)

        status_param = self.request.query_params.get("status")
        if status_param and status_param.upper() != 'ALL':
            status_lower = status_param.lower().strip()
            paid_q = Q(is_paid=True) | Q(
                claim__status='Paid') | Q(ledgers__status='Paid')
            if status_lower == 'approved':
                queryset = queryset.filter(
                    Q(approved=True) | Q(expense_type__approve_required=False)
                ).exclude(paid_q).distinct()
            elif status_lower in ('pending approval', 'pending', 'in review'):
                rework_or_rejected_without_pending = Expense.objects.filter(
                    approval_instances__status__in=['Rework', 'Rejected']
                ).exclude(
                    approval_instances__status='Pending'
                ).values_list('pk', flat=True)
                queryset = queryset.filter(
                    Q(approved=False) &
                    (Q(expense_type__isnull=True) | Q(
                        expense_type__approve_required=True))
                ).exclude(
                    pk__in=rework_or_rejected_without_pending
                ).exclude(paid_q).distinct()
            elif status_lower == 'rejected':
                queryset = queryset.filter(
                    approved=False,
                    approval_instances__status='Rejected'
                ).exclude(approval_instances__status='Pending').exclude(paid_q).distinct()
            elif status_lower == 'rework':
                queryset = queryset.filter(
                    approved=False,
                    approval_instances__status='Rework'
                ).exclude(approval_instances__status='Pending').exclude(paid_q).distinct()
            elif status_lower == 'paid':
                queryset = queryset.filter(paid_q).distinct()

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        date_type = self.request.query_params.get("date_type")
        if date_type:
            date_type = date_type.lower().strip()

        if date_type:
            from apps.maintenance.models import Ticket

            ticket_qs = Ticket.objects.all()
            to_date_val = to_date
            if to_date_val and len(to_date_val) == 10:
                to_date_val = f"{to_date_val} 23:59:59"

            if from_date or to_date_val:
                if date_type in ('open', 'approved'):
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(approved_date__gte=from_date, approved_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Open', history__changed_date__gte=from_date,
                              history__changed_date__lte=to_date_val, history__changed_date__gt=F('created_date'))
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            Q(approved_date__gte=from_date) |
                            Q(history__status__status_name__iexact='Open',
                              history__changed_date__gte=from_date, history__changed_date__gt=F('created_date'))
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(approved_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Open',
                              history__changed_date__lte=to_date_val, history__changed_date__gt=F('created_date'))
                        )
                elif date_type in ('rejected', 'relected'):
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(rejected_date__gte=from_date, rejected_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Rejected',
                              history__changed_date__gte=from_date, history__changed_date__lte=to_date_val)
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            Q(rejected_date__gte=from_date) |
                            Q(history__status__status_name__iexact='Rejected',
                              history__changed_date__gte=from_date)
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(rejected_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Rejected',
                              history__changed_date__lte=to_date_val)
                        )
                elif date_type == 'blocked':
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='Blocked',
                            history__changed_date__gte=from_date,
                            history__changed_date__lte=to_date_val
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='Blocked',
                            history__changed_date__gte=from_date
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='Blocked',
                            history__changed_date__lte=to_date_val
                        )
                elif date_type in ('in_progress', 'in progress'):
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='In Progress',
                            history__changed_date__gte=from_date,
                            history__changed_date__lte=to_date_val
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='In Progress',
                            history__changed_date__gte=from_date
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            history__status__status_name__iexact='In Progress',
                            history__changed_date__lte=to_date_val
                        )
                elif date_type in ('location_approval', 'location approval', 'location_approved'):
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(location_approved_date__gte=from_date, location_approved_date__lte=to_date_val) |
                            Q(history__location_approved_date__gte=from_date,
                              history__location_approved_date__lte=to_date_val)
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            Q(location_approved_date__gte=from_date) |
                            Q(history__location_approved_date__gte=from_date)
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(location_approved_date__lte=to_date_val) |
                            Q(history__location_approved_date__lte=to_date_val)
                        )
                elif date_type in ('closed', 'completed'):
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(closed_date__gte=from_date, closed_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Completed', history__changed_date__gte=from_date, history__changed_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Closed',
                              history__changed_date__gte=from_date, history__changed_date__lte=to_date_val)
                        )
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            Q(closed_date__gte=from_date) |
                            Q(history__status__status_name__iexact='Completed', history__changed_date__gte=from_date) |
                            Q(history__status__status_name__iexact='Closed',
                              history__changed_date__gte=from_date)
                        )
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            Q(closed_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Completed', history__changed_date__lte=to_date_val) |
                            Q(history__status__status_name__iexact='Closed',
                              history__changed_date__lte=to_date_val)
                        )
                else:
                    # Default ticket date: created date (ticket.created_date)
                    if from_date and to_date_val:
                        ticket_qs = ticket_qs.filter(
                            created_date__gte=from_date, created_date__lte=to_date_val)
                    elif from_date:
                        ticket_qs = ticket_qs.filter(
                            created_date__gte=from_date)
                    elif to_date_val:
                        ticket_qs = ticket_qs.filter(
                            created_date__lte=to_date_val)
            else:
                # When from_date and to_date are not specified, filter by date_type stage/status
                if date_type in ('open', 'approved'):
                    ticket_qs = ticket_qs.filter(
                        Q(approved_date__isnull=False) | Q(
                            status__status_name__iexact='Open')
                    )
                elif date_type in ('rejected', 'relected'):
                    ticket_qs = ticket_qs.filter(
                        Q(rejected_date__isnull=False) | Q(
                            status__status_name__iexact='Rejected')
                    )
                elif date_type == 'blocked':
                    ticket_qs = ticket_qs.filter(
                        status__status_name__iexact='Blocked')
                elif date_type in ('in_progress', 'in progress'):
                    ticket_qs = ticket_qs.filter(
                        status__status_name__iexact='In Progress')
                elif date_type in ('location_approval', 'location approval', 'location_approved'):
                    ticket_qs = ticket_qs.filter(
                        Q(location_approved_date__isnull=False) | Q(
                            status__status_name__iexact='Location Approval')
                    )
                elif date_type in ('closed', 'completed'):
                    ticket_qs = ticket_qs.filter(
                        Q(closed_date__isnull=False) | Q(
                            status__status_name__in=['Closed', 'Completed'])
                    )

            queryset = queryset.filter(
                ticket_id__in=ticket_qs.values_list('ticket_id', flat=True))
        else:
            if from_date:
                queryset = queryset.filter(expense_date__gte=from_date)
            if to_date:
                queryset = queryset.filter(expense_date__lte=to_date)

        ledger_batch = self.request.query_params.get(
            "ledger_batch") or self.request.query_params.get("batch")
        if ledger_batch and ledger_batch.upper() != 'ALL':
            try:
                batch_obj = None
                if str(ledger_batch).isdigit():
                    batch_obj = LedgerBatch.objects.filter(
                        batch_id=int(ledger_batch)).first()
                if not batch_obj:
                    batch_obj = LedgerBatch.objects.filter(
                        batch_name__iexact=str(ledger_batch)).first()

                if batch_obj:
                    sub_dept_ids = list(batch_obj.sub_departments.values_list(
                        'sub_department_id', flat=True))
                    queryset = queryset.filter(
                        ticket__nature__sub_department_id__in=sub_dept_ids)
                else:
                    queryset = queryset.none()
            except Exception:
                pass

        search = self.request.query_params.get(
            "search") or self.request.query_params.get("q")
        if search:
            search = search.strip()
            q_search = (
                Q(expense_type__expense_name__icontains=search) |
                Q(worker__full_name__icontains=search) |
                Q(worker__username__icontains=search) |
                Q(worker__employee_no__icontains=search) |
                Q(worker__first_name__icontains=search) |
                Q(worker__last_name__icontains=search) |
                Q(added_by__full_name__icontains=search) |
                Q(added_by__username__icontains=search) |
                Q(credit_assigned_to__full_name__icontains=search) |
                Q(credit_assigned_to__username__icontains=search) |
                Q(credit_assigned_to__employee_no__icontains=search) |
                Q(ticket__allocations__worker__full_name__icontains=search) |
                Q(ticket__allocations__worker__username__icontains=search) |
                Q(remarks__icontains=search) |
                Q(ticket__work_order_no__icontains=search) |
                Q(ticket__title__icontains=search) |
                Q(responsible_store__store_name__icontains=search)
            )
            if search.isdigit():
                q_search |= Q(expense_id=int(search)) | Q(
                    ticket_id=int(search)) | Q(worker_id=int(search))
            try:
                amt_val = float(search)
                q_search |= Q(amount=amt_val)
            except ValueError:
                pass
            queryset = queryset.filter(q_search).distinct()

        worker = self.request.query_params.get("worker")
        if worker and str(worker).upper() != 'ALL':
            if str(worker).isdigit():
                queryset = queryset.filter(worker_id=int(worker))
            else:
                queryset = queryset.filter(
                    Q(worker__full_name__icontains=worker) |
                    Q(worker__username__icontains=worker) |
                    Q(worker__employee_no__icontains=worker)
                ).distinct()

        ordering = self.request.query_params.get("ordering")
        order_by_fields = []
        if ordering:
            ordering_tokens = [t.strip()
                               for t in ordering.split(",") if t.strip()]
            for token in ordering_tokens:
                desc = token.startswith('-')
                field_name = token.lstrip('-').lower()
                prefix = '-' if desc else ''
                if field_name in ('expense_id', 'id', 'exp'):
                    order_by_fields.append(f'{prefix}expense_id')
                elif field_name in ('category', 'expense_type'):
                    order_by_fields.append(
                        f'{prefix}expense_type__expense_name')
                elif field_name == 'remarks':
                    order_by_fields.append(f'{prefix}remarks')
                elif field_name == 'worker':
                    order_by_fields.append(f'{prefix}worker__full_name')
                    order_by_fields.append(f'{prefix}worker__username')
                elif field_name in ('ticket', 'linked_ticket'):
                    order_by_fields.append(f'{prefix}ticket__work_order_no')
                elif field_name in ('sub_department', 'sub_dept'):
                    order_by_fields.append(
                        f'{prefix}ticket__nature__sub_department__sub_department_name')
                elif field_name in ('expense_date', 'date'):
                    order_by_fields.append(f'{prefix}expense_date')
                elif field_name == 'amount':
                    order_by_fields.append(f'{prefix}amount')

        if not order_by_fields:
            order_by_fields = ['-expense_date', '-expense_id']
        elif '-expense_id' not in order_by_fields and 'expense_id' not in order_by_fields:
            order_by_fields.append('-expense_id')

        return queryset.select_related(
            'worker',
            'worker__role',
            'ticket',
            'ticket__store',
            'ticket__nature__sub_department__department',
            'ticket__department',
            'ticket__status',
            'expense_type',
            'expense_type__parent',
            'expense_type__department',
            'responsible_store',
            'added_by',
            'credit_assigned_to',
            'credit_assigned_to__role',
            'credit_marked_by',
            'credit_marked_by__role',
            'vendor',
            'claim'
        ).prefetch_related(
            'receipts',
            'ledgers',
            'ledgers__ledger_group',
            'claim__ledgers',
            'claim__ledgers__ledger_group',
            'approval_instances__step__assigned_role',
            'approval_instances__step__assigned_users',
            'approval_instances__action_by'
        ).order_by(*order_by_fields).distinct()

    def perform_create(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only.'})
        expense = serializer.save(added_by=user)

        if expense.expense_type and not expense.expense_type.approve_required:
            expense.approved = True
            expense.approved_by = user
            expense.save(update_fields=['approved', 'approved_by'])
        elif is_record_draft(expense):
            # Draft: the approval workflow starts when the ticket is approved.
            pass
        else:
            # Trigger single Expense approval workflow if an active Expense workflow exists
            wf = ApprovalWorkflow.objects.filter(
                entity_type='Expense', is_active=True).first()
            if wf:
                ApprovalService.start_workflow(
                    expense, user, ip_address=self.request.META.get('REMOTE_ADDR'))

    def perform_update(self, serializer):
        user = self.request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only.'})

        expense = serializer.instance
        if expense.is_claimed or expense.claim:
            # Bundled expense: editable while its bundle could be edited (see update_bundle rules).
            bundle = expense.claim
            if bundle is None:
                raise exceptions.PermissionDenied(
                    {'detail': 'This expense is marked as claimed but has no bundle. Remove the claim first.'})
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                BundleService.assert_bundle_expense_editable(bundle)
            except DjangoValidationError as e:
                raise exceptions.ValidationError(
                    {'detail': e.messages[0] if getattr(e, 'messages', None) else str(e)})

            new_worker = serializer.validated_data.get('worker')
            if new_worker is not None and new_worker.pk != expense.worker_id:
                raise exceptions.ValidationError(
                    {'detail': f'Expense #{expense.expense_id} is in Bundle {bundle.claim_id}, which belongs to its worker. Remove it from the bundle before changing the worker.'})

            old_amount = expense.amount
            updated_expense = serializer.save()
            # It was approved to get into the bundle: keep that approval
            if 'amount' in serializer.validated_data and updated_expense.amount != old_amount:
                BundleService.sync_after_expense_amount_change(
                    bundle, actor=user, ip_address=self.request.META.get('REMOTE_ADDR'),
                    expense_id=updated_expense.expense_id, old_amount=old_amount, new_amount=updated_expense.amount)
            create_audit_event('Expense', updated_expense.pk, 'BUNDLED_EXPENSE_EDITED', actor=user, payload={
                'bundle_id': bundle.claim_id,
                'fields': sorted(serializer.validated_data.keys()),
            }, ip_address=self.request.META.get('REMOTE_ADDR'))
            return

        was_approved = bool(expense.approved)

        is_admin_or_approver = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'finance', 'accountant', 'accounts', 'audit') or
            user.has_perm('finance.approve_expense') or
            user.has_perm('finance.change_expense')
        )

        updated_expense = serializer.save()

        # Handle approval state after update
        if was_approved and is_admin_or_approver:
            updated_expense.approved = True
            updated_expense.approved_by = user
            updated_expense.save(update_fields=['approved', 'approved_by'])
        elif updated_expense.expense_type and updated_expense.expense_type.approve_required:
            updated_expense.approved = False
            updated_expense.approved_by = None
            if hasattr(updated_expense, 'status'):
                updated_expense.status = 'In Review'
            updated_expense.save(update_fields=['approved', 'approved_by'] + (
                ['status'] if hasattr(updated_expense, 'status') else []))

            # Start/restart approval workflow so a fresh Pending instance is created at Step 1
            # (held back for drafts until their ticket is approved)
            wf = ApprovalWorkflow.objects.filter(
                entity_type='Expense', is_active=True).first()
            if wf and not is_record_draft(updated_expense):
                ApprovalService.start_workflow(
                    updated_expense, user, ip_address=self.request.META.get('REMOTE_ADDR'))

            create_audit_event('Expense', updated_expense.pk, 'EXPENSE_RESUBMITTED_AFTER_EDIT', actor=user, payload={
                               'comments': 'Resubmitted to approval after edit'}, ip_address=self.request.META.get('REMOTE_ADDR'))
        else:
            updated_expense.approved = True
            updated_expense.approved_by = user
            updated_expense.save(update_fields=['approved', 'approved_by'])

    @staticmethod
    def _refresh_expense_for_serialization(expense):
        expense.refresh_from_db()
        expense._prefetched_objects_cache = {}
        for attr in (
            '_cached_sorted_approval_instances',
            '_cached_serialized_approval_instances',
            '_cached_serialized_approval_instances_user',
            '_cached_status_display',
        ):
            if hasattr(expense, attr):
                delattr(expense, attr)
        return expense

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(
            instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        self._refresh_expense_for_serialization(instance)
        return Response(ExpenseSerializer(instance, context=self.get_serializer_context()).data)

    def partial_update(self, request, *args, **kwargs):
        kwargs['partial'] = True
        return self.update(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='submit')
    def submit_expense(self, request, pk=None):
        expense = self.get_object()
        user = request.user

        if expense.is_claimed or expense.claim:
            raise exceptions.ValidationError(
                {'detail': 'This expense is attached to a claim bundle and cannot be submitted individually.'})

        if expense.approved:
            raise exceptions.ValidationError(
                {'detail': 'This expense is already approved.'})

        if is_record_draft(expense):
            raise exceptions.ValidationError(
                {'detail': draft_block_message(expense)})

        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        expense_worker_id = getattr(expense.worker, 'pk', expense.worker_id)
        expense_added_by_id = getattr(
            expense.added_by, 'pk', expense.added_by_id)
        is_owner = user.pk in (expense_worker_id, expense_added_by_id)
        is_admin = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'finance', 'accountant', 'accounts') or
            user.has_perm('finance.change_expense') or
            user.has_perm('finance.add_expense')
        )
        if not (is_owner or is_admin):
            raise exceptions.PermissionDenied(
                {'detail': 'You do not have permission to submit this expense for approval.'})

        if expense.expense_type and not expense.expense_type.approve_required:
            expense.approved = True
            expense.approved_by = user
            expense.save(update_fields=['approved', 'approved_by'])
            create_audit_event('Expense', expense.pk, 'AUTO_APPROVED', actor=user, payload={
                               'reason': 'Expense type does not require approval'}, ip_address=request.META.get('REMOTE_ADDR'))
            self._refresh_expense_for_serialization(expense)
            return Response({'status': 'success', 'message': 'Expense does not require approval and was auto-approved.', 'expense': ExpenseSerializer(expense, context={'request': request}).data}, status=status.HTTP_200_OK)

        wf = ApprovalWorkflow.objects.filter(
            entity_type='Expense', is_active=True).first()
        if wf:
            ApprovalService.start_workflow(
                expense, user, ip_address=request.META.get('REMOTE_ADDR'))
        else:
            expense.approved = True
            expense.approved_by = user
            expense.save(update_fields=['approved', 'approved_by'])

        create_audit_event('Expense', expense.pk, 'EXPENSE_SUBMITTED_FOR_APPROVAL', actor=user, payload={
                           'comments': 'Submitted for approval'}, ip_address=request.META.get('REMOTE_ADDR'))

        self._refresh_expense_for_serialization(expense)
        return Response({'status': 'success', 'message': 'Expense submitted for approval.', 'expense': ExpenseSerializer(expense, context={'request': request}).data}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='action')
    def action_expense(self, request, pk=None):
        expense = self.get_object()
        # 'APPROVED', 'REJECTED', 'REWORK'
        action_name = request.data.get('action', 'APPROVED')
        comments = request.data.get('comments') or request.data.get('remarks')
        mark_as_credit = _parse_optional_bool(request.data.get('mark_as_credit'))
        credit_assigned_to = request.data.get('credit_assigned_to')
        vendor = request.data.get('vendor')
        user = request.user
        if action_name == 'APPROVED':
            _require_vendor_for_credit(mark_as_credit, vendor)
            if is_record_draft(expense):
                raise exceptions.ValidationError(
                    {'detail': draft_block_message(expense)})

        pending_instance = expense.approval_instances.filter(
            status='Pending').order_by('created_at').first()
        if pending_instance:
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                instance = ApprovalService.action_step(
                    instance_id=pending_instance.instance_id,
                    actor=user,
                    action=action_name,
                    comments=comments,
                    mark_as_credit=mark_as_credit,
                    credit_assigned_to=credit_assigned_to,
                    ip_address=request.META.get('REMOTE_ADDR'),
                    vendor=vendor,
                )
                self._refresh_expense_for_serialization(expense)
                return Response({'status': 'success', 'approval': ApprovalInstanceSerializer(instance, context={'request': request}).data, 'expense': ExpenseSerializer(expense, context={'request': request}).data}, status=status.HTTP_200_OK)
            except DjangoValidationError as e:
                msg = e.messages[0] if hasattr(
                    e, 'messages') and e.messages else str(e)
                raise exceptions.ValidationError({'detail': msg})

        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        is_admin = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'finance', 'accountant', 'accounts', 'audit') or
            user.has_perm('finance.approve_expense') or
            user.has_perm('finance.approve_expense', expense)
        )
        if not is_admin:
            raise exceptions.PermissionDenied(
                {'detail': 'You do not have permission to approve this expense.'})

        if action_name == 'APPROVED':
            expense.approved = True
            expense.approved_by = user
            expense.save(update_fields=['approved', 'approved_by'])
            if mark_as_credit is not None:
                from django.core.exceptions import ValidationError as DjangoValidationError
                try:
                    apply_expense_credit_mark(
                        expense,
                        actor=user,
                        is_credit=mark_as_credit,
                        credit_assigned_to=credit_assigned_to,
                        ip_address=request.META.get('REMOTE_ADDR'),
                        create_audit=True,
                        vendor=vendor,
                    )
                except DjangoValidationError as e:
                    msg = e.messages[0] if hasattr(
                        e, 'messages') and e.messages else str(e)
                    raise exceptions.ValidationError({'detail': msg})
            # Update any rework instance to approved so approval records reflect completion
            rework_inst = expense.approval_instances.filter(
                status='Rework').order_by('-actioned_at', '-created_at').first()
            if rework_inst:
                rework_inst.status = 'Approved'
                rework_inst.comments = comments or 'Approved from Create Bundle modal'
                rework_inst.action_by = user
                rework_inst.actioned_at = timezone.now()
                rework_inst.save()
            create_audit_event('Expense', expense.pk, 'MANUALLY_APPROVED', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))
        elif action_name == 'REWORK':
            expense.approved = False
            expense.save(update_fields=['approved'])
            # Reset workflow to first step (Step 1) while preserving history
            expense.approval_instances.filter(status='Pending').delete()
            wf = ApprovalWorkflow.objects.filter(
                entity_type='Expense', is_active=True).first()
            if wf:
                ApprovalService.start_workflow(
                    expense, user, ip_address=request.META.get('REMOTE_ADDR'))
            create_audit_event('Expense', expense.pk, 'MANUALLY_REWORK', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))
        elif action_name == 'REJECTED':
            expense.approved = False
            expense.save(update_fields=['approved'])
            create_audit_event('Expense', expense.pk, 'MANUALLY_REJECTED', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))

        self._refresh_expense_for_serialization(expense)
        return Response({'status': 'success', 'expense': ExpenseSerializer(expense, context={'request': request}).data}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='mark-credit')
    def mark_credit(self, request, pk=None):
        expense = self.get_object()
        user = request.user
        raw_is_credit = request.data.get('is_credit', True)
        parsed_is_credit = _parse_optional_bool(raw_is_credit)
        if parsed_is_credit is None:
            parsed_is_credit = True
        credit_assigned_to = request.data.get('credit_assigned_to')
        vendor = request.data.get('vendor')
        _require_vendor_for_credit(parsed_is_credit, vendor)

        # Approved and pending-approval expenses can both be moved to Credit Bills.
        # Paid / bundled expenses are still rejected inside apply_expense_credit_mark.

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            apply_expense_credit_mark(
                expense,
                actor=user,
                is_credit=parsed_is_credit,
                credit_assigned_to=credit_assigned_to,
                ip_address=request.META.get('REMOTE_ADDR'),
                create_audit=True,
                vendor=vendor,
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

        self._refresh_expense_for_serialization(expense)
        assignee_name = (
            (expense.credit_assigned_to.full_name or expense.credit_assigned_to.username)
            if expense.credit_assigned_to else ''
        )
        vendor_label = f" for vendor {expense.vendor.vendor_name}" if expense.vendor_id else ''
        message = (
            f"Expense #{expense.expense_id} marked as Credit Bill{vendor_label} (Payable to {assignee_name} at Main Cash Office)."
            if parsed_is_credit
            else f"Expense #{expense.expense_id} unmarked from Credit Bill (Reverted to Worker expense)."
        )
        return Response(
            {
                'status': 'success',
                'message': message,
                'expense': ExpenseSerializer(expense, context={'request': request}).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['post'], url_path='bulk-approve')
    def bulk_approve_expenses(self, request):
        expense_ids = request.data.get('expense_ids', [])
        comments = request.data.get('comments', 'Bulk approved')
        mark_as_credit = _parse_optional_bool(request.data.get('mark_as_credit'))
        credit_assigned_to = request.data.get('credit_assigned_to')
        vendor = request.data.get('vendor')
        user = request.user
        _require_vendor_for_credit(mark_as_credit, vendor)

        if not expense_ids or not isinstance(expense_ids, list):
            raise exceptions.ValidationError(
                {'detail': 'expense_ids list is required.'})

        # Cap batch size to avoid long synchronous transactions and web gateway (NGINX/Gunicorn) timeouts
        if len(expense_ids) > 100:
            raise exceptions.ValidationError(
                {'detail': 'Maximum 100 expenses can be bulk-approved in a single request to prevent server timeout. Please chunk requests.'})

        success_count = 0
        errors = []

        from django.core.exceptions import ValidationError as DjangoValidationError

        # Prefetch expenses and their active pending instances in a single query
        expenses_qs = Expense.objects.filter(pk__in=expense_ids).select_related(
            'ticket__status').prefetch_related(
            Prefetch(
                'approval_instances',
                queryset=ApprovalInstance.objects.filter(status='Pending').select_related(
                    'step', 'step__workflow').order_by('created_at'),
                to_attr='active_pending_instances'
            )
        )
        expenses_by_id = {exp.pk: exp for exp in expenses_qs}

        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        is_admin = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'finance', 'accountant', 'accounts', 'audit') or
            user.has_perm('finance.approve_expense')
        )

        for exp_id in expense_ids:
            try:
                try:
                    exp_id_int = int(exp_id)
                except (ValueError, TypeError):
                    errors.append(f"Invalid expense ID: {exp_id}")
                    continue

                expense = expenses_by_id.get(exp_id_int)
                if not expense:
                    errors.append(f"Expense #{exp_id} not found.")
                    continue

                if expense.approved:
                    continue

                if is_record_draft(expense):
                    errors.append(draft_block_message(expense))
                    continue

                # Check if there is an active pending approval instance
                pending_instances = getattr(
                    expense, 'active_pending_instances', [])
                pending_instance = pending_instances[0] if pending_instances else None

                if pending_instance:
                    ApprovalService.action_step(
                        instance_id=pending_instance.instance_id,
                        actor=user,
                        action='APPROVED',
                        comments=comments,
                        mark_as_credit=mark_as_credit,
                        credit_assigned_to=credit_assigned_to,
                        ip_address=request.META.get('REMOTE_ADDR'),
                        vendor=vendor,
                    )
                    success_count += 1
                else:
                    # Direct approval if authorized
                    if not is_admin and not user.has_perm('finance.approve_expense') and not user.has_perm('finance.approve_expense', expense):
                        errors.append(
                            f"Expense #{exp_id}: You do not have permission to approve.")
                        continue
                    expense.approved = True
                    expense.approved_by = user
                    expense.save(update_fields=['approved', 'approved_by'])
                    if mark_as_credit is not None:
                        apply_expense_credit_mark(
                            expense,
                            actor=user,
                            is_credit=mark_as_credit,
                            credit_assigned_to=credit_assigned_to,
                            ip_address=request.META.get('REMOTE_ADDR'),
                            create_audit=True,
                            vendor=vendor,
                        )
                    rework_inst = expense.approval_instances.filter(
                        status='Rework').order_by('-actioned_at', '-created_at').first()
                    if rework_inst:
                        rework_inst.status = 'Approved'
                        rework_inst.comments = comments or 'Bulk approved from Create Bundle modal'
                        rework_inst.action_by = user
                        rework_inst.actioned_at = timezone.now()
                        rework_inst.save()
                    create_audit_event('Expense', expense.pk, 'MANUALLY_APPROVED', actor=user, payload={
                                       'comments': comments, 'bulk': True}, ip_address=request.META.get('REMOTE_ADDR'))
                    success_count += 1
            except DjangoValidationError as e:
                msg = e.messages[0] if hasattr(
                    e, 'messages') and e.messages else str(e)
                errors.append(f"Expense #{exp_id}: {msg}")
            except Exception as e:
                errors.append(f"Expense #{exp_id}: {str(e)}")

        return Response({
            'status': 'success',
            'approved_count': success_count,
            'errors': errors
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='location-report')
    def location_report(self, request):
        from decimal import Decimal
        from datetime import datetime
        from django.db.models import Sum, Count, F, Q, Value
        from django.db.models.functions import Coalesce

        params = request.query_params
        is_comparison = bool(params.get('period1_from')
                             and params.get('period2_from'))

        status_filter = params.get('status')
        store_filter = params.get('store')

        # Scope report by current user's department or explicit department filter
        user = request.user
        user_dept_ids = []
        if user and not user.is_anonymous:
            user_dept_ids = list(user.sub_departments.filter(
                department__isnull=False).values_list('department_id', flat=True).distinct())
            if not user_dept_ids and hasattr(user, 'department') and user.department:
                user_dept_ids = [user.department.pk]
            elif not user_dept_ids and hasattr(user, 'department_id') and user.department_id:
                user_dept_ids = [user.department_id]

        dept_param = params.get('department') or params.get('department_id')
        target_dept_ids = []
        if dept_param and str(dept_param).lower() != 'all':
            if str(dept_param).isdigit():
                target_dept_ids = [int(dept_param)]
            else:
                from apps.stores.models import Department
                dept_obj = Department.objects.filter(
                    department_name__iexact=str(dept_param).strip()).first()
                if dept_obj:
                    target_dept_ids = [dept_obj.department_id]
        elif user_dept_ids:
            target_dept_ids = user_dept_ids

        from apps.stores.models import Department
        dept_names = list(Department.objects.filter(department_id__in=target_dept_ids).values_list(
            'department_name', flat=True)) if target_dept_ids else []
        department_label = ', '.join(
            dept_names) if dept_names else 'All Departments'

        batch_qs = LedgerBatch.objects.all().prefetch_related('sub_departments__department')
        if target_dept_ids:
            batch_qs = batch_qs.filter(
                Q(sub_departments__department_id__in=target_dept_ids) |
                Q(sub_departments__isnull=True)
            ).distinct()
        all_active_batches = list(batch_qs)
        subdept_to_batch = {}
        batch_id_to_name = {}
        for b in all_active_batches:
            batch_id_to_name[b.batch_id] = b.batch_name
            for sd in b.sub_departments.all():
                subdept_to_batch[sd.sub_department_id] = b.batch_name

        available_batches = [
            {'batch_id': b.batch_id, 'batch_name': b.batch_name} for b in all_active_batches]

        def _fetch_period_data(from_date, to_date):
            if not from_date or not to_date:
                return None
            qs = exclude_drafts(Expense.objects.filter(
                expense_date__gte=from_date,
                expense_date__lte=to_date
            ))
            if target_dept_ids:
                qs = qs.filter(
                    Q(ticket__department_id__in=target_dept_ids) |
                    Q(worker__sub_departments__department_id__in=target_dept_ids) |
                    Q(expense_type__department_id__in=target_dept_ids)
                ).distinct()
            if status_filter and status_filter.lower() != 'all':
                if status_filter.lower() in ('approved', 'true', '1'):
                    qs = qs.filter(Q(approved=True) | Q(
                        expense_type__approve_required=False))
                elif status_filter.lower() == 'paid':
                    qs = qs.filter(Q(is_paid=True) | Q(claim__status='Paid'))

            if store_filter and store_filter.lower() != 'all':
                qs = qs.filter(
                    Q(responsible_store_id=store_filter) |
                    Q(ticket__store_id=store_filter) |
                    Q(responsible_store__store_name__icontains=store_filter) |
                    Q(ticket__store__store_name__icontains=store_filter)
                )

            store_type_filter = params.get('store_type')
            if store_type_filter and store_type_filter != 'all':
                qs = qs.filter(
                    Q(responsible_store__type=store_type_filter) |
                    Q(ticket__store__type=store_type_filter)
                )

            batch_filter = params.get('batch') or params.get('ledger_batch')
            if batch_filter and batch_filter.lower() != 'all':
                batch_obj = None
                if str(batch_filter).isdigit():
                    batch_obj = next(
                        (b for b in all_active_batches if b.batch_id == int(batch_filter)), None)
                if not batch_obj:
                    batch_obj = next((b for b in all_active_batches if b.batch_name.lower() == str(
                        batch_filter).lower()), None)

                if batch_obj:
                    matching_subdepts = list(batch_obj.sub_departments.values_list(
                        'sub_department_id', flat=True))
                    qs = qs.filter(
                        Q(ticket__nature__sub_department_id__in=matching_subdepts) |
                        Q(ticket__nature__sub_department__isnull=True,
                          ledgers__ledger_batch=batch_obj)
                    ).distinct()
                else:
                    qs = qs.none()

            qs = qs.annotate(
                location_name=Coalesce('responsible_store__store_name',
                                       'ticket__store__store_name', Value('General / Other')),
                loc_id=Coalesce('responsible_store__store_id',
                                'ticket__store__store_id', Value('general')),
                store_type=Coalesce('responsible_store__type',
                                    'ticket__store__type', Value('OTHER')),
                category_name=Coalesce(
                    'expense_type__parent__expense_name', 'expense_type__expense_name', Value('General')),
                subdept_id=F('ticket__nature__sub_department_id')
            )

            loc_map = {}
            batch_map = {}
            worker_map = {}
            worker_info_map = {}
            all_categories = set()
            category_totals = {}
            grand_total = Decimal('0.000')
            expense_rows = []

            for exp in qs.values(
                'loc_id', 'location_name', 'store_type', 'category_name', 'amount', 'subdept_id',
                'worker_id', 'worker__full_name', 'worker__username', 'worker__employee_no',
                'expense_id', 'expense_date', 'remarks', 'ticket_id', 'ticket__title',
                'expense_type__expense_name', 'approved', 'is_paid', 'vendor__vendor_name'
            ):
                lid = str(exp['loc_id'])
                lname = exp['location_name']
                st = exp['store_type'] or 'OTHER'
                cat = exp['category_name']
                amt = exp['amount'] or Decimal('0.000')
                sub_id = exp.get('subdept_id')
                b_name = subdept_to_batch.get(sub_id, 'General Maintenance')
                w_id = exp.get('worker_id') or 0
                w_name = (exp.get('worker__full_name') or '').strip() or (
                    exp.get('worker__username') or '').strip() or f'Worker {w_id}'
                w_emp = (exp.get('worker__employee_no') or '').strip()
                worker_info_map[w_id] = (w_name, w_emp)

                expense_rows.append({
                    'expense_id': exp['expense_id'],
                    'expense_date': str(exp['expense_date']) if exp['expense_date'] else '',
                    'store_id': lid,
                    'location_name': lname,
                    'store_type': st,
                    'batch_name': b_name,
                    'category_name': cat,
                    'expense_type_name': exp.get('expense_type__expense_name') or cat,
                    'worker_id': w_id,
                    'worker_name': w_name,
                    'employee_no': w_emp,
                    'ticket_id': exp.get('ticket_id'),
                    'ticket_title': exp.get('ticket__title') or '',
                    'vendor_name': exp.get('vendor__vendor_name') or '',
                    'remarks': exp.get('remarks') or '',
                    'approved': bool(exp.get('approved')),
                    'is_paid': bool(exp.get('is_paid')),
                    'amount': float(round(amt, 3)),
                })

                all_categories.add(cat)
                category_totals[cat] = category_totals.get(
                    cat, Decimal('0.000')) + amt
                grand_total += amt

                if lid not in loc_map:
                    loc_map[lid] = {
                        'store_id': lid,
                        'location_name': lname,
                        'store_type': st,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0
                    }

                loc_map[lid]['categories'][cat] = loc_map[lid]['categories'].get(
                    cat, Decimal('0.000')) + amt
                loc_map[lid]['total_amount'] += amt
                loc_map[lid]['expense_count'] += 1

                if b_name not in batch_map:
                    batch_map[b_name] = {
                        'batch_name': b_name,
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                        'categories': {},
                        'locations_map': {}
                    }
                b_entry = batch_map[b_name]
                b_entry['total_amount'] += amt
                b_entry['expense_count'] += 1
                b_entry['categories'][cat] = b_entry['categories'].get(
                    cat, Decimal('0.000')) + amt

                if lid not in b_entry['locations_map']:
                    b_entry['locations_map'][lid] = {
                        'store_id': lid,
                        'location_name': lname,
                        'store_type': st,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0
                    }
                b_entry['locations_map'][lid]['categories'][cat] = b_entry['locations_map'][lid]['categories'].get(
                    cat, Decimal('0.000')) + amt
                b_entry['locations_map'][lid]['total_amount'] += amt
                b_entry['locations_map'][lid]['expense_count'] += 1

                if w_id not in worker_map:
                    worker_map[w_id] = {
                        'worker_id': w_id,
                        'worker_name': w_name,
                        'employee_no': w_emp,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                        'locations_map': {},
                    }
                w_entry = worker_map[w_id]
                w_entry['categories'][cat] = w_entry['categories'].get(
                    cat, Decimal('0.000')) + amt
                w_entry['total_amount'] += amt
                w_entry['expense_count'] += 1
                if lid not in w_entry['locations_map']:
                    w_entry['locations_map'][lid] = {
                        'store_id': lid,
                        'location_name': lname,
                        'store_type': st,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                    }
                w_entry['locations_map'][lid]['categories'][cat] = w_entry['locations_map'][lid]['categories'].get(
                    cat, Decimal('0.000')) + amt
                w_entry['locations_map'][lid]['total_amount'] += amt
                w_entry['locations_map'][lid]['expense_count'] += 1

            # --- Working Hours Allocation & Labour Cost Calculation (Business Logic) ---
            # Rule:
            # 1. Minimum 10 working hours per employee per day.
            # 2. If an employee works at multiple stores on the same day:
            #    - If total daily hours < 10: increase total to 10 and distribute proportionally.
            #    - If total daily hours >= 10: retain actual total and distribute proportionally.
            # 3. Multiply allocated hours by worker's hourly rate from finance.EmployeeRate
            #    (with fallback to WorkLog.hourly_rate).
            from apps.maintenance.models import WorkLog
            from apps.stores.models import Store
            from apps.finance.models import EmployeeRate
            from collections import defaultdict

            # Preload employee rates sorted by latest effective_from
            rates_by_worker = defaultdict(list)
            for r in EmployeeRate.objects.order_by('-effective_from', '-rate_id'):
                rates_by_worker[r.worker_id].append(r)

            def get_worker_rate(worker_id, log_date, fallback_rate=None):
                if worker_id in rates_by_worker:
                    for r in rates_by_worker[worker_id]:
                        if r.effective_from <= log_date and (r.effective_to is None or r.effective_to >= log_date):
                            return float(r.hourly_rate)
                    return float(rates_by_worker[worker_id][0].hourly_rate)
                if fallback_rate is not None and float(fallback_rate) > 0:
                    return float(fallback_rate)
                return 0.0

            work_logs_qs = exclude_drafts(WorkLog.objects.filter(
                work_date__gte=from_date,
                work_date__lte=to_date
            )).select_related('ticket__store', 'ticket__nature', 'worker').prefetch_related('stores')

            if target_dept_ids:
                work_logs_qs = work_logs_qs.filter(
                    Q(worker__sub_departments__department_id__in=target_dept_ids) |
                    Q(ticket__department_id__in=target_dept_ids)
                ).distinct()

            if store_filter and store_filter.lower() != 'all':
                work_logs_qs = work_logs_qs.filter(
                    Q(ticket__store_id=store_filter) |
                    Q(stores__store_id=store_filter) |
                    Q(ticket__store__store_name__icontains=store_filter) |
                    Q(stores__store_name__icontains=store_filter)
                )

            if store_type_filter and store_type_filter != 'all':
                work_logs_qs = work_logs_qs.filter(
                    Q(ticket__store__type=store_type_filter) |
                    Q(stores__type=store_type_filter)
                )

            if batch_filter and batch_filter.lower() != 'all' and batch_obj:
                matching_subdepts = list(batch_obj.sub_departments.values_list(
                    'sub_department_id', flat=True))
                work_logs_qs = work_logs_qs.filter(
                    ticket__nature__sub_department_id__in=matching_subdepts
                )

            daily_worker_batch_stores = defaultdict(lambda: defaultdict(float))
            worker_date_rates = {}
            store_batch_map = {}

            for log in work_logs_qs:
                hrs = float(log.hours or 0)
                if hrs <= 0:
                    continue

                target_stores = []
                if log.ticket and log.ticket.store_id:
                    target_stores.append(str(log.ticket.store_id))
                elif log.stores.exists():
                    target_stores.extend([str(s.store_id)
                                         for s in log.stores.all()])
                else:
                    target_stores.append('general')

                split_hrs = hrs / len(target_stores)
                w_id = log.worker_id or 0
                d_str = str(log.work_date)
                if w_id not in worker_info_map and log.worker:
                    wl_name = (getattr(log.worker, 'full_name', '') or '').strip() or (
                        getattr(log.worker, 'username', '') or '').strip() or f'Worker {w_id}'
                    wl_emp = (getattr(log.worker, 'employee_no', '')
                              or '').strip()
                    worker_info_map[w_id] = (wl_name, wl_emp)

                sub_id = log.ticket.nature.sub_department_id if log.ticket and log.ticket.nature else None
                b_name = subdept_to_batch.get(sub_id, 'General Maintenance')

                for st_id in target_stores:
                    daily_worker_batch_stores[(w_id, d_str)][(
                        b_name, st_id)] += split_hrs
                    if st_id not in store_batch_map:
                        store_batch_map[st_id] = b_name

                if (w_id, d_str) not in worker_date_rates:
                    worker_date_rates[(w_id, d_str)] = get_worker_rate(
                        w_id, log.work_date, log.hourly_rate)

            store_allocated_hours = defaultdict(float)
            store_actual_hours = defaultdict(float)
            store_allocated_labour = defaultdict(float)
            store_actual_labour = defaultdict(float)

            batch_store_allocated_hours = defaultdict(float)
            batch_store_actual_hours = defaultdict(float)
            batch_store_allocated_labour = defaultdict(float)
            batch_store_actual_labour = defaultdict(float)

            worker_allocated_hours = defaultdict(float)
            worker_actual_hours = defaultdict(float)
            worker_allocated_labour = defaultdict(float)
            worker_store_allocated_hours = defaultdict(float)
            worker_store_actual_hours = defaultdict(float)
            worker_store_allocated_labour = defaultdict(float)

            def _round_half(val):
                return float(int(val * 2 + 0.5) / 2.0) if val > 0 else 0.0

            def _distribute_day_hours(raw_alloc_map, target_total):
                rounded_map = {k: _round_half(v)
                               for k, v in raw_alloc_map.items()}
                diff = round(target_total - sum(rounded_map.values()), 1)
                if diff != 0 and rounded_map:
                    max_k = max(raw_alloc_map.keys(),
                                key=lambda k: raw_alloc_map[k])
                    rounded_map[max_k] = max(0.0, rounded_map[max_k] + diff)
                return rounded_map

            for (w_id, d_str), bst_map in daily_worker_batch_stores.items():
                day_total = sum(bst_map.values())
                if day_total <= 0:
                    continue

                target_total = 10.0 if day_total < 10.0 else _round_half(
                    day_total)
                multiplier = (target_total / day_total)
                rate = worker_date_rates.get((w_id, d_str), 0.0)

                raw_alloc = {k: v * multiplier for k, v in bst_map.items()}
                alloc_map = _distribute_day_hours(raw_alloc, target_total)

                for (b_name, st_id), alloc_hrs in alloc_map.items():
                    act_hrs = bst_map[(b_name, st_id)]
                    alloc_labour = alloc_hrs * rate
                    act_labour = act_hrs * rate

                    store_actual_hours[st_id] += act_hrs
                    store_allocated_hours[st_id] += alloc_hrs
                    store_actual_labour[st_id] += act_labour
                    store_allocated_labour[st_id] += alloc_labour

                    batch_store_actual_hours[(b_name, st_id)] += act_hrs
                    batch_store_allocated_hours[(b_name, st_id)] += alloc_hrs
                    batch_store_actual_labour[(b_name, st_id)] += act_labour
                    batch_store_allocated_labour[(
                        b_name, st_id)] += alloc_labour

                    worker_actual_hours[w_id] += act_hrs
                    worker_allocated_hours[w_id] += alloc_hrs
                    worker_allocated_labour[w_id] += alloc_labour
                    worker_store_actual_hours[(w_id, st_id)] += act_hrs
                    worker_store_allocated_hours[(w_id, st_id)] += alloc_hrs
                    worker_store_allocated_labour[(
                        w_id, st_id)] += alloc_labour

            # Ensure all stores with allocated hours/labour are included in loc_map and batch_map
            all_work_store_ids = set(store_allocated_hours.keys())
            missing_store_ids = [
                sid for sid in all_work_store_ids if sid not in loc_map and sid != 'general']
            store_objs_by_id = {}
            if missing_store_ids:
                store_objs_by_id = {str(s.store_id): s for s in Store.objects.filter(
                    store_id__in=missing_store_ids)}
                for sid in missing_store_ids:
                    st_obj = store_objs_by_id.get(sid)
                    st_name = st_obj.store_name if st_obj else f'Store {sid}'
                    st_type = (st_obj.type if st_obj else 'OTHER') or 'OTHER'
                    loc_map[sid] = {
                        'store_id': sid,
                        'location_name': st_name,
                        'store_type': st_type,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                    }

            if 'general' in store_allocated_hours and 'general' not in loc_map:
                loc_map['general'] = {
                    'store_id': 'general',
                    'location_name': 'General / Other',
                    'store_type': 'OTHER',
                    'categories': {},
                    'total_amount': Decimal('0.000'),
                    'expense_count': 0,
                }

            # Also ensure batch_map contains locations that had worklogs in that batch
            for (b_name, st_id) in batch_store_allocated_hours.keys():
                if b_name not in batch_map:
                    batch_map[b_name] = {
                        'batch_name': b_name,
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                        'categories': {},
                        'locations_map': {}
                    }
                if st_id not in batch_map[b_name]['locations_map']:
                    loc_info = loc_map.get(st_id)
                    st_name = loc_info['location_name'] if loc_info else f'Store {st_id}'
                    st_type = loc_info['store_type'] if loc_info else 'OTHER'
                    batch_map[b_name]['locations_map'][st_id] = {
                        'store_id': st_id,
                        'location_name': st_name,
                        'store_type': st_type,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                    }

            # Assign allocated_hours, actual_hours, voucher_amount, labour_amount, total_amount to each location in loc_map
            for sid, loc_item in loc_map.items():
                sid_str = str(sid)
                loc_item['allocated_hours'] = _round_half(
                    store_allocated_hours.get(sid_str, 0.0))
                loc_item['actual_hours'] = _round_half(
                    store_actual_hours.get(sid_str, 0.0))
                v_amt = loc_item['total_amount']
                loc_labour = float(
                    round(store_allocated_labour.get(sid_str, 0.0), 3))
                loc_item['voucher_amount'] = float(round(v_amt, 3))
                loc_item['labour_amount'] = loc_labour
                loc_item['total_amount'] = float(
                    round(v_amt + Decimal(str(loc_labour)), 3))

            sorted_categories = sorted(list(all_categories))
            locations_list = sorted(
                list(loc_map.values()), key=lambda x: x['location_name'])

            for loc in locations_list:
                for c in sorted_categories:
                    loc['categories'][c] = float(
                        round(loc['categories'].get(c, Decimal('0.000')), 3))

            formatted_cat_totals = {c: float(round(category_totals.get(
                c, Decimal('0.000')), 3)) for c in sorted_categories}

            STORE_TYPE_LABELS = {
                'SUPER_MARKET': 'Super Market',
                'HYPER_MARKET': 'Hyper Market',
                'WAREHOUSE': 'Warehouse',
                'FRESH': 'Fresh',
                'COSTO': 'Costo',
                'CAMP': 'Camp',
                'KITCHEN': 'Kitchen',
                'ROASTERY': 'Roastery',
                'FINE DINE': 'Fine Dine',
                'OTHER': 'Other / General'
            }
            type_map = {}
            for loc in locations_list:
                st = loc.get('store_type') or 'OTHER'
                if st not in type_map:
                    type_map[st] = {
                        'store_type': st,
                        'store_type_label': STORE_TYPE_LABELS.get(st, st.replace('_', ' ').title()),
                        'locations_count': 0,
                        'total_amount': 0.0,
                        'voucher_amount': 0.0,
                        'labour_amount': 0.0,
                        'allocated_hours': 0.0,
                        'actual_hours': 0.0,
                        'categories': {c: 0.0 for c in sorted_categories}
                    }
                type_map[st]['locations_count'] += 1
                type_map[st]['total_amount'] = float(
                    round(type_map[st]['total_amount'] + loc['total_amount'], 3))
                type_map[st]['voucher_amount'] = float(
                    round(type_map[st]['voucher_amount'] + loc.get('voucher_amount', 0.0), 3))
                type_map[st]['labour_amount'] = float(
                    round(type_map[st]['labour_amount'] + loc.get('labour_amount', 0.0), 3))
                type_map[st]['allocated_hours'] = float(
                    round(type_map[st]['allocated_hours'] + loc.get('allocated_hours', 0.0), 2))
                type_map[st]['actual_hours'] = float(
                    round(type_map[st]['actual_hours'] + loc.get('actual_hours', 0.0), 2))
                for c in sorted_categories:
                    type_map[st]['categories'][c] = float(
                        round(type_map[st]['categories'][c] + loc['categories'].get(c, 0.0), 3))

            store_types_summary = sorted(
                list(type_map.values()), key=lambda x: -x['total_amount'])

            # Compile Ledger Batches summary and locations
            batches_list = []
            for b_name, b_entry in sorted(batch_map.items(), key=lambda item: -item[1]['total_amount']):
                b_locs = sorted(
                    list(b_entry['locations_map'].values()), key=lambda x: x['location_name'])
                batch_alloc_hours = 0.0
                batch_act_hours = 0.0
                batch_voucher_amount = 0.0
                batch_labour_amount = 0.0
                batch_total_amount = 0.0

                for bloc in b_locs:
                    bloc_id = str(bloc['store_id'])
                    bloc_v_amt = bloc['total_amount']
                    bloc_labour = float(
                        round(batch_store_allocated_labour.get((b_name, bloc_id), 0.0), 3))
                    bloc['voucher_amount'] = float(round(bloc_v_amt, 3))
                    bloc['labour_amount'] = bloc_labour
                    bloc['total_amount'] = float(
                        round(bloc_v_amt + Decimal(str(bloc_labour)), 3))
                    bloc['allocated_hours'] = _round_half(
                        batch_store_allocated_hours.get((b_name, bloc_id), 0.0))
                    bloc['actual_hours'] = _round_half(
                        batch_store_actual_hours.get((b_name, bloc_id), 0.0))

                    batch_alloc_hours += bloc['allocated_hours']
                    batch_act_hours += bloc['actual_hours']
                    batch_voucher_amount += bloc['voucher_amount']
                    batch_labour_amount += bloc['labour_amount']
                    batch_total_amount += bloc['total_amount']

                    for c in sorted_categories:
                        bloc['categories'][c] = float(
                            round(bloc['categories'].get(c, Decimal('0.000')), 3))

                b_cat_totals = {c: float(round(b_entry['categories'].get(
                    c, Decimal('0.000')), 3)) for c in sorted_categories}
                batches_list.append({
                    'batch_name': b_name,
                    'total_amount': float(round(batch_total_amount, 3)),
                    'voucher_amount': float(round(batch_voucher_amount, 3)),
                    'labour_amount': float(round(batch_labour_amount, 3)),
                    'expense_count': b_entry['expense_count'],
                    'locations_count': len(b_locs),
                    'allocated_hours': float(round(batch_alloc_hours, 1)),
                    'actual_hours': float(round(batch_act_hours, 1)),
                    'categories': b_cat_totals,
                    'locations': b_locs
                })

            # Ensure worker_map contains workers and stores from worklogs
            for (w_id, st_id) in worker_store_allocated_hours.keys():
                if w_id not in worker_map:
                    w_name, w_emp = worker_info_map.get(
                        w_id, (f'Worker {w_id}', ''))
                    worker_map[w_id] = {
                        'worker_id': w_id,
                        'worker_name': w_name,
                        'employee_no': w_emp,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                        'locations_map': {},
                    }
                if st_id not in worker_map[w_id]['locations_map']:
                    loc_info = loc_map.get(st_id)
                    st_name = loc_info['location_name'] if loc_info else f'Store {st_id}'
                    st_type = loc_info['store_type'] if loc_info else 'OTHER'
                    worker_map[w_id]['locations_map'][st_id] = {
                        'store_id': st_id,
                        'location_name': st_name,
                        'store_type': st_type,
                        'categories': {},
                        'total_amount': Decimal('0.000'),
                        'expense_count': 0,
                    }

            workers_list = []
            for w_id, w_entry in worker_map.items():
                w_locs = sorted(
                    list(w_entry['locations_map'].values()), key=lambda x: x['location_name'])
                for wloc in w_locs:
                    wloc_id = str(wloc['store_id'])
                    wloc_v_amt = wloc['total_amount']
                    wloc_labour = float(
                        round(worker_store_allocated_labour.get((w_id, wloc_id), 0.0), 3))
                    wloc['voucher_amount'] = float(round(wloc_v_amt, 3))
                    wloc['labour_amount'] = wloc_labour
                    wloc['total_amount'] = float(
                        round(wloc_v_amt + Decimal(str(wloc_labour)), 3))
                    wloc['allocated_hours'] = _round_half(
                        worker_store_allocated_hours.get((w_id, wloc_id), 0.0))
                    wloc['actual_hours'] = _round_half(
                        worker_store_actual_hours.get((w_id, wloc_id), 0.0))
                    for c in sorted_categories:
                        wloc['categories'][c] = float(
                            round(wloc['categories'].get(c, Decimal('0.000')), 3))

                w_v_amt = w_entry['total_amount']
                w_labour = float(
                    round(worker_allocated_labour.get(w_id, 0.0), 3))
                w_cats = {c: float(round(w_entry['categories'].get(
                    c, Decimal('0.000')), 3)) for c in sorted_categories}
                workers_list.append({
                    'worker_id': w_id,
                    'worker_name': w_entry['worker_name'],
                    'employee_no': w_entry['employee_no'],
                    'total_amount': float(round(w_v_amt + Decimal(str(w_labour)), 3)),
                    'voucher_amount': float(round(w_v_amt, 3)),
                    'labour_amount': w_labour,
                    'expense_count': w_entry['expense_count'],
                    'locations_count': len(w_locs),
                    'allocated_hours': _round_half(worker_allocated_hours.get(w_id, 0.0)),
                    'actual_hours': _round_half(worker_actual_hours.get(w_id, 0.0)),
                    'categories': w_cats,
                    'locations': w_locs,
                })
            workers_list.sort(key=lambda x: x['worker_name'].lower())

            try:
                dt1 = datetime.strptime(from_date, "%Y-%m-%d")
                dt2 = datetime.strptime(to_date, "%Y-%m-%d")
                if dt1.month == dt2.month and dt1.year == dt2.year:
                    month_label = dt1.strftime("%B %Y")
                else:
                    month_label = f"{dt1.strftime('%b %Y')} - {dt2.strftime('%b %Y')}"
            except Exception:
                month_label = f"{from_date} to {to_date}"

            total_voucher_sum = sum(l.get('voucher_amount', 0.0)
                                    for l in locations_list)
            total_labour_sum = sum(l.get('labour_amount', 0.0)
                                   for l in locations_list)
            total_grand = float(
                round(Decimal(str(total_voucher_sum)) + Decimal(str(total_labour_sum)), 3))

            return {
                'from_date': from_date,
                'to_date': to_date,
                'month_label': month_label,
                'department_name': department_label,
                'locations': locations_list,
                'store_types_summary': store_types_summary,
                'ledger_batches_summary': batches_list,
                'workers_summary': workers_list,
                'expenses': sorted(expense_rows, key=lambda x: (x['location_name'], x['expense_date'], x['expense_id'])),
                'categories': sorted_categories,
                'category_totals': formatted_cat_totals,
                'voucher_grand_total': float(round(total_voucher_sum, 3)),
                'labour_grand_total': float(round(total_labour_sum, 3)),
                'grand_total': total_grand,
                'total_allocated_hours': float(round(sum(l.get('allocated_hours', 0.0) for l in locations_list), 1)),
                'total_actual_hours': float(round(sum(l.get('actual_hours', 0.0) for l in locations_list), 1)),
                'total_locations_count': len(locations_list),
                'total_expenses_count': qs.count()
            }

        if is_comparison:
            p1_from = params.get('period1_from')
            p1_to = params.get('period1_to')
            p2_from = params.get('period2_from')
            p2_to = params.get('period2_to')

            p1 = _fetch_period_data(p1_from, p1_to)
            p2 = _fetch_period_data(p2_from, p2_to)

            if not p1 or not p2:
                return Response({'detail': 'Invalid period date parameters provided.'}, status=status.HTTP_400_BAD_REQUEST)

            all_loc_ids = set([l['store_id'] for l in p1['locations']] +
                              [l['store_id'] for l in p2['locations']])
            p1_dict = {l['store_id']: l for l in p1['locations']}
            p2_dict = {l['store_id']: l for l in p2['locations']}

            all_cats = sorted(list(set(p1['categories'] + p2['categories'])))

            comparison_rows = []
            for lid in sorted(all_loc_ids, key=lambda x: (p2_dict.get(x) or p1_dict.get(x) or {}).get('location_name', '')):
                loc_name = (p1_dict.get(lid) or p2_dict.get(lid) or {}).get(
                    'location_name', 'Unknown Location')
                l1 = p1_dict.get(lid) or {
                    'location_name': loc_name, 'total_amount': 0.0, 'categories': {}}
                l2 = p2_dict.get(lid) or {
                    'location_name': loc_name, 'total_amount': 0.0, 'categories': {}}

                amt1 = l1['total_amount']
                amt2 = l2['total_amount']
                variance = round(amt2 - amt1, 3)
                pct = round(((amt2 - amt1) / amt1 * 100),
                            2) if amt1 > 0 else (100.0 if amt2 > 0 else 0.0)

                cat_breakdown = []
                for c in all_cats:
                    c1 = l1['categories'].get(c, 0.0)
                    c2 = l2['categories'].get(c, 0.0)
                    c_var = round(c2 - c1, 3)
                    c_pct = round(((c2 - c1) / c1 * 100),
                                  2) if c1 > 0 else (100.0 if c2 > 0 else 0.0)
                    cat_breakdown.append({
                        'category_name': c,
                        'period1_amount': c1,
                        'period2_amount': c2,
                        'variance': c_var,
                        'percent_change': c_pct
                    })

                st = l1.get('store_type') or l2.get('store_type') or 'OTHER'
                l1_alloc = l1.get('allocated_hours', 0.0)
                l2_alloc = l2.get('allocated_hours', 0.0)
                l1_labour = l1.get('labour_amount', 0.0)
                l2_labour = l2.get('labour_amount', 0.0)
                l1_voucher = l1.get(
                    'voucher_amount', l1.get('total_amount', 0.0))
                l2_voucher = l2.get(
                    'voucher_amount', l2.get('total_amount', 0.0))
                comparison_rows.append({
                    'store_id': lid,
                    'location_name': l1['location_name'],
                    'store_type': st,
                    'period1_amount': amt1,
                    'period2_amount': amt2,
                    'variance': variance,
                    'percent_change': pct,
                    'period1_allocated_hours': l1_alloc,
                    'period2_allocated_hours': l2_alloc,
                    'hours_variance': float(round(l2_alloc - l1_alloc, 2)),
                    'period1_labour_amount': l1_labour,
                    'period2_labour_amount': l2_labour,
                    'labour_variance': float(round(l2_labour - l1_labour, 3)),
                    'period1_voucher_amount': l1_voucher,
                    'period2_voucher_amount': l2_voucher,
                    'categories': cat_breakdown
                })

            p1_grand = p1['grand_total']
            p2_grand = p2['grand_total']
            grand_var = round(p2_grand - p1_grand, 3)
            grand_pct = round(
                ((p2_grand - p1_grand) / p1_grand * 100), 2) if p1_grand > 0 else 0.0

            # Summary of Store Types Comparison
            p1_types = {t['store_type']: t for t in p1.get(
                'store_types_summary', [])}
            p2_types = {t['store_type']: t for t in p2.get(
                'store_types_summary', [])}
            all_types = sorted(
                list(set(list(p1_types.keys()) + list(p2_types.keys()))))
            comp_store_types = []
            for t in all_types:
                t1 = p1_types.get(t, {})
                t2 = p2_types.get(t, {})
                a1 = t1.get('total_amount', 0.0)
                a2 = t2.get('total_amount', 0.0)
                v = round(a2 - a1, 3)
                p = round(((a2 - a1) / a1 * 100),
                          2) if a1 > 0 else (100.0 if a2 > 0 else 0.0)
                lbl = t1.get('store_type_label') or t2.get(
                    'store_type_label') or t.replace('_', ' ').title()
                comp_store_types.append({
                    'store_type': t,
                    'store_type_label': lbl,
                    'period1_amount': a1,
                    'period2_amount': a2,
                    'variance': v,
                    'percent_change': p,
                    'period1_locations_count': t1.get('locations_count', 0),
                    'period2_locations_count': t2.get('locations_count', 0)
                })

            # Summary of Ledger Batches Comparison
            p1_batches = {b['batch_name']: b for b in p1.get(
                'ledger_batches_summary', [])}
            p2_batches = {b['batch_name']: b for b in p2.get(
                'ledger_batches_summary', [])}
            all_batches = sorted(
                list(set(list(p1_batches.keys()) + list(p2_batches.keys()))))
            comp_batches = []
            for bname in all_batches:
                b1 = p1_batches.get(bname, {})
                b2 = p2_batches.get(bname, {})
                ba1 = b1.get('total_amount', 0.0)
                ba2 = b2.get('total_amount', 0.0)
                bv = round(ba2 - ba1, 3)
                bp = round(((ba2 - ba1) / ba1 * 100),
                           2) if ba1 > 0 else (100.0 if ba2 > 0 else 0.0)

                # Locations under this batch
                p1_blocs = {l['store_id']: l for l in b1.get('locations', [])}
                p2_blocs = {l['store_id']: l for l in b2.get('locations', [])}
                b_loc_ids = set(list(p1_blocs.keys()) + list(p2_blocs.keys()))
                comp_blocs = []
                for lid in sorted(b_loc_ids, key=lambda x: (p2_blocs.get(x) or p1_blocs.get(x) or {}).get('location_name', '')):
                    loc_name = (p1_blocs.get(lid) or p2_blocs.get(
                        lid) or {}).get('location_name', 'Unknown')
                    bl1 = p1_blocs.get(lid) or {
                        'location_name': loc_name, 'total_amount': 0.0, 'categories': {}}
                    bl2 = p2_blocs.get(lid) or {
                        'location_name': loc_name, 'total_amount': 0.0, 'categories': {}}
                    bla1 = bl1['total_amount']
                    bla2 = bl2['total_amount']
                    bl_v = round(bla2 - bla1, 3)
                    bl_p = round(((bla2 - bla1) / bla1 * 100),
                                 2) if bla1 > 0 else (100.0 if bla2 > 0 else 0.0)

                    cat_breakdown = []
                    for c in all_cats:
                        c1 = bl1['categories'].get(c, 0.0)
                        c2 = bl2['categories'].get(c, 0.0)
                        c_var = round(c2 - c1, 3)
                        c_pct = round(((c2 - c1) / c1 * 100),
                                      2) if c1 > 0 else (100.0 if c2 > 0 else 0.0)
                        cat_breakdown.append({
                            'category_name': c,
                            'period1_amount': c1,
                            'period2_amount': c2,
                            'variance': c_var,
                            'percent_change': c_pct
                        })

                    st = bl1.get('store_type') or bl2.get(
                        'store_type') or 'OTHER'
                    bl1_alloc = bl1.get('allocated_hours', 0.0)
                    bl2_alloc = bl2.get('allocated_hours', 0.0)
                    bl1_labour = bl1.get('labour_amount', 0.0)
                    bl2_labour = bl2.get('labour_amount', 0.0)
                    bl1_voucher = bl1.get(
                        'voucher_amount', bl1.get('total_amount', 0.0))
                    bl2_voucher = bl2.get(
                        'voucher_amount', bl2.get('total_amount', 0.0))
                    comp_blocs.append({
                        'store_id': lid,
                        'location_name': loc_name,
                        'store_type': st,
                        'period1_amount': bla1,
                        'period2_amount': bla2,
                        'variance': bl_v,
                        'percent_change': bl_p,
                        'period1_allocated_hours': bl1_alloc,
                        'period2_allocated_hours': bl2_alloc,
                        'hours_variance': float(round(bl2_alloc - bl1_alloc, 2)),
                        'period1_labour_amount': bl1_labour,
                        'period2_labour_amount': bl2_labour,
                        'labour_variance': float(round(bl2_labour - bl1_labour, 3)),
                        'period1_voucher_amount': bl1_voucher,
                        'period2_voucher_amount': bl2_voucher,
                        'categories': cat_breakdown
                    })

                b1_alloc = b1.get('allocated_hours', 0.0)
                b2_alloc = b2.get('allocated_hours', 0.0)
                b1_labour = b1.get('labour_amount', 0.0)
                b2_labour = b2.get('labour_amount', 0.0)
                comp_batches.append({
                    'batch_name': bname,
                    'period1_amount': ba1,
                    'period2_amount': ba2,
                    'variance': bv,
                    'percent_change': bp,
                    'period1_locations_count': b1.get('locations_count', 0),
                    'period2_locations_count': b2.get('locations_count', 0),
                    'period1_allocated_hours': b1_alloc,
                    'period2_allocated_hours': b2_alloc,
                    'hours_variance': float(round(b2_alloc - b1_alloc, 2)),
                    'period1_labour_amount': b1_labour,
                    'period2_labour_amount': b2_labour,
                    'labour_variance': float(round(b2_labour - b1_labour, 3)),
                    'locations': comp_blocs
                })

            # Summary of Workers Comparison
            p1_workers = {w['worker_id']                          : w for w in p1.get('workers_summary', [])}
            p2_workers = {w['worker_id']                          : w for w in p2.get('workers_summary', [])}
            all_worker_ids = set(list(p1_workers.keys()) +
                                 list(p2_workers.keys()))
            comp_workers = []
            for wid in sorted(all_worker_ids, key=lambda x: (p2_workers.get(x) or p1_workers.get(x) or {}).get('worker_name', '').lower()):
                w1 = p1_workers.get(wid, {})
                w2 = p2_workers.get(wid, {})
                w_name = w1.get('worker_name') or w2.get(
                    'worker_name') or f'Worker {wid}'
                w_emp = w1.get('employee_no') or w2.get('employee_no') or ''
                wa1 = w1.get('total_amount', 0.0)
                wa2 = w2.get('total_amount', 0.0)
                wv = round(wa2 - wa1, 3)
                wp = round(((wa2 - wa1) / wa1 * 100),
                           2) if wa1 > 0 else (100.0 if wa2 > 0 else 0.0)

                w_cat_breakdown = []
                for c in all_cats:
                    c1 = w1.get('categories', {}).get(c, 0.0)
                    c2 = w2.get('categories', {}).get(c, 0.0)
                    c_var = round(c2 - c1, 3)
                    c_pct = round(((c2 - c1) / c1 * 100),
                                  2) if c1 > 0 else (100.0 if c2 > 0 else 0.0)
                    w_cat_breakdown.append({
                        'category_name': c,
                        'period1_amount': c1,
                        'period2_amount': c2,
                        'variance': c_var,
                        'percent_change': c_pct
                    })

                w1_alloc = w1.get('allocated_hours', 0.0)
                w2_alloc = w2.get('allocated_hours', 0.0)
                w1_labour = w1.get('labour_amount', 0.0)
                w2_labour = w2.get('labour_amount', 0.0)
                comp_workers.append({
                    'worker_id': wid,
                    'worker_name': w_name,
                    'employee_no': w_emp,
                    'period1_amount': wa1,
                    'period2_amount': wa2,
                    'variance': wv,
                    'percent_change': wp,
                    'period1_allocated_hours': w1_alloc,
                    'period2_allocated_hours': w2_alloc,
                    'hours_variance': float(round(w2_alloc - w1_alloc, 2)),
                    'period1_labour_amount': w1_labour,
                    'period2_labour_amount': w2_labour,
                    'labour_variance': float(round(w2_labour - w1_labour, 3)),
                    'period1_voucher_amount': w1.get('voucher_amount', 0.0),
                    'period2_voucher_amount': w2.get('voucher_amount', 0.0),
                    'period1_locations_count': w1.get('locations_count', 0),
                    'period2_locations_count': w2.get('locations_count', 0),
                    'categories': w_cat_breakdown
                })

            return Response({
                'is_comparison': True,
                'department_name': department_label,
                'available_batches': available_batches,
                'period1': {
                    'from_date': p1['from_date'],
                    'to_date': p1['to_date'],
                    'month_label': p1['month_label'],
                    'grand_total': p1_grand
                },
                'period2': {
                    'from_date': p2['from_date'],
                    'to_date': p2['to_date'],
                    'month_label': p2['month_label'],
                    'grand_total': p2_grand
                },
                'summary': {
                    'period1_grand_total': p1_grand,
                    'period2_grand_total': p2_grand,
                    'variance': grand_var,
                    'percent_change': grand_pct,
                    'period1_total_allocated_hours': p1.get('total_allocated_hours', 0.0),
                    'period2_total_allocated_hours': p2.get('total_allocated_hours', 0.0),
                    'hours_variance': float(round(p2.get('total_allocated_hours', 0.0) - p1.get('total_allocated_hours', 0.0), 2)),
                    'period1_total_labour_amount': p1.get('labour_grand_total', 0.0),
                    'period2_total_labour_amount': p2.get('labour_grand_total', 0.0),
                    'labour_variance': float(round(p2.get('labour_grand_total', 0.0) - p1.get('labour_grand_total', 0.0), 3)),
                    'period1_total_voucher_amount': p1.get('voucher_grand_total', 0.0),
                    'period2_total_voucher_amount': p2.get('voucher_grand_total', 0.0),
                },
                'store_types_summary': comp_store_types,
                'ledger_batches_summary': comp_batches,
                'workers_summary': comp_workers,
                'categories': all_cats,
                'category_totals': {
                    'period1': p1['category_totals'],
                    'period2': p2['category_totals']
                },
                'locations': comparison_rows
            }, status=status.HTTP_200_OK)

        # Single period report
        from_date = params.get('from_date') or params.get('date_from')
        to_date = params.get('to_date') or params.get('date_to')

        if not from_date or not to_date:
            import calendar
            today = datetime.now().date()
            from_date = today.replace(day=1).isoformat()
            _, last_day = calendar.monthrange(today.year, today.month)
            to_date = today.replace(day=last_day).isoformat()

        data = _fetch_period_data(from_date, to_date)
        return Response({
            'is_comparison': False,
            'department_name': department_label,
            'available_batches': available_batches,
            **data
        }, status=status.HTTP_200_OK)

    def perform_destroy(self, instance):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only.'})
        # if instance.approved:
        #     raise exceptions.PermissionDenied(
        #         {'detail': 'Approved expenses cannot be deleted.'})
        if instance.is_claimed:
            raise exceptions.PermissionDenied(
                {'detail': 'This expense has been claimed and cannot be deleted.'})
        instance.delete()


class WorkerClaimViewSet(viewsets.ModelViewSet):
    queryset = WorkerClaim.objects.all().order_by('-claim_id')
    serializer_class = WorkerClaimSerializer
    pagination_class = FinancePagination

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return WorkerClaimWriteSerializer
        return WorkerClaimSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['pay_settings'] = PaymentSettings.get_settings()
        return context

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return WorkerClaim.objects.none()

        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip()
                             for g in user.groups.values_list('name', flat=True)]

        is_management_or_admin = (
            role_name in (
                'management', 'management team', 'administrator', 'admin',
                'office administrator', 'finance', 'accountant', 'auditor'
            ) or any(g in user_groups_lower for g in ('management', 'administrator', 'admin', 'office administrator', 'finance', 'accountant'))
        )

        has_claim_perms = (
            user.has_perm('finance.approve_workerclaim') or
            user.has_perm('finance.view_workerclaim') or
            user.has_perm('finance.change_workerclaim') or
            user.has_perm('finance.create_bundle') or
            user.has_perm('finance.submit_bundle')
        )

        is_cash_officer_user = _is_cash_officer_capable(user)

        from apps.finance.models import ApprovalStep
        is_workflow_approver = ApprovalStep.objects.filter(
            workflow__entity_type='Bundle', workflow__is_active=True
        ).filter(
            Q(assigned_users=user) | (Q(assigned_role=user.role)
                                      if getattr(user, 'role', None) else Q())
        ).exists()

        is_non_cash_oversight = (
            user.is_superuser or getattr(
                user, 'is_staff', False) or is_management_or_admin
        )

        if not is_non_cash_oversight and not has_claim_perms and not is_workflow_approver and not is_cash_officer_user:
            q_filter = Q(worker=user) | Q(submitted_by=user)
            q_filter |= Q(approval_instances__step__assigned_users=user)
            if hasattr(user, 'role') and user.role:
                q_filter |= Q(
                    approval_instances__step__assigned_role=user.role)

            try:
                from guardian.shortcuts import get_objects_for_user
                claim_pks = get_objects_for_user(
                    user, 'finance.approve_workerclaim', accept_global_perms=False).values_list('pk', flat=True)
                if claim_pks:
                    q_filter |= Q(claim_id__in=claim_pks)
                claim_view_pks = get_objects_for_user(
                    user, 'finance.view_workerclaim', accept_global_perms=False).values_list('pk', flat=True)
                if claim_view_pks:
                    q_filter |= Q(claim_id__in=claim_view_pks)
            except Exception:
                pass

            queryset = queryset.filter(q_filter).distinct()
        elif not is_non_cash_oversight and is_cash_officer_user and (
            role_name in ('cash office', 'cash officer', 'cashier') or (
                not has_claim_perms and not is_workflow_approver)
        ):
            pay_settings = PaymentSettings.get_settings()
            is_scoped_co, is_main_co, user_store_ids = classify_cash_officer_scope(
                user, pay_settings=pay_settings
            )
            if is_scoped_co and not is_main_co:
                # Non-main Cash Officers see only Approved/Paid bundles allocated to their Cash Office / Officer
                queryset = queryset.filter(
                    status__in=['Approved', 'Paid']
                ).filter(
                    get_cash_officer_allocated_claim_q(user, user_store_ids)
                ).distinct()
            elif (
                is_scoped_co
                and is_main_co
                and pay_settings.cash_officer_visibility_mode == 'ONLY_ASSIGNED'
                and not getattr(pay_settings, 'allow_main_cash_office_override', True)
            ):
                q_co = get_cash_officer_allocated_claim_q(user, user_store_ids)
                q_co |= Q(assigned_cash_officer__isnull=True,
                          last_transferred_at__isnull=True)
                queryset = queryset.filter(q_co).distinct()

        # Parse search query and identify potential bundle ID search
        search = self.request.query_params.get(
            "search") or self.request.query_params.get("q")
        bundle_id = None
        if search:
            search_str = search.strip()
            exact_bundle_match = re.search(
                r'^(?:bundle|claim|b)?[\s\-_#]*(\d+)$', search_str, re.IGNORECASE)
            if exact_bundle_match:
                bundle_id = int(exact_bundle_match.group(1))
            else:
                prefix_match = re.search(
                    r'(?:bundle|claim|b)[\s\-_#]+(\d+)', search_str, re.IGNORECASE) or re.search(r'#(\d+)', search_str)
                if prefix_match:
                    bundle_id = int(prefix_match.group(1))
                elif re.search(r'\b\d+\b', search_str):
                    num_match = re.search(r'\b\d+\b', search_str)
                    if num_match:
                        bundle_id = int(num_match.group(0))

        ticket = self.request.query_params.get("ticket")
        if ticket:
            queryset = queryset.filter(ticket_id=ticket)

        status_param = self.request.query_params.get("status")
        if status_param and status_param.upper() != 'ALL':
            status_lower = status_param.lower().strip()
            if status_lower in ('in review', 'submitted', 'pending', 'pending approval'):
                status_q = Q(status__iexact='In Review') | Q(
                    status__iexact='Submitted')
            else:
                status_q = Q(status__iexact=status_param.strip())
            if bundle_id:
                queryset = queryset.filter(status_q | Q(claim_id=bundle_id))
            else:
                queryset = queryset.filter(status_q)

        ledger_filter = self.request.query_params.get("ledger_filter")
        if ledger_filter:
            if ledger_filter.upper() == 'IN_LEDGER':
                ledger_q = Q(ledgers__isnull=False)
            elif ledger_filter.upper() == 'NOT_IN_LEDGER':
                ledger_q = Q(ledgers__isnull=True)
            else:
                ledger_q = Q()
            if ledger_q:
                if bundle_id:
                    queryset = queryset.filter(
                        ledger_q | Q(claim_id=bundle_id)).distinct()
                else:
                    queryset = queryset.filter(ledger_q).distinct()

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            if bundle_id:
                queryset = queryset.filter(
                    Q(claim_date__date__gte=from_date) | Q(claim_id=bundle_id))
            else:
                queryset = queryset.filter(claim_date__date__gte=from_date)

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            if bundle_id:
                queryset = queryset.filter(
                    Q(claim_date__date__lte=to_date) | Q(claim_id=bundle_id))
            else:
                queryset = queryset.filter(claim_date__date__lte=to_date)

        if search:
            search_str = search.strip()
            q_search = Q()
            if bundle_id:
                q_search |= Q(claim_id=bundle_id)

            is_pure_bundle_query = bool(
                re.search(r'^(?:bundle|claim|b)?[\s\-_#]*\d+$', search_str, re.IGNORECASE))
            if not is_pure_bundle_query:
                q_search |= (
                    Q(worker__first_name__icontains=search_str) |
                    Q(worker__last_name__icontains=search_str) |
                    Q(worker__full_name__icontains=search_str) |
                    Q(worker__username__icontains=search_str) |
                    Q(worker__employee_no__icontains=search_str) |
                    Q(ticket__work_order_no__icontains=search_str) |
                    Q(remarks__icontains=search_str) |
                    Q(ledgers__ledger_group__group_name__icontains=search_str)
                )
            elif search_str.isdigit():
                q_search |= (
                    Q(ticket__work_order_no__icontains=search_str) |
                    Q(remarks__icontains=search_str) |
                    Q(worker__username__icontains=search_str) |
                    Q(worker__employee_no__icontains=search_str) |
                    Q(worker__full_name__icontains=search_str) |
                    Q(ledgers__ledger_group__group_name__icontains=search_str)
                )

            queryset = queryset.filter(q_search).distinct()

            if bundle_id:
                queryset = queryset.annotate(
                    search_priority=Case(
                        When(claim_id=bundle_id, then=Value(0)),
                        default=Value(1),
                        output_field=IntegerField()
                    )
                )

        worker_param = self.request.query_params.get("worker")
        if worker_param:
            queryset = queryset.filter(worker_id=worker_param)

        is_credit_bundle_param = _parse_optional_bool(
            self.request.query_params.get("is_credit_bundle")
        )
        if is_credit_bundle_param is not None:
            queryset = queryset.filter(is_credit_bundle=is_credit_bundle_param)

        credit_filter = self.request.query_params.get("credit_filter")
        if credit_filter and credit_filter.upper() != 'ALL':
            cf_upper = credit_filter.upper().strip()
            if cf_upper in ('CREDIT', 'CREDIT_BILLS', 'OFFICE_CREDIT'):
                queryset = queryset.filter(is_credit_bundle=True)
            elif cf_upper in ('WORKER', 'REGULAR', 'WORKER_EXPENSES'):
                queryset = queryset.filter(is_credit_bundle=False)

        ordering = self.request.query_params.get("ordering")
        if bundle_id:
            order_fields = ['search_priority'] + \
                ([ordering] if ordering else ['-claim_date', '-claim_id'])
        elif ordering:
            order_fields = [ordering]
        else:
            order_fields = ['-claim_date', '-claim_id']

        return queryset.select_related(
            'worker',
            'worker__role',
            'worker__preferred_collection_store',
            'worker__secondary_collection_store',
            'submitted_by',
            'submitted_by__role',
            'approved_by',
            'approved_by__role',
            'assigned_cash_office',
            'assigned_cash_office__area',
            'assigned_cash_officer',
            'assigned_cash_officer__role',
            'last_transferred_by',
            'last_transferred_by__role',
            'ticket',
            'ticket__store',
            'ticket__nature__sub_department__department',
            'ticket__department',
            'ticket__status'
        ).prefetch_related(
            'worker__sub_departments',
            'worker__preferred_collection_store__area',
            'worker__secondary_collection_store__area',
            'submitted_by__sub_departments',
            'approved_by__sub_departments',
            'ledgers__ledger_group',
            'payments',
            'payments__cash_office',
            'payments__paid_by',
            'payments__collected_by',
            'transfer_logs__from_cash_office',
            'transfer_logs__from_cash_officer',
            'transfer_logs__to_cash_office',
            'transfer_logs__to_cash_officer',
            'transfer_logs__transferred_by',
            'payment_otps__cash_office',
            'payment_otps__cash_officer',
            'payment_otps__collector',
            Prefetch(
                'expenses',
                queryset=Expense.objects.select_related(
                    'worker',
                    'worker__role',
                    'ticket',
                    'ticket__store',
                    'ticket__nature__sub_department__department',
                    'ticket__department',
                    'ticket__status',
                    'expense_type',
                    'expense_type__parent',
                    'expense_type__department',
                    'responsible_store',
                    'added_by',
                    'credit_assigned_to',
                    'credit_assigned_to__role',
                    'credit_marked_by',
                    'vendor',
                    'claim'
                ).prefetch_related(
                    'receipts',
                    'worker__sub_departments',
                    'ledgers',
                    'approval_instances__step__assigned_role',
                    'approval_instances__step__assigned_users',
                    'approval_instances__action_by'
                )

            ),
            'approval_instances__step__assigned_role',
            'approval_instances__step__assigned_users',
            'approval_instances__action_by'
        ).order_by(*order_fields)

    @action(detail=False, methods=['get'], url_path='unclaimed-workers')
    def unclaimed_workers(self, request):
        from django.db.models import Count, Sum, Value, DecimalField, Q
        from django.db.models.functions import Coalesce
        from decimal import Decimal
        from apps.accounts.models import CustomUser

        from_date = request.query_params.get(
            'from_date') or request.query_params.get('date_from')
        to_date = request.query_params.get(
            'to_date') or request.query_params.get('date_to')
        ledger_batch_id = request.query_params.get(
            'ledger_batch') or request.query_params.get('batch_id')
        search = (request.query_params.get('search')
                  or request.query_params.get('q') or '').strip()

        # Scope by the requesting user's department
        user = request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '')
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user and not user.is_anonymous else []
        is_management_or_admin = (
            role_name in (
                'management', 'management team', 'administrator', 'admin',
                'office administrator', 'finance', 'accountant', 'accounts', 'auditor'
            ) or any(g in user_groups_lower for g in ('management', 'administrator', 'admin', 'office administrator', 'finance', 'accountant', 'accounts'))
        )
        has_finance_perms = (
            user.has_perm('finance.approve_workerclaim') or
            user.has_perm('finance.view_workerclaim') or
            user.has_perm('finance.change_workerclaim') or
            user.has_perm('finance.create_bundle') or
            user.has_perm('finance.submit_bundle') or
            user.has_perm('finance.view_expense') or
            user.has_perm('finance.approve_expense')
        ) if user and not user.is_anonymous else False

        user_dept_ids = []
        if user and not user.is_anonymous:
            user_dept_ids = list(user.sub_departments.filter(
                department__isnull=False).values_list('department_id', flat=True).distinct())
            if not user_dept_ids and hasattr(user, 'department') and user.department:
                user_dept_ids = [user.department.pk]
            elif not user_dept_ids and hasattr(user, 'department_id') and user.department_id:
                user_dept_ids = [user.department_id]

        dept_param = request.query_params.get(
            'department') or request.query_params.get('department_id')

        # 1. Regular Worker Pool (is_credit=False): technician out-of-pocket expenses ONLY
        exp_qs = exclude_drafts(Expense.objects.filter(
            is_claimed=False, claim__isnull=True, is_credit=False
        ))
        if from_date:
            exp_qs = exp_qs.filter(expense_date__gte=from_date)
        if to_date:
            exp_qs = exp_qs.filter(expense_date__lte=to_date)

        if user_dept_ids:
            tech_ids_dept = list(CustomUser.objects.filter(
                sub_departments__department_id__in=user_dept_ids).values_list('pk', flat=True).distinct())
            exp_qs = exp_qs.filter(worker_id__in=tech_ids_dept)
        elif dept_param and str(dept_param).upper() != 'ALL':
            tech_ids_dept = list(CustomUser.objects.filter(
                sub_departments__department_id=dept_param).values_list('pk', flat=True).distinct())
            exp_qs = exp_qs.filter(worker_id__in=tech_ids_dept)
        elif user and not user.is_anonymous and not getattr(user, 'is_superuser', False) and not is_management_or_admin and not has_finance_perms:
            exp_qs = exp_qs.filter(worker=user)

        batch_sub_dept_ids = None
        if ledger_batch_id and str(ledger_batch_id).upper() != 'ALL':
            try:
                batch = LedgerBatch.objects.filter(
                    pk=int(ledger_batch_id)).first()
                if batch:
                    batch_sub_dept_ids = list(batch.sub_departments.values_list(
                        'sub_department_id', flat=True))
                    exp_qs = exp_qs.filter(
                        Q(ticket__nature__sub_department_id__in=batch_sub_dept_ids)
                        | Q(worker__sub_departments__sub_department_id__in=batch_sub_dept_ids)
                    ).distinct()
            except Exception:
                pass

        is_eligible_q = Q(approved=True) | Q(
            expense_type__approve_required=False)

        aggregated = list(
            exp_qs.values('worker_id').annotate(
                eligible_count=Count('expense_id', filter=is_eligible_q),
                eligible_total=Coalesce(Sum('amount', filter=is_eligible_q), Value(
                    Decimal('0.000'), output_field=DecimalField())),
                total_count=Count('expense_id'),
                total_amount=Coalesce(Sum('amount'), Value(
                    Decimal('0.000'), output_field=DecimalField()))
            )
        )
        agg_map = {item['worker_id']: item for item in aggregated}
        worker_ids_with_expenses = list(agg_map.keys())

        # Base query for all technicians (role contains technician/worker/office admin OR anyone who has regular expenses)
        tech_filter = Q(role__role_name__icontains='technician') | Q(
            role__role_name__icontains='worker') | Q(role__role_name__icontains='office admin')
        if worker_ids_with_expenses:
            tech_filter |= Q(pk__in=worker_ids_with_expenses)

        tech_users = CustomUser.objects.filter(
            tech_filter).select_related('role').prefetch_related('sub_departments')

        # Strictly restrict to requesting user's department
        if user_dept_ids:
            tech_users = tech_users.filter(
                sub_departments__department_id__in=user_dept_ids)
        elif dept_param and str(dept_param).upper() != 'ALL':
            tech_users = tech_users.filter(
                sub_departments__department_id=dept_param)
        elif user and not user.is_anonymous and not getattr(user, 'is_superuser', False) and not is_management_or_admin and not has_finance_perms:
            tech_users = tech_users.filter(pk=user.pk)

        tech_users = tech_users.distinct()

        if search:
            tech_users = tech_users.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(full_name__icontains=search) |
                Q(username__icontains=search) |
                Q(employee_no__icontains=search)
            )

        if batch_sub_dept_ids is not None:
            tech_users = tech_users.filter(
                sub_departments__sub_department_id__in=batch_sub_dept_ids)

        results = []
        for u in tech_users:
            w_id = u.pk
            agg_item = agg_map.get(w_id, {})
            prof_img = u.profile_image.name if u.profile_image else None
            if prof_img and not prof_img.startswith('http') and not prof_img.startswith('/'):
                prof_img = f"/media/{prof_img}"

            user_sub_depts = [
                {'sub_department_id': sd.sub_department_id,
                    'sub_department_name': sd.sub_department_name}
                for sd in u.sub_departments.all()
            ]

            results.append({
                'id': w_id,
                'user_id': w_id,
                'card_key': f"worker-{w_id}",
                'is_credit_payee': False,
                'role_name': u.role.role_name if getattr(u, 'role', None) else '',
                'name': u.full_name or u.username or f"Worker {w_id}",
                'username': u.username or '',
                'employee_no': u.employee_no or '',
                'profile_image': prof_img,
                'sub_departments': user_sub_depts,
                'unclaimed_count': agg_item.get('eligible_count', 0),
                'unclaimed_total': float(agg_item.get('eligible_total') or 0),
                'total_unclaimed_count': agg_item.get('total_count', 0),
                'total_unclaimed_amount': float(agg_item.get('total_amount') or 0),
            })

        # 2. Office Administrator Credit Bill Pool (is_credit=True, payable at Main Cash Office)
        credit_qs = exclude_drafts(Expense.objects.filter(
            is_claimed=False,
            claim__isnull=True,
            is_credit=True,
            credit_assigned_to__isnull=False,
        ))
        if from_date:
            credit_qs = credit_qs.filter(expense_date__gte=from_date)
        if to_date:
            credit_qs = credit_qs.filter(expense_date__lte=to_date)

        if user_dept_ids:
            credit_qs = credit_qs.filter(
                Q(ticket__department_id__in=user_dept_ids)
                | Q(ticket__nature__sub_department__department_id__in=user_dept_ids)
                | Q(expense_type__department_id__in=user_dept_ids)
                | Q(worker__sub_departments__department_id__in=user_dept_ids)
                | (Q(credit_assigned_to=user) if user and not user.is_anonymous else Q())
            ).distinct()
        elif dept_param and str(dept_param).upper() != 'ALL':
            credit_qs = credit_qs.filter(
                Q(ticket__department_id=dept_param)
                | Q(ticket__nature__sub_department__department_id=dept_param)
                | Q(expense_type__department_id=dept_param)
                | Q(worker__sub_departments__department_id=dept_param)
            ).distinct()
        elif user and not user.is_anonymous and not getattr(user, 'is_superuser', False) and not is_management_or_admin and not has_finance_perms:
            credit_qs = credit_qs.filter(credit_assigned_to=user)

        if batch_sub_dept_ids is not None:
            credit_qs = credit_qs.filter(
                ticket__nature__sub_department_id__in=batch_sub_dept_ids
            )

        credit_aggregated = list(
            credit_qs.values('credit_assigned_to_id').annotate(
                eligible_count=Count('expense_id', filter=is_eligible_q),
                eligible_total=Coalesce(Sum('amount', filter=is_eligible_q), Value(
                    Decimal('0.000'), output_field=DecimalField())),
                total_count=Count('expense_id'),
                total_amount=Coalesce(Sum('amount'), Value(
                    Decimal('0.000'), output_field=DecimalField()))
            )
        )
        credit_agg_map = {item['credit_assigned_to_id']: item for item in credit_aggregated if item['credit_assigned_to_id']}

        if credit_agg_map:
            # Map each credit payee to the sub_departments of their unclaimed credit tickets so Ledger Batch filtering works seamlessly
            credit_subdept_map = {}
            for row in credit_qs.values(
                'credit_assigned_to_id',
                'ticket__nature__sub_department_id',
                'ticket__nature__sub_department__sub_department_name',
            ).distinct():
                cid = row.get('credit_assigned_to_id')
                sd_id = row.get('ticket__nature__sub_department_id')
                sd_name = row.get('ticket__nature__sub_department__sub_department_name')
                if cid and sd_id:
                    credit_subdept_map.setdefault(cid, {})[sd_id] = sd_name or f"SubDept #{sd_id}"

            credit_users = CustomUser.objects.filter(
                pk__in=list(credit_agg_map.keys())
            ).select_related('role').prefetch_related('sub_departments')

            if search:
                credit_users = credit_users.filter(
                    Q(first_name__icontains=search) |
                    Q(last_name__icontains=search) |
                    Q(full_name__icontains=search) |
                    Q(username__icontains=search) |
                    Q(employee_no__icontains=search) |
                    Q(role__role_name__icontains=search)
                )

            for cu in credit_users:
                c_id = cu.pk
                c_agg = credit_agg_map.get(c_id, {})
                prof_img = cu.profile_image.name if cu.profile_image else None
                if prof_img and not prof_img.startswith('http') and not prof_img.startswith('/'):
                    prof_img = f"/media/{prof_img}"

                merged_subdepts = {
                    sd.sub_department_id: sd.sub_department_name
                    for sd in cu.sub_departments.all()
                }
                for sd_id, sd_name in credit_subdept_map.get(c_id, {}).items():
                    merged_subdepts[sd_id] = sd_name

                results.append({
                    'id': c_id,
                    'user_id': c_id,
                    'card_key': f"credit-{c_id}",
                    'is_credit_payee': True,
                    'role_name': cu.role.role_name if getattr(cu, 'role', None) else 'Office Administrator',
                    'name': cu.full_name or cu.username or f"Office Staff {c_id}",
                    'username': cu.username or '',
                    'employee_no': cu.employee_no or '',
                    'profile_image': prof_img,
                    'sub_departments': [
                        {'sub_department_id': sid, 'sub_department_name': sname}
                        for sid, sname in merged_subdepts.items()
                    ],
                    'unclaimed_count': c_agg.get('eligible_count', 0),
                    'unclaimed_total': float(c_agg.get('eligible_total') or 0),
                    'total_unclaimed_count': c_agg.get('total_count', 0),
                    'total_unclaimed_amount': float(c_agg.get('total_amount') or 0),
                })

        # Sort: payees with unclaimed eligible expenses first, then credit pools / alphabetical
        results.sort(key=lambda x: (
            -x['unclaimed_count'],
            -x.get('total_unclaimed_count', 0),
            0 if x.get('is_credit_payee') else 1,
            x['name'].lower()
        ))

        return Response(results, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='create-bundle')
    def create_bundle(self, request):
        worker_id = request.data.get('worker_id')
        expense_ids = request.data.get('expense_ids', [])
        period_from = request.data.get('period_from')
        period_to = request.data.get('period_to')
        remarks = request.data.get('remarks')

        from apps.accounts.models import CustomUser
        from django.core.exceptions import ValidationError as DjangoValidationError

        worker = CustomUser.objects.filter(
            pk=worker_id).first() if worker_id else None

        try:
            bundle = BundleService.create_bundle(
                worker=worker,
                expense_ids=expense_ids,
                period_from=period_from,
                period_to=period_to,
                remarks=remarks,
                created_by=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            # Fetch with select_related & prefetch_related for fast serialization
            optimized_bundle = self.get_queryset().filter(pk=bundle.pk).first() or bundle
            return Response(WorkerClaimSerializer(optimized_bundle, context={'request': request}).data, status=status.HTTP_201_CREATED)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post', 'put', 'patch'], url_path='update-bundle')
    def update_bundle(self, request, pk=None):
        expense_ids = request.data.get('expense_ids')
        period_from = request.data.get('period_from')
        period_to = request.data.get('period_to')
        remarks = request.data.get('remarks')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            bundle = BundleService.update_bundle(
                bundle_id=pk,
                expense_ids=expense_ids,
                period_from=period_from,
                period_to=period_to,
                remarks=remarks,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            optimized_bundle = self.get_queryset().filter(pk=bundle.pk).first() or bundle
            return Response(WorkerClaimSerializer(optimized_bundle, context={'request': request}).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='remove-expense')
    def remove_expense(self, request, pk=None):
        expense_id = request.data.get('expense_id')
        if not expense_id:
            raise exceptions.ValidationError(
                {'detail': 'expense_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            bundle = BundleService.remove_expense_from_bundle(
                bundle_id=pk,
                expense_id=expense_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(WorkerClaimSerializer(bundle, context={'request': request}).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='submit')
    def submit_bundle(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            bundle = BundleService.submit_bundle(
                bundle_id=pk,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(WorkerClaimSerializer(bundle, context={'request': request}).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='action')
    def action_bundle(self, request, pk=None):
        bundle = self.get_object()
        # 'APPROVED', 'REJECTED', 'REWORK'
        action_name = request.data.get('action', 'APPROVED')
        comments = request.data.get('comments')
        user = request.user

        pending_instance = bundle.approval_instances.filter(
            status='Pending').order_by('created_at').first()
        if not pending_instance and bundle.status in ['Submitted', 'In Review']:
            pending_instance = ApprovalService.start_workflow(
                bundle, user, ip_address=request.META.get('REMOTE_ADDR'))

        if pending_instance:
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                instance = ApprovalService.action_step(
                    instance_id=pending_instance.instance_id,
                    actor=user,
                    action=action_name,
                    comments=comments,
                    ip_address=request.META.get('REMOTE_ADDR')
                )
                bundle.refresh_from_db()
                return Response({'status': 'success', 'approval': ApprovalInstanceSerializer(instance, context={'request': request}).data, 'bundle': WorkerClaimSerializer(bundle, context={'request': request}).data}, status=status.HTTP_200_OK)
            except DjangoValidationError as e:
                msg = e.messages[0] if hasattr(
                    e, 'messages') and e.messages else str(e)
                raise exceptions.ValidationError({'detail': msg})

        is_admin = user.is_superuser or getattr(user, 'is_staff', False) or (hasattr(
            user, 'role') and user.role and user.role.role_name.lower() in ('administrator', 'admin'))
        if not is_admin and not user.has_perm('finance.approve_bundle') and not user.has_perm('finance.approve_workerclaim'):
            raise exceptions.PermissionDenied(
                {'detail': 'You do not have permission to approve this bundle.'})

        if action_name == 'APPROVED':
            bundle.status = 'Approved'
            bundle.save(update_fields=['status'])
            assign_default_cash_office_on_approval(bundle)
            create_audit_event('WorkerClaim', bundle.pk, 'MANUALLY_APPROVED', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))
        elif action_name == 'REWORK':
            bundle.status = 'Rework'
            bundle.save(update_fields=['status'])
            bundle.approval_instances.filter(status='Pending').delete()
            create_audit_event('WorkerClaim', bundle.pk, 'MANUALLY_REWORK', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))
        elif action_name == 'REJECTED':
            bundle.status = 'Rejected'
            bundle.save(update_fields=['status'])
            bundle.approval_instances.filter(status='Pending').delete()
            create_audit_event('WorkerClaim', bundle.pk, 'MANUALLY_REJECTED', actor=user, payload={
                               'comments': comments}, ip_address=request.META.get('REMOTE_ADDR'))

        bundle.refresh_from_db()
        return Response({'status': 'success', 'bundle': WorkerClaimSerializer(bundle, context={'request': request}).data}, status=status.HTTP_200_OK)

    def perform_destroy(self, instance):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only.'})

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            BundleService.delete_bundle(
                bundle_id=instance.pk,
                actor=user,
                ip_address=self.request.META.get('REMOTE_ADDR')
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='transfer-payment')
    def transfer_payment(self, request, pk=None):
        user = request.user
        pay_settings = PaymentSettings.get_settings()
        is_admin = _is_finance_admin(user)
        is_scoped_co, is_main_co, _ = classify_cash_officer_scope(
            user, pay_settings=pay_settings
        )
        if not is_admin and not (is_scoped_co and is_main_co):
            return Response(
                {'detail': 'Permission denied. Only Main Cash Office Cash Officers can transfer bundle payments.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        to_cash_officer_id = request.data.get(
            'to_cash_officer_id') or request.data.get('to_cash_officer')
        to_cash_office_id = (
            request.data.get('to_cash_office_id')
            or request.data.get('to_cash_office')
            or request.data.get('to_store_id')
        )
        reason = request.data.get('reason') or request.data.get('remarks')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            bundle, transfer_log = PaymentService.transfer_bundle_payment(
                actor=user,
                bundle_id=pk,
                to_cash_officer_id=to_cash_officer_id,
                to_cash_office_id=to_cash_office_id,
                reason=reason,
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            fresh_bundle = self.get_queryset().filter(pk=bundle.pk).first() or bundle
            pay_settings = PaymentSettings.get_settings()
            return Response(
                {
                    'status': 'success',
                    'message': f"Bundle #{bundle.claim_id} transferred successfully.",
                    'bundle': WorkerClaimSerializer(
                        fresh_bundle,
                        context={'request': request,
                                 'pay_settings': pay_settings},
                    ).data,
                    'transfer': BundleTransferLogSerializer(transfer_log).data,
                },
                status=status.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['get'], url_path='eligible-collectors')
    def eligible_collectors(self, request, pk=None):
        user = request.user
        if not _is_cash_officer_capable(user) and not _is_finance_admin(user):
            return Response(
                {'detail': 'Permission denied. Only Cash Officers or Administrators can view eligible collectors.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        bundle = (
            WorkerClaim.objects.select_related('worker', 'ticket')
            .prefetch_related('worker__sub_departments__department', 'expenses__ticket__nature__sub_department__department')
            .filter(pk=pk)
            .first()
        )
        if not bundle:
            return Response({'detail': f'Bundle #{pk} does not exist.'}, status=status.HTTP_404_NOT_FOUND)

        from .services import get_eligible_bundle_collectors
        collectors = get_eligible_bundle_collectors(bundle, actor=user)
        results = []
        for col in collectors:
            sig_url = None
            if getattr(col, 'signature', None):
                try:
                    sig_url = col.signature.url
                except Exception:
                    sig_url = None
            has_sig = bool(getattr(col, 'has_signature', False) and sig_url)
            sig_verified = bool(has_sig and getattr(
                col, 'signature_verified', False))
            dept_names = sorted({
                sd.department.department_name
                for sd in col.sub_departments.all()
                if getattr(sd, 'department', None) and getattr(sd.department, 'department_name', None)
            })
            results.append({
                'user_id': col.pk,
                'id': col.pk,
                'username': col.username,
                'full_name': col.full_name or col.username,
                'employee_no': col.employee_no or '',
                'role': col.role.role_name if col.role else '',
                'department_names': dept_names,
                'has_signature': has_sig,
                'signature_verified': sig_verified,
                'signature_status': (
                    'verified' if sig_verified else (
                        'pending_verification' if has_sig else 'missing')
                ),
            })
        return Response(results, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='create-otp')
    def create_otp(self, request, pk=None):
        user = request.user
        if not _is_cash_officer_capable(user):
            return Response(
                {'detail': 'Permission denied. Only Cash Officers can generate payment OTPs.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        collector_id = request.data.get('collector_id')
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            otp_record = PaymentService.create_bundle_payment_otp(
                actor=user,
                bundle_id=pk,
                collector_id=collector_id,
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            pay_settings = PaymentSettings.get_settings()
            fresh_bundle = self.get_queryset().filter(pk=pk).first()
            now = timezone.now()
            collector_user = otp_record.collector or (
                fresh_bundle.worker if fresh_bundle else None)
            is_alternate = bool(
                collector_user
                and fresh_bundle
                and fresh_bundle.worker_id
                and collector_user.pk != fresh_bundle.worker_id
            )
            return Response(
                {
                    'status': 'success',
                    'message': (
                        f"OTP generated and sent to "
                        f"{(collector_user.full_name or collector_user.username) if is_alternate and collector_user else 'worker'}'s Payment screen "
                        f"(valid for {pay_settings.otp_expiry_minutes} minute{'s' if pay_settings.otp_expiry_minutes != 1 else ''})."
                    ),
                    'otp_status': {
                        'has_active_otp': True,
                        'otp_id': otp_record.otp_id,
                        'expires_at': otp_record.expires_at.isoformat(),
                        'remaining_seconds': max(0, int((otp_record.expires_at - now).total_seconds())),
                        'cash_office': serialize_store_summary(otp_record.cash_office),
                        'cash_officer_id': otp_record.cash_officer_id,
                        'cash_officer_name': (
                            (otp_record.cash_officer.full_name or otp_record.cash_officer.username)
                            if otp_record.cash_officer else None
                        ),
                        'collector_id': collector_user.pk if collector_user else None,
                        'collector_name': (
                            (collector_user.full_name or collector_user.username)
                            if collector_user else None
                        ),
                        'is_alternate_collector': is_alternate,
                    },
                    'bundle': WorkerClaimSerializer(
                        fresh_bundle,
                        context={'request': request,
                                 'pay_settings': pay_settings},
                    ).data if fresh_bundle else None,
                },
                status=status.HTTP_201_CREATED,
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=False, methods=['get'], url_path='cash-officers')
    def cash_officers(self, request):
        from apps.accounts.models import CustomUser
        officers_qs = (
            CustomUser.objects.filter(is_active=True)
            .filter(
                Q(user_permissions__codename='single_payment_process',
                  user_permissions__content_type__app_label='finance')
                | Q(groups__permissions__codename='single_payment_process', groups__permissions__content_type__app_label='finance')
                | Q(role__role_name__iexact='Cash Officer')
                | Q(role__role_name__iexact='Cash Office')
                | Q(role__role_name__iexact='Cashier')
            )
            .select_related('role')
            .prefetch_related('accessible_stores', 'accessible_stores__area')
            .distinct()
            .order_by('full_name', 'username')
        )
        results = []
        for off in officers_qs:
            stores = [serialize_store_summary(
                s) for s in off.accessible_stores.all().order_by('store_id')]
            results.append({
                'user_id': off.pk,
                'id': off.pk,
                'username': off.username,
                'full_name': off.full_name or off.username,
                'employee_no': off.employee_no or '',
                'role': off.role.role_name if off.role else '',
                'has_signature': bool(off.has_signature and off.signature),
                'signature_verified': bool(off.has_signature and off.signature and off.signature_verified),
                'signature_status': off.get_signature_status(),
                'accessible_stores': stores,
            })
        return Response(results, status=status.HTTP_200_OK)

    @action(detail=True, methods=['get'], url_path='export-erp')
    def export_erp(self, request, pk=None):
        claim = self.get_object()
        from .erp_export import build_bundle_erp_workbook
        buffer = build_bundle_erp_workbook(claim)
        date_str = timezone.localdate().isoformat()
        filename = f"Bundle_{claim.claim_id}_ERP_Template_{date_str}.xlsx"
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=False, methods=['get'], url_path='worker-payments')
    def worker_payments(self, request):
        user = request.user
        if not user or user.is_anonymous:
            return Response({'detail': 'Unauthorized'}, status=status.HTTP_401_UNAUTHORIZED)

        now = timezone.now()
        pay_settings = PaymentSettings.get_settings()
        pref_store = getattr(user, 'preferred_collection_store',
                             None) or pay_settings.default_collection_store
        sec_store = getattr(user, 'secondary_collection_store', None)
        eff_store = resolve_worker_collection_store(
            user, pay_settings=pay_settings)

        collectable_offices = []
        seen_store_ids = set()
        for st in (eff_store, pref_store, sec_store):
            if st and st.store_id not in seen_store_ids:
                seen_store_ids.add(st.store_id)
                collectable_offices.append(serialize_store_summary(st))

        worker_claims = list(
            WorkerClaim.objects.filter(
                Q(worker=user, status__in=['Approved', 'Paid'])
                | Q(
                    status='Approved',
                    payment_otps__collector=user,
                    payment_otps__is_used=False,
                    payment_otps__is_cancelled=False,
                    payment_otps__expires_at__gt=now,
                )
                | Q(status='Paid', payments__collected_by=user)
            )
            .select_related(
                'worker',
                'worker__preferred_collection_store',
                'worker__secondary_collection_store',
                'ticket',
                'ticket__store',
                'assigned_cash_office',
                'assigned_cash_office__area',
                'assigned_cash_office__manager',
                'assigned_cash_officer',
                'assigned_cash_officer__role',
            )
            .prefetch_related(
                'expenses',
                'payments',
                'payments__cash_office',
                'payments__paid_by',
                'payments__collected_by',
                'payment_otps',
                'payment_otps__cash_office',
                'payment_otps__cash_officer',
                'payment_otps__collector',
                'transfer_logs__from_cash_office',
                'transfer_logs__to_cash_office',
                'transfer_logs__to_cash_officer',
            )
            .distinct()
            .order_by('-claim_date', '-claim_id')
        )

        # Resolve fallback cash officer per store only if an Approved bundle lacks assigned_cash_officer
        unassigned_store_ids = {
            (claim.assigned_cash_office_id or (
                eff_store.store_id if eff_store else None))
            for claim in worker_claims
            if claim.status == 'Approved' and not claim.assigned_cash_officer_id
        }
        unassigned_store_ids.discard(None)
        store_cash_officer_map = {}
        if unassigned_store_ids:
            from apps.accounts.models import CustomUser
            officers = (
                CustomUser.objects.filter(
                    is_active=True, accessible_stores__store_id__in=unassigned_store_ids)
                .filter(
                    Q(user_permissions__codename='single_payment_process',
                      user_permissions__content_type__app_label='finance')
                    | Q(groups__permissions__codename='single_payment_process', groups__permissions__content_type__app_label='finance')
                    | Q(role__role_name__iexact='Cash Officer')
                    | Q(role__role_name__iexact='Cash Office')
                    | Q(role__role_name__iexact='Cashier')
                )
                .select_related('role')
                .prefetch_related('accessible_stores')
                .distinct()
                .order_by('user_id')
            )
            for off in officers:
                has_phone = bool(getattr(off, 'phone', None)
                                 or getattr(off, 'whatsapp_number', None))
                for st in off.accessible_stores.all():
                    if st.store_id in unassigned_store_ids:
                        existing = store_cash_officer_map.get(st.store_id)
                        if existing is None or (has_phone and not (getattr(existing, 'phone', None) or getattr(existing, 'whatsapp_number', None))):
                            store_cash_officer_map[st.store_id] = off

        waiting_bundles = []
        paid_history = []

        for claim in worker_claims:
            claim_worker = getattr(claim, 'worker', None)
            claim_is_credit = bool(getattr(claim, 'is_credit_bundle', False))
            if claim_is_credit:
                collecting_store = pay_settings.default_collection_store or claim.assigned_cash_office
            else:
                claim_eff_store = (
                    resolve_worker_collection_store(
                        claim_worker, pay_settings=pay_settings)
                    if claim_worker else eff_store
                )
                collecting_store = claim.assigned_cash_office or claim_eff_store
            is_own_claim = (claim.worker_id == user.pk)
            orig_worker_name = (
                (claim_worker.full_name or claim_worker.username)
                if claim_worker else None
            )
            orig_worker_emp_no = (
                getattr(claim_worker, 'employee_no', None) or '') if claim_worker else ''

            if claim.status == 'Approved':
                otps = sorted(
                    list(claim.payment_otps.all()),
                    key=lambda o: (o.created_at or now, o.otp_id),
                    reverse=True,
                )
                active_otp = None
                for otp in otps:
                    if not otp.is_used and not otp.is_cancelled and otp.expires_at and otp.expires_at > now:
                        active_otp = otp
                        break

                otp_target_id = (
                    active_otp.collector_id or claim.worker_id) if active_otp else None
                if not is_own_claim and otp_target_id != user.pk:
                    continue

                visible_otp = active_otp if (
                    active_otp and otp_target_id == user.pk) else None
                is_alternate_collector = bool(
                    not is_own_claim and visible_otp is not None)

                resolved_officer = (
                    claim.assigned_cash_officer
                    or (visible_otp.cash_officer if visible_otp and visible_otp.cash_officer_id else None)
                    or (store_cash_officer_map.get(collecting_store.store_id) if collecting_store else None)
                    or (getattr(collecting_store, 'manager', None) if collecting_store else None)
                )
                cash_officer_phone = (
                    ((getattr(resolved_officer, 'phone', None) or getattr(
                        resolved_officer, 'whatsapp_number', None)) if resolved_officer else None)
                    or ((getattr(collecting_store, 'phone', None) or getattr(collecting_store, 'whatsapp_number', None)) if collecting_store else None)
                    or None
                )
                cash_officer_whatsapp = (
                    ((getattr(resolved_officer, 'whatsapp_number', None) or getattr(
                        resolved_officer, 'phone', None)) if resolved_officer else None)
                    or ((getattr(collecting_store, 'whatsapp_number', None) or getattr(collecting_store, 'phone', None)) if collecting_store else None)
                    or None
                )

                transfers = sorted(
                    list(claim.transfer_logs.all()),
                    key=lambda t: (t.transferred_at or now, t.transfer_id),
                    reverse=True,
                )
                waiting_bundles.append({
                    'claim_id': claim.claim_id,
                    'is_credit_bundle': claim_is_credit,
                    'status': claim.status,
                    'status_label': 'Waiting in CO',
                    'total_claimed_amount': str(claim.total_claimed_amount),
                    'claim_date': claim.claim_date.isoformat() if claim.claim_date else None,
                    'period_from': str(claim.period_from) if claim.period_from else None,
                    'period_to': str(claim.period_to) if claim.period_to else None,
                    'remarks': claim.remarks,
                    'ticket_work_order_no': claim.ticket.work_order_no if claim.ticket else None,
                    'ticket_store_name': claim.ticket.store.store_name if (claim.ticket and claim.ticket.store) else None,
                    'collecting_point': serialize_store_summary(collecting_store),
                    'assigned_cash_officer': serialize_user_summary(claim.assigned_cash_officer),
                    'cash_officer_name': (
                        (resolved_officer.full_name or resolved_officer.username)
                        if resolved_officer else None
                    ),
                    'cash_officer_phone': cash_officer_phone,
                    'cash_officer_whatsapp': cash_officer_whatsapp,
                    'expenses_count': len(list(claim.expenses.all())),
                    'is_alternate_collector': is_alternate_collector,
                    'original_worker_name': orig_worker_name,
                    'original_worker_employee_no': orig_worker_emp_no,
                    'active_otp': {
                        'otp_id': visible_otp.otp_id,
                        'otp_code': visible_otp.otp_code,
                        'expires_at': visible_otp.expires_at.isoformat(),
                        'remaining_seconds': max(0, int((visible_otp.expires_at - now).total_seconds())),
                        'created_at': visible_otp.created_at.isoformat() if visible_otp.created_at else None,
                        'cash_office': serialize_store_summary(visible_otp.cash_office),
                        'cash_officer_name': (
                            (visible_otp.cash_officer.full_name or visible_otp.cash_officer.username)
                            if visible_otp.cash_officer else None
                        ),
                        'is_alternate_collector': is_alternate_collector,
                        'original_worker_name': orig_worker_name,
                    } if visible_otp else None,
                    'transfer_history': [
                        {
                            'transfer_id': tr.transfer_id,
                            'from_cash_office_detail': serialize_store_summary(tr.from_cash_office),
                            'to_cash_office_detail': serialize_store_summary(tr.to_cash_office),
                            'to_cash_officer_detail': serialize_user_summary(tr.to_cash_officer),
                            'reason': tr.reason,
                            'transferred_at': tr.transferred_at.isoformat() if tr.transferred_at else None,
                        }
                        for tr in transfers
                    ],
                })
            elif claim.status == 'Paid':
                payments = sorted(
                    list(claim.payments.all()),
                    key=lambda p: (p.paid_at or now, p.payment_id),
                    reverse=True,
                )
                latest_payment = payments[0] if payments else None
                collected_by_user = getattr(
                    latest_payment, 'collected_by', None) if latest_payment else None
                if not is_own_claim and (not collected_by_user or collected_by_user.pk != user.pk):
                    continue
                receipt_url = None
                if latest_payment and getattr(latest_payment, 'receipt_image', None):
                    try:
                        receipt_url = latest_payment.receipt_image.url
                    except Exception:
                        receipt_url = str(latest_payment.receipt_image)
                is_collected_by_other = bool(
                    collected_by_user and claim.worker_id and collected_by_user.pk != claim.worker_id
                )
                is_collected_for_other = bool(
                    not is_own_claim and collected_by_user and collected_by_user.pk == user.pk
                )
                paid_history.append({
                    'claim_id': claim.claim_id,
                    'is_credit_bundle': claim_is_credit,
                    'payment_id': latest_payment.payment_id if latest_payment else None,
                    'status': claim.status,
                    'total_claimed_amount': str(claim.total_claimed_amount),
                    'amount_paid': str(latest_payment.amount_paid if latest_payment else claim.total_claimed_amount),
                    'paid_at': latest_payment.paid_at.isoformat() if (latest_payment and latest_payment.paid_at) else None,
                    'paid_by_name': (
                        (latest_payment.paid_by.full_name or latest_payment.paid_by.username)
                        if (latest_payment and latest_payment.paid_by) else None
                    ),
                    'original_worker_name': orig_worker_name,
                    'original_worker_employee_no': orig_worker_emp_no,
                    'collected_by_name': (
                        (collected_by_user.full_name or collected_by_user.username)
                        if collected_by_user else None
                    ),
                    'collected_by_employee_no': (
                        (getattr(collected_by_user, 'employee_no', None) or '')
                        if collected_by_user else ''
                    ),
                    'is_collected_by_other': is_collected_by_other,
                    'is_collected_for_other': is_collected_for_other,
                    'cash_office': serialize_store_summary(
                        (latest_payment.cash_office if latest_payment else None) or collecting_store
                    ),
                    'payment_method': latest_payment.payment_method if latest_payment else 'Cash',
                    'receipt_image': receipt_url,
                    'otp_verified': bool(latest_payment and latest_payment.verified_otp_id),
                    'remarks': (latest_payment.remarks if latest_payment else None) or claim.remarks,
                    'ticket_work_order_no': claim.ticket.work_order_no if claim.ticket else None,
                    'claim_date': claim.claim_date.isoformat() if claim.claim_date else None,
                    'expenses_count': len(list(claim.expenses.all())),
                })

        sig_url = None
        if getattr(user, 'signature', None):
            try:
                sig_url = user.signature.url
            except Exception:
                sig_url = None

        return Response(
            {
                'server_time': now.isoformat(),
                'settings': {
                    'worker_poll_interval_seconds': pay_settings.worker_poll_interval_seconds,
                    'otp_expiry_minutes': pay_settings.otp_expiry_minutes,
                    'otp_length': pay_settings.otp_length,
                    'require_otp_for_single_payment': pay_settings.require_otp_for_single_payment,
                    'auto_generate_receipt': pay_settings.auto_generate_receipt,
                    'require_signatures_for_auto_receipt': pay_settings.require_signatures_for_auto_receipt,
                    'strict_cash_officer_assignment': pay_settings.strict_cash_officer_assignment,
                    'allow_main_cash_office_override': pay_settings.allow_main_cash_office_override,
                    'allow_self_signature_setup': pay_settings.allow_self_signature_setup,
                    'default_collection_store_detail': serialize_store_summary(pay_settings.default_collection_store),
                },
                'worker': {
                    'user_id': user.pk,
                    'full_name': user.full_name or user.username,
                    'employee_no': user.employee_no or '',
                    'has_signature': bool(getattr(user, 'has_signature', False) and sig_url),
                    'signature': sig_url,
                    'signature_verified': bool(getattr(user, 'has_signature', False) and sig_url and getattr(user, 'signature_verified', False)),
                    'signature_status': user.get_signature_status(),
                    'signature_verified_at': (
                        user.signature_verified_at.isoformat()
                        if (getattr(user, 'signature_verified', False) and getattr(user, 'signature_verified_at', None))
                        else None
                    ),
                    'preferred_collection_store_detail': serialize_store_summary(pref_store),
                    'secondary_collection_store_detail': serialize_store_summary(sec_store),
                    'effective_collection_store_detail': serialize_store_summary(eff_store),
                    'collectable_cash_offices': collectable_offices,
                },
                'waiting_bundles': waiting_bundles,
                'paid_history': paid_history,
            },
            status=status.HTTP_200_OK,
        )


def get_optimized_ledger_queryset():
    return Ledger.objects.select_related(
        'ledger_group',
        'ledger_group__created_by',
        'ledger_group__completed_by',
        'ledger_batch',
        'created_by',
        'created_by__role',
        'store'
    ).prefetch_related(
        Prefetch(
            'expenses',
            queryset=Expense.objects.select_related(
                'worker', 'worker__role', 'ticket', 'ticket__store', 'ticket__nature__sub_department__department',
                'ticket__department', 'ticket__status', 'expense_type', 'expense_type__department', 'responsible_store', 'added_by', 'credit_assigned_to', 'credit_assigned_to__role', 'vendor', 'claim'
            ).prefetch_related('receipts').order_by(F('claim_id').asc(nulls_last=True), 'expense_id')
        ),
        Prefetch(
            'bundles',
            queryset=WorkerClaim.objects.select_related(
                'worker', 'worker__role', 'worker__preferred_collection_store', 'worker__secondary_collection_store',
                'submitted_by', 'approved_by',
                'assigned_cash_office', 'assigned_cash_office__area',
                'assigned_cash_officer', 'assigned_cash_officer__role',
                'last_transferred_by',
                'ticket', 'ticket__store', 'ticket__status'
            ).prefetch_related(
                Prefetch(
                    'expenses',
                    queryset=Expense.objects.select_related(
                        'worker', 'worker__role', 'ticket', 'ticket__store', 'ticket__nature__sub_department__department',
                        'ticket__department', 'ticket__status', 'expense_type', 'expense_type__department', 'responsible_store', 'added_by', 'credit_assigned_to', 'credit_assigned_to__role', 'vendor'
                    ).prefetch_related('receipts').order_by('expense_id')
                ),
                'approval_instances__step__assigned_role',
                'approval_instances__action_by',
                'ledgers__ledger_group',
                'payments',
                'payments__cash_office',
                'payments__collected_by',
                'transfer_logs__from_cash_office',
                'transfer_logs__from_cash_officer',
                'transfer_logs__to_cash_office',
                'transfer_logs__to_cash_officer',
                'transfer_logs__transferred_by',
                'payment_otps__cash_office',
                'payment_otps__cash_officer',
                'payment_otps__collector',
            ).order_by('claim_id')
        ),
        'approval_instances__step__assigned_role',
        'approval_instances__step__assigned_users',
        'approval_instances__action_by',
        'ledger_batch__sub_departments__department'
    )


class LedgerGroupViewSet(viewsets.ModelViewSet):
    queryset = LedgerGroup.objects.all().prefetch_related(
        'ledgers').order_by('-created_at')
    serializer_class = LedgerGroupSerializer
    pagination_class = FinancePagination

    def get_queryset(self):
        queryset = super().get_queryset()
        search = self.request.query_params.get(
            'search') or self.request.query_params.get('q')
        if search:
            search = search.strip()
            if search.isdigit():
                # A number is an id: the group id, or a ledger in the group, exactly
                q_search = Q(ledger_group_id=int(search)) | Q(
                    ledgers__ledger_id=int(search))
            else:
                q_search = (
                    Q(group_name__icontains=search) |
                    Q(created_by__username__icontains=search) |
                    Q(created_by__first_name__icontains=search) |
                    Q(created_by__last_name__icontains=search)
                )
            queryset = queryset.filter(q_search).distinct()

        # Searching by a ledger id keeps that ledger's group even outside the date range
        search_digits = (search or '').strip()
        searched_ledger_id = int(search_digits) if search_digits.isdigit() else None

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            date_q = Q(created_at__date__gte=from_date) | Q(
                ledgers__created_at__date__gte=from_date)
            if searched_ledger_id:
                date_q |= Q(ledgers__ledger_id=searched_ledger_id)
            queryset = queryset.filter(date_q).distinct()

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            date_q = Q(created_at__date__lte=to_date) | Q(
                ledgers__created_at__date__lte=to_date)
            if searched_ledger_id:
                date_q |= Q(ledgers__ledger_id=searched_ledger_id)
            queryset = queryset.filter(date_q).distinct()

        status_param = self.request.query_params.get("status")
        if status_param and status_param.upper() != 'ALL':
            status_lower = status_param.lower().strip()
            if status_lower == 'paid':
                queryset = queryset.filter(is_paid=True)
            elif status_lower in ('in review', 'submitted', 'pending', 'pending approval'):
                queryset = queryset.filter(
                    ledgers__status__in=['In Review', 'Submitted']).distinct()
            elif status_lower in ('approved', 'completed'):
                queryset = queryset.filter(
                    Q(ledgers__status='Approved') | Q(is_completed=True)
                ).exclude(is_paid=True).distinct()
            elif status_lower == 'rework':
                queryset = queryset.filter(ledgers__status='Rework').distinct()
            elif status_lower == 'rejected':
                queryset = queryset.filter(
                    ledgers__status='Rejected').distinct()
            elif status_lower == 'draft':
                queryset = queryset.filter(ledgers__status='Draft').distinct()

        user = getattr(self.request, 'user', None)
        is_scoped_co, is_main_co, user_store_ids = classify_cash_officer_scope(
            user)
        if is_scoped_co and not is_main_co:
            allocated_claim_ids = list(
                get_cash_officer_allocated_claims_qs(
                    user, user_store_ids).values_list('claim_id', flat=True)
            )
            queryset = queryset.filter(
                Q(is_completed=True) | Q(is_paid=True) | Q(
                    ledgers__status__in=['Approved', 'Paid'])
            ).filter(
                ledgers__bundles__claim_id__in=allocated_claim_ids
            ).distinct()

        return queryset.annotate(
            annotated_ledgers_count=Count('ledgers', distinct=True)
        ).select_related(
            'created_by', 'created_by__role', 'completed_by', 'completed_by__role'
        ).prefetch_related('ledgers')

    def perform_destroy(self, instance):
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            LedgerService.delete_group(
                group_id=instance.ledger_group_id,
                actor=self.request.user,
                ip_address=self.request.META.get('REMOTE_ADDR')
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='complete')
    def complete_group(self, request, pk=None):
        group = self.get_object()
        # Verify all ledgers in this group are approved
        unapproved = group.ledgers.exclude(status__in=['Approved', 'Paid'])
        if unapproved.exists():
            return Response(
                {'detail': f'Cannot complete Ledger Group. {unapproved.count()} ledger batch(es) are not yet approved.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        group.is_completed = True
        group.completed_at = timezone.now()
        if request.user and request.user.is_authenticated:
            group.completed_by = request.user
        group.save(update_fields=['is_completed',
                   'completed_at', 'completed_by'])

        from .services import assign_cash_office_on_ledger_ready
        from .models import PaymentSettings
        pay_settings = PaymentSettings.get_settings()
        for grp_ledger in group.ledgers.all():
            assign_cash_office_on_ledger_ready(
                grp_ledger, pay_settings=pay_settings)

        serializer = self.get_serializer(group)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='pay')
    def pay_group(self, request, pk=None):
        group = self.get_object()
        user = request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        is_cash_office = (
            role_name in ('cash office', 'cash officer', 'cashier') or
            user.has_perm('finance.bulk_payment_process') or
            user.has_perm('finance.bulk_payment_processs') or
            user.has_perm('finance.pay_ledger') or
            user.has_perm('finance.pay_ledger_group') or
            user.is_superuser or
            role_name in ('administrator', 'admin')
        )
        if not is_cash_office:
            return Response(
                {'detail': 'Permission denied. Only Cash Office role or authorized payment officers can disburse cash settlement.'},
                status=status.HTTP_403_FORBIDDEN
            )

        payment_method = request.data.get('payment_method', 'Cash')
        payment_reference = request.data.get(
            'transaction_reference') or request.data.get('payment_reference')
        remarks = request.data.get(
            'remarks') or request.data.get('payment_remarks')
        recipient_name = request.data.get('recipient_name')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            paid_group = PaymentService.pay_ledger_group(
                group_id=group.ledger_group_id,
                actor=request.user,
                payment_method=payment_method,
                payment_reference=payment_reference,
                remarks=remarks,
                recipient_name=recipient_name,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            serializer = self.get_serializer(paid_group)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='submit')
    def submit_group(self, request, pk=None):
        group = self.get_object()

        # Clean up any empty draft ledgers with 0 bundles and 0 expenses
        empty_drafts = group.ledgers.filter(
            status='Draft', total_amount=0, bundles__isnull=True, expenses__isnull=True)
        if empty_drafts.exists():
            empty_drafts.delete()

        ledgers_to_submit = group.ledgers.filter(
            status__in=['Draft', 'Rework', 'Rejected'])
        if not ledgers_to_submit.exists():
            all_approved = group.ledgers.filter(status__in=['Approved', 'Paid']).count(
            ) == group.ledgers.count() and group.ledgers.exists()
            if all_approved:
                return Response(
                    {'detail': f"All batches in Ledger Group '{group.group_name}' are already Approved."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            return Response(
                {'detail': 'No draft or rework batches found in this Ledger Group to submit.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        has_attached_bundles = any(
            l.bundles.exists() or l.expenses.exists() for l in ledgers_to_submit)
        if not has_attached_bundles:
            return Response(
                {'detail': f"Cannot submit Ledger Group '{group.group_name}': Must have at least one claim bundle attached."},
                status=status.HTTP_400_BAD_REQUEST
            )

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            for ledger in ledgers_to_submit:
                if ledger.bundles.exists() or ledger.expenses.exists():
                    LedgerService.submit_ledger(
                        ledger.ledger_id, request.user, ip_address=request.META.get('REMOTE_ADDR'))
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

        updated_ledgers = list(get_optimized_ledger_queryset().filter(
            ledger_group=group)) if group else []
        return Response(LedgerSerializer(updated_ledgers, many=True, context={'request': request}).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='action')
    def action_group(self, request, pk=None):
        group = self.get_object()
        action_name = request.data.get('action')
        comments = request.data.get('comments')

        if action_name not in ['APPROVED', 'REJECTED', 'REWORK']:
            return Response({'detail': f"Invalid action '{action_name}'."}, status=status.HTTP_400_BAD_REQUEST)

        if action_name == 'REWORK' and not (comments and str(comments).strip()):
            return Response({'detail': "A reason or comment is required when requesting rework."}, status=status.HTTP_400_BAD_REQUEST)

        pending_instances = ApprovalInstance.objects.filter(
            ledger__ledger_group=group,
            status='Pending'
        ).select_related('step', 'ledger')

        if not pending_instances.exists():
            return Response({'detail': 'No pending approval steps found for this Ledger Group.'}, status=status.HTTP_400_BAD_REQUEST)

        actioned_count = 0
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            for inst in list(pending_instances):
                if ApprovalService.can_user_action_step(request.user, inst.step, inst):
                    ApprovalService.action_step(
                        instance_id=inst.instance_id,
                        actor=request.user,
                        action=action_name,
                        comments=comments,
                        ip_address=request.META.get('REMOTE_ADDR')
                    )
                    actioned_count += 1
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)

        if actioned_count == 0:
            return Response({'detail': 'You are not authorized to action the pending approval step for this Ledger Group.'}, status=status.HTTP_403_FORBIDDEN)

        # Auto-complete ledger group in backend if all batches are now approved
        if group and group.ledgers.exclude(status__in=['Approved', 'Paid']).count() == 0:
            if not group.is_completed:
                group.is_completed = True
                group.completed_at = timezone.now()
                if request.user and request.user.is_authenticated:
                    group.completed_by = request.user
                group.save(update_fields=[
                           'is_completed', 'completed_at', 'completed_by'])
            from .services import assign_cash_office_on_ledger_ready
            from .models import PaymentSettings
            pay_settings = PaymentSettings.get_settings()
            for grp_ledger in group.ledgers.all():
                assign_cash_office_on_ledger_ready(
                    grp_ledger, pay_settings=pay_settings)

        updated_ledgers = list(get_optimized_ledger_queryset().filter(
            ledger_group=group)) if group else []
        return Response(LedgerSerializer(updated_ledgers, many=True, context={'request': request}).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='add-bundle')
    def add_bundle(self, request, pk=None):
        bundle_ids = request.data.get('bundle_ids')
        bundle_id = request.data.get('bundle_id')
        if not bundle_ids and not bundle_id:
            raise exceptions.ValidationError(
                {'detail': 'bundle_id or bundle_ids is required'})

        target_ids = bundle_ids if isinstance(
            bundle_ids, list) else [bundle_id]
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            group = LedgerService.add_bundle_to_group(
                ledger_group_id=pk,
                bundle_ids=target_ids,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            updated_ledgers = list(get_optimized_ledger_queryset().filter(
                ledger_group=group)) if group else []
            return Response(LedgerSerializer(updated_ledgers, many=True).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='remove-bundle')
    def remove_bundle(self, request, pk=None):
        bundle_id = request.data.get('bundle_id')
        if not bundle_id:
            raise exceptions.ValidationError(
                {'detail': 'bundle_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            group = LedgerService.remove_bundle_from_group(
                group_id=pk,
                bundle_id=bundle_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            updated_ledgers = list(get_optimized_ledger_queryset().filter(
                ledger_group=group)) if group else []
            return Response(LedgerSerializer(updated_ledgers, many=True).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['get'], url_path='export-erp')
    def export_erp(self, request, pk=None):
        if not (request.user.is_superuser or request.user.has_perm('finance.erpexcel_upload_download')):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        group = self.get_object()
        is_paid = bool(group.is_paid) or (
            group.ledgers.exists() and not group.ledgers.exclude(status='Paid').exists()
        )
        if not is_paid:
            return Response(
                {'detail': 'ERP Excel download is only available after the ledger payment status is Paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from .erp_export import build_ledger_group_erp_workbook, get_ledger_group_expenses_queryset
        buffer = build_ledger_group_erp_workbook(group)
        bundle_ids = sorted({bid for bid in get_ledger_group_expenses_queryset(group).values_list('claim_id', flat=True) if bid})
        bundle_part = f"_({','.join(str(b) for b in bundle_ids)})" if bundle_ids else ''
        date_str = timezone.localdate().isoformat()
        filename = f"LedgerGroup_{group.ledger_group_id}{bundle_part}_ERP_Template_{date_str}.xlsx"
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=['post'], url_path='upload-erp-references')
    def upload_erp_references(self, request, pk=None):
        if not (request.user.is_superuser or request.user.has_perm('finance.erpexcel_upload_download')):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        group = self.get_object()
        is_paid = bool(group.is_paid) or (
            group.ledgers.exists() and not group.ledgers.exclude(status='Paid').exists()
        )
        if not is_paid:
            return Response(
                {'detail': 'ERP References CSV upload is only available after the ledger payment status is Paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({'detail': 'CSV file is required (field name: file).'}, status=status.HTTP_400_BAD_REQUEST)
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .erp_export import get_ledger_group_expenses_queryset, import_erp_references_csv
        try:
            result = import_erp_references_csv(
                uploaded_file,
                get_ledger_group_expenses_queryset(group),
                extra_period_dates=[
                    group.created_at.date() if group.created_at else None,
                    group.paid_at.date() if group.paid_at else None,
                ],
            )
            return Response(result, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})


class LedgerViewSet(viewsets.ModelViewSet):
    queryset = Ledger.objects.all()
    serializer_class = LedgerSerializer
    pagination_class = LedgerPagination

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return LedgerWriteSerializer
        return LedgerSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        pay_settings = PaymentSettings.get_settings()
        context['pay_settings'] = pay_settings
        request = context.get('request')
        user = getattr(request, 'user', None) if request else None
        is_scoped_co, is_main_co, user_store_ids = classify_cash_officer_scope(
            user, pay_settings=pay_settings
        )
        if is_scoped_co and not is_main_co:
            scoped_ids = getattr(self, '_scoped_allocated_claim_ids', None)
            if scoped_ids is None:
                scoped_ids = set(
                    get_cash_officer_allocated_claims_qs(
                        user, user_store_ids).values_list('claim_id', flat=True)
                )
            context['scoped_claim_ids'] = scoped_ids
        return context

    def get_queryset(self):
        queryset = Ledger.objects.all()
        pay_settings = PaymentSettings.get_settings()
        user = getattr(self.request, 'user', None)
        is_scoped_co, is_main_co, user_store_ids = classify_cash_officer_scope(
            user, pay_settings=pay_settings
        )
        allocated_claim_ids = None
        if is_scoped_co and not is_main_co:
            allocated_claim_ids = list(
                get_cash_officer_allocated_claims_qs(
                    user, user_store_ids).values_list('claim_id', flat=True)
            )
            self._scoped_allocated_claim_ids = set(allocated_claim_ids)
            queryset = queryset.filter(
                Q(status__in=['Approved', 'Paid'])
                | Q(ledger_group__is_completed=True)
                | Q(ledger_group__is_paid=True)
            ).filter(
                bundles__claim_id__in=allocated_claim_ids
            ).distinct()
        else:
            self._scoped_allocated_claim_ids = None

        status_param = self.request.query_params.get("status")
        if status_param and status_param.upper() != 'ALL':
            status_lower = status_param.lower().strip()
            if status_lower == 'paid':
                queryset = queryset.filter(
                    Q(status__iexact='Paid') | Q(ledger_group__is_paid=True)
                )
            elif status_lower in ('in review', 'submitted', 'pending', 'pending approval'):
                queryset = queryset.filter(
                    Q(status__iexact='In Review') | Q(
                        status__iexact='Submitted')
                )
            elif status_lower in ('approved', 'completed'):
                queryset = queryset.filter(
                    Q(status__iexact='Approved') | Q(
                        ledger_group__is_completed=True)
                ).exclude(status__iexact='Paid').exclude(ledger_group__is_paid=True)
            else:
                queryset = queryset.filter(status__iexact=status_param.strip())

        # Searching by a ledger id finds that ledger even outside the date range (same as bundles)
        raw_search = (self.request.query_params.get(
            "search") or self.request.query_params.get("q") or '').strip()
        searched_ledger_id = int(raw_search) if raw_search.isdigit() else None

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            date_q = Q(created_at__date__gte=from_date)
            if searched_ledger_id:
                date_q |= Q(ledger_id=searched_ledger_id)
            queryset = queryset.filter(date_q)

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            date_q = Q(created_at__date__lte=to_date)
            if searched_ledger_id:
                date_q |= Q(ledger_id=searched_ledger_id)
            queryset = queryset.filter(date_q)

        search = self.request.query_params.get(
            "search") or self.request.query_params.get("q")
        if search:
            search = search.strip()
            if search.isdigit():
                # A number is an id: match the ledger id, or a bundle in the ledger, exactly.
                # (Substring matching on names made "12" also hit every "…-12-2026" group.)
                q_search = Q(ledger_id=int(search)) | Q(
                    bundles__claim_id=int(search))
            else:
                q_search = (
                    Q(ledger_group__group_name__icontains=search) |
                    Q(created_by__first_name__icontains=search) |
                    Q(created_by__last_name__icontains=search) |
                    Q(created_by__username__icontains=search) |
                    Q(bundles__worker__first_name__icontains=search) |
                    Q(bundles__worker__last_name__icontains=search) |
                    Q(bundles__worker__username__icontains=search)
                )
            queryset = queryset.filter(q_search).distinct()

        ledger_expenses_qs = Expense.objects.select_related(
            *EXPENSE_SELECT_RELATED).prefetch_related(*EXPENSE_PREFETCH)
        if allocated_claim_ids is not None:
            ledger_expenses_qs = ledger_expenses_qs.filter(
                claim_id__in=allocated_claim_ids)

        ledger_bundles_qs = WorkerClaim.objects.select_related(
            'worker', 'worker__role', 'worker__preferred_collection_store', 'worker__secondary_collection_store',
            'submitted_by', 'submitted_by__role', 'approved_by', 'approved_by__role',
            'assigned_cash_office', 'assigned_cash_office__area',
            'assigned_cash_officer', 'assigned_cash_officer__role',
            'last_transferred_by',
            'ticket', 'ticket__store', 'ticket__nature__sub_department__department', 'ticket__department', 'ticket__status'
        ).prefetch_related(
            'worker__sub_departments',
            'worker__preferred_collection_store__area',
            'worker__secondary_collection_store__area',
            'submitted_by__sub_departments',
            'approved_by__sub_departments',
            Prefetch(
                'expenses',
                # The bundle's expenses go through serialize_claim_expense_summary,
                # which reads fewer relations than ExpenseSerializer.
                queryset=Expense.objects.select_related(
                    *EXPENSE_SELECT_RELATED
                ).prefetch_related('receipts', 'worker__sub_departments')
            ),
            'approval_instances__step__assigned_role',
            'approval_instances__step__assigned_users',
            'approval_instances__action_by',
            'ledgers__ledger_group',
            'payments',
            'payments__cash_office',
            'payments__paid_by',
            'payments__collected_by',
            'transfer_logs__from_cash_office',
            'transfer_logs__from_cash_officer',
            'transfer_logs__to_cash_office',
            'transfer_logs__to_cash_officer',
            'transfer_logs__transferred_by',
            'payment_otps__cash_office',
            'payment_otps__cash_officer',
            'payment_otps__collector',
        )
        if allocated_claim_ids is not None:
            ledger_bundles_qs = ledger_bundles_qs.filter(
                claim_id__in=allocated_claim_ids)

        return queryset.select_related(
            'ledger_group',
            'ledger_group__created_by',
            'ledger_group__completed_by',
            'ledger_batch',
            'created_by',
            'created_by__role',
            'store'
        ).prefetch_related(
            'created_by__sub_departments',
            Prefetch('expenses', queryset=ledger_expenses_qs),
            Prefetch('bundles', queryset=ledger_bundles_qs),

            'payments',
            'approval_instances__step__assigned_role',
            'approval_instances__step__assigned_users',
            'approval_instances__action_by',
            'ledger_batch__sub_departments__department'
        ).order_by('-created_at', '-ledger_id')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        bundle_ids = serializer.validated_data.get('bundle_ids', [])
        ledger_group = serializer.validated_data.get('ledger_group')
        remarks = serializer.validated_data.get('remarks')

        from django.core.exceptions import ValidationError as DjangoValidationError, ObjectDoesNotExist
        try:
            ledgers = LedgerService.create_ledger(
                bundle_ids=bundle_ids,
                created_by=request.user if request.user and request.user.is_authenticated else None,
                ledger_group_id=ledger_group.ledger_group_id if ledger_group else None,
                remarks=remarks,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            if isinstance(ledgers, list):
                ledger_pks = [l.pk for l in ledgers]
                optimized_ledgers = list(
                    get_optimized_ledger_queryset().filter(pk__in=ledger_pks))
                if len(optimized_ledgers) == 1:
                    return Response(LedgerSerializer(optimized_ledgers[0], context={'request': request}).data, status=status.HTTP_201_CREATED)
                return Response(LedgerSerializer(optimized_ledgers, many=True, context={'request': request}).data, status=status.HTTP_201_CREATED)
            fresh_ledger = get_optimized_ledger_queryset().filter(
                pk=ledgers.pk).first() or ledgers
            return Response(LedgerSerializer(fresh_ledger, context={'request': request}).data, status=status.HTTP_201_CREATED)
        except (DjangoValidationError, ObjectDoesNotExist) as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='submit')
    def submit_ledger(self, request, pk=None):
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.submit_ledger(
                ledger_id=pk,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='pay')
    def pay_ledger(self, request, pk=None):
        ledger = self.get_object()
        user = request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        is_cash_office = (
            role_name in ('cash office', 'cash officer', 'cashier') or
            user.has_perm('finance.pay_ledger') or
            user.is_superuser or
            role_name in ('administrator', 'admin')
        )
        if not is_cash_office:
            return Response(
                {'detail': 'Permission denied. Only Cash Office role or authorized payment officers can disburse cash settlement.'},
                status=status.HTTP_403_FORBIDDEN
            )

        payment_method = request.data.get('payment_method', 'Cash')
        amount_paid = request.data.get('amount_paid', ledger.total_amount)
        transaction_reference = request.data.get(
            'transaction_reference') or request.data.get('payment_reference')
        remarks = request.data.get('remarks')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            PaymentService.process_payment(
                actor=request.user,
                payment_method=payment_method,
                amount_paid=amount_paid,
                ledger_id=ledger.ledger_id,
                transaction_reference=transaction_reference,
                remarks=remarks,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            ledger.refresh_from_db()
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='add-expense')
    def add_expense(self, request, pk=None):
        expense_id = request.data.get('expense_id')
        if not expense_id:
            raise exceptions.ValidationError(
                {'detail': 'expense_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.add_expense(
                ledger_id=pk,
                expense_id=expense_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='remove-expense')
    def remove_expense(self, request, pk=None):
        expense_id = request.data.get('expense_id')
        if not expense_id:
            raise exceptions.ValidationError(
                {'detail': 'expense_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.remove_expense(
                ledger_id=pk,
                expense_id=expense_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='add-bundle')
    def add_bundle(self, request, pk=None):
        bundle_id = request.data.get('bundle_id')
        if not bundle_id:
            raise exceptions.ValidationError(
                {'detail': 'bundle_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.add_bundle(
                ledger_id=pk,
                bundle_id=bundle_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            fresh_ledger = get_optimized_ledger_queryset().filter(
                pk=ledger.pk).first() or ledger
            return Response(LedgerSerializer(fresh_ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['post'], url_path='remove-bundle')
    def remove_bundle(self, request, pk=None):
        bundle_id = request.data.get('bundle_id')
        if not bundle_id:
            raise exceptions.ValidationError(
                {'detail': 'bundle_id is required'})
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.remove_bundle(
                ledger_id=pk,
                bundle_id=bundle_id,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=False, methods=['get'], url_path='available-approved-bundles')
    def available_approved_bundles(self, request):
        qs = WorkerClaim.objects.filter(
            status='Approved', ledgers__isnull=True)
        return Response(WorkerClaimSerializer(qs, many=True).data)

    @action(detail=False, methods=['get'], url_path='available-approved-expenses')
    def available_approved_expenses(self, request):
        store_id = request.query_params.get('store_id')
        qs = exclude_drafts(Expense.objects.filter(approved=True, ledgers__isnull=True))
        if store_id:
            from django.db.models import Q
            qs = qs.filter(Q(responsible_store_id=store_id)
                           | Q(ticket__store_id=store_id))
        qs = qs.select_related(
            *EXPENSE_SELECT_RELATED).prefetch_related(*EXPENSE_PREFETCH)
        return Response(ExpenseSerializer(qs, many=True, context=self.get_serializer_context()).data)

    @action(detail=True, methods=['post'], url_path='change-group')
    def change_group(self, request, pk=None):
        ledger_group_id = request.data.get('ledger_group_id')
        new_group_name = request.data.get(
            'new_group_name') or request.data.get('new_ledger_group_name')

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            ledger = LedgerService.change_ledger_group(
                ledger_id=pk,
                ledger_group_id=ledger_group_id,
                new_group_name=new_group_name,
                actor=request.user,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(LedgerSerializer(ledger).data, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=True, methods=['get'], url_path='export-erp')
    def export_erp(self, request, pk=None):
        if not (request.user.is_superuser or request.user.has_perm('finance.erpexcel_upload_download')):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        ledger = self.get_object()
        is_paid = ledger.status == 'Paid' or bool(ledger.ledger_group and ledger.ledger_group.is_paid)
        if not is_paid:
            return Response(
                {'detail': 'ERP Excel download is only available after the ledger payment status is Paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from .erp_export import build_ledger_erp_workbook, get_ledger_expenses_queryset
        buffer = build_ledger_erp_workbook(ledger)
        bundle_ids = sorted({bid for bid in get_ledger_expenses_queryset(ledger).values_list('claim_id', flat=True) if bid})
        bundle_part = f"_({','.join(str(b) for b in bundle_ids)})" if bundle_ids else ''
        date_str = timezone.localdate().isoformat()
        filename = f"Ledger_{ledger.ledger_id}{bundle_part}_ERP_Template_{date_str}.xlsx"
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=['post'], url_path='upload-erp-references')
    def upload_erp_references(self, request, pk=None):
        if not (request.user.is_superuser or request.user.has_perm('finance.erpexcel_upload_download')):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        ledger = self.get_object()
        is_paid = ledger.status == 'Paid' or bool(ledger.ledger_group and ledger.ledger_group.is_paid)
        if not is_paid:
            return Response(
                {'detail': 'ERP References CSV upload is only available after the ledger payment status is Paid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({'detail': 'CSV file is required (field name: file).'}, status=status.HTTP_400_BAD_REQUEST)
        from django.core.exceptions import ValidationError as DjangoValidationError
        from .erp_export import get_ledger_expenses_queryset, import_erp_references_csv
        try:
            result = import_erp_references_csv(
                uploaded_file,
                get_ledger_expenses_queryset(ledger),
                extra_period_dates=[
                    ledger.created_at.date() if ledger.created_at else None,
                    ledger.ledger_group.paid_at.date() if ledger.ledger_group and ledger.ledger_group.paid_at else None,
                ],
            )
            return Response(result, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    def perform_destroy(self, instance):
        user = self.request.user
        role_name = (user.role.role_name.lower() if hasattr(
            user, 'role') and user.role else '') if user else ''
        user_groups_lower = [g.lower().strip() for g in user.groups.values_list(
            'name', flat=True)] if user else []
        if role_name in ('management', 'management team') or 'management' in user_groups_lower:
            raise exceptions.PermissionDenied(
                {'detail': 'Management role is view-only.'})

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            LedgerService.delete_ledger(
                ledger_id=instance.pk,
                actor=user,
                ip_address=self.request.META.get('REMOTE_ADDR')
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})


class ApprovalWorkflowViewSet(viewsets.ModelViewSet):
    queryset = ApprovalWorkflow.objects.all()
    serializer_class = ApprovalWorkflowSerializer


class ApprovalStepViewSet(viewsets.ModelViewSet):
    queryset = ApprovalStep.objects.all()
    serializer_class = ApprovalStepSerializer


class ApprovalInstanceViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ApprovalInstance.objects.all()
    serializer_class = ApprovalInstanceSerializer
    pagination_class = FinancePagination

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return ApprovalInstance.objects.none()

        # Expenses of unapproved emergency tickets are not up for approval yet.
        queryset = exclude_drafts(queryset, ticket_field='expense__ticket')
        queryset = self._with_relations(queryset)

        my_role_only = self.request.query_params.get("assigned_to_me")
        if my_role_only is not None and my_role_only.lower() in ('true', '1', 'yes'):
            if user.is_superuser:
                return queryset

            from django.db.models import Q
            q_filter = Q(step__assigned_users=user)
            if hasattr(user, 'role') and user.role:
                q_filter |= Q(step__assigned_role=user.role)

            try:
                from guardian.shortcuts import get_objects_for_user
                claim_pks = get_objects_for_user(
                    user, 'finance.approve_workerclaim', accept_global_perms=False).values_list('pk', flat=True)
                if claim_pks:
                    q_filter |= Q(claim_id__in=claim_pks)

                expense_pks = get_objects_for_user(
                    user, 'finance.approve_expense', accept_global_perms=False).values_list('pk', flat=True)
                if expense_pks:
                    q_filter |= Q(expense_id__in=expense_pks)

                ledger_pks = get_objects_for_user(
                    user, 'finance.approve_ledger', accept_global_perms=False).values_list('pk', flat=True)
                if ledger_pks:
                    q_filter |= Q(ledger_id__in=ledger_pks)
            except Exception:
                pass

            if user.has_perm('finance.approve_workerclaim'):
                q_filter |= Q(claim__isnull=False)
            if user.has_perm('finance.approve_expense'):
                q_filter |= Q(expense__isnull=False)
            if user.has_perm('finance.approve_ledger'):
                q_filter |= Q(ledger__isnull=False)

            queryset = queryset.filter(q_filter).distinct()

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            queryset = queryset.filter(created_at__date__gte=from_date)

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            queryset = queryset.filter(created_at__date__lte=to_date)

        return queryset.order_by('-created_at', '-instance_id')

    @staticmethod
    def _with_relations(queryset):
        """
        Load everything ApprovalInstanceSerializer reads in bulk. Any relation missing
        here costs a query per row, and a slow list can exceed the IIS proxy timeout.
        """
        history = ApprovalInstance.objects.select_related(
            'step', 'step__assigned_role', 'action_by').prefetch_related('step__assigned_users')
        ticket_summary = (
            'ticket__store', 'ticket__department', 'ticket__status',
            'ticket__nature__sub_department__department')
        user_summary = (
            'role', 'sub_departments',
            'preferred_collection_store__area', 'secondary_collection_store__area')
        ledger_lookups = [
            f'{path}__{field}'
            for path in ('ledger__bundles', 'ledger__bundles__expenses', 'ledger__expenses')
            for field in ticket_summary + tuple(f'worker__{f}' for f in user_summary)
        ] + [
            f'{path}__added_by__{field}'
            for path in ('ledger__bundles__expenses', 'ledger__expenses')
            for field in user_summary
        ]
        return queryset.select_related(
            'step', 'step__workflow', 'step__assigned_role', 'action_by', 'action_by__role',
            'claim', 'claim__worker', 'claim__ticket', 'claim__ticket__store',
            'ledger', 'ledger__ledger_group', 'ledger__store',
            'expense', 'expense__worker', 'expense__ticket', 'expense__ticket__store', 'expense__expense_type', 'expense__responsible_store'
        ).prefetch_related(
            'step__assigned_users',
            'step__workflow__steps__assigned_role',
            'step__workflow__steps__assigned_users',
            'claim__expenses__receipts',
            'claim__expenses__expense_type',
            'claim__expenses__ticket__store',
            'claim__expenses__responsible_store',
            'claim__expenses__worker',
            'ledger__bundles__expenses__receipts',
            'ledger__bundles__expenses__expense_type',
            'ledger__bundles__expenses__responsible_store',
            'ledger__expenses__receipts',
            'ledger__expenses__expense_type',
            'ledger__expenses__responsible_store',
            *ledger_lookups,
            'expense__receipts',
            'expense__ticket__attachments',
            Prefetch('claim__approval_instances', queryset=history),
            Prefetch('ledger__approval_instances', queryset=history),
            Prefetch('expense__approval_instances', queryset=history),
        )

    @action(detail=True, methods=['post'], url_path='action')
    def action_step(self, request, pk=None):
        # 'APPROVED', 'REJECTED', 'REWORK'
        action_name = request.data.get('action')
        comments = request.data.get('comments')
        ledger_group_id = request.data.get('ledger_group_id')
        new_group_name = request.data.get(
            'new_group_name') or request.data.get('new_ledger_group_name')
        mark_as_credit = _parse_optional_bool(request.data.get('mark_as_credit'))
        credit_assigned_to = request.data.get('credit_assigned_to')
        vendor = request.data.get('vendor')
        if action_name == 'APPROVED':
            _require_vendor_for_credit(mark_as_credit, vendor)

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            # 1. Look up directly by ApprovalInstance primary key
            target_instance = ApprovalInstance.objects.filter(pk=pk).first()

            # 2. If not found, pk may be a claim_id, expense_id, or ledger_id
            if not target_instance:
                target_instance = (
                    ApprovalInstance.objects.filter(claim_id=pk, status='Pending').order_by('created_at').first() or
                    ApprovalInstance.objects.filter(expense_id=pk, status='Pending').order_by('created_at').first() or
                    ApprovalInstance.objects.filter(
                        ledger_id=pk, status='Pending').order_by('created_at').first()
                )

            # 3. If still not found, check if a WorkerClaim, Expense, or Ledger exists in review that needs workflow initialization
            if not target_instance:
                bundle = WorkerClaim.objects.filter(
                    pk=pk, status__in=['In Review', 'Submitted']).first()
                if bundle:
                    target_instance = ApprovalService.start_workflow(
                        bundle, request.user, ip_address=request.META.get('REMOTE_ADDR'))
                else:
                    exp = Expense.objects.filter(pk=pk, approved=False).first()
                    if exp:
                        target_instance = ApprovalService.start_workflow(
                            exp, request.user, ip_address=request.META.get('REMOTE_ADDR'))

            if not target_instance:
                raise exceptions.NotFound(
                    {'detail': f'Approval instance #{pk} not found.'})

            instance = ApprovalService.action_step(
                instance_id=target_instance.instance_id,
                actor=request.user,
                action=action_name,
                comments=comments,
                ledger_group_id=ledger_group_id,
                new_group_name=new_group_name,
                mark_as_credit=mark_as_credit,
                credit_assigned_to=credit_assigned_to,
                ip_address=request.META.get('REMOTE_ADDR'),
                vendor=vendor,
            )
            act_inst = instance or target_instance
            if act_inst:
                try:
                    act_inst.refresh_from_db()
                except Exception:
                    pass

            claim_id = getattr(act_inst, 'claim_id', None)
            ledger_id = getattr(act_inst, 'ledger_id', None)
            expense_id = getattr(act_inst, 'expense_id', None)

            is_bundle = claim_id is not None
            is_ledger = ledger_id is not None
            is_expense = expense_id is not None

            bundle_data = None
            ledger_data = None
            expense_data = None
            all_completed = False

            if is_bundle and act_inst and act_inst.claim:
                act_inst.claim.refresh_from_db()
                all_completed = act_inst.claim.status == 'Approved'
                bundle_data = WorkerClaimSerializer(
                    act_inst.claim, context={'request': request}).data
            elif is_ledger and act_inst and act_inst.ledger:
                act_inst.ledger.refresh_from_db()
                all_completed = act_inst.ledger.status == 'Approved'
                ledger_data = LedgerSerializer(act_inst.ledger, context={
                                               'request': request}).data
            elif is_expense and act_inst and act_inst.expense:
                act_inst.expense.refresh_from_db()
                all_completed = act_inst.expense.approved
                expense_data = ExpenseSerializer(act_inst.expense, context={
                                                 'request': request}).data

            status_val = 'Approved' if all_completed else 'In Review'
            if is_bundle and act_inst and act_inst.claim:
                status_val = act_inst.claim.status
            elif is_ledger and act_inst and act_inst.ledger:
                status_val = act_inst.ledger.status

            return Response({
                'instance': ApprovalInstanceSerializer(act_inst).data if act_inst else None,
                'bundle': bundle_data,
                'ledger': ledger_data,
                'expense': expense_data,
                'all_completed': all_completed,
                'status': status_val
            }, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})


class AuditEventViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditEvent.objects.all().select_related(
        'actor', 'actor__role').order_by('-timestamp')
    serializer_class = AuditEventSerializer
    pagination_class = FinancePagination

    def get_queryset(self):
        queryset = super().get_queryset()
        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            queryset = queryset.filter(timestamp__date__gte=from_date)

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            queryset = queryset.filter(timestamp__date__lte=to_date)
        return queryset


def _is_administrator_user(user):
    if not user or user.is_anonymous:
        return False
    if getattr(user, 'is_superuser', False):
        return True
    role_obj = getattr(user, 'role', None)
    role_name = (
        role_obj.role_name.lower().strip()
        if role_obj and getattr(role_obj, 'role_name', None)
        else ''
    )
    return role_name in ('administrator', 'admin')


def _extract_and_validate_receipt_image(request):
    import os

    receipt_image = request.FILES.get('receipt_image')
    if not receipt_image:
        raw_receipt = request.data.get('receipt_image')
        if raw_receipt and hasattr(raw_receipt, 'read'):
            receipt_image = raw_receipt

    if receipt_image:
        allowed_exts = {'.jpg', '.jpeg', '.png',
                        '.webp', '.gif', '.bmp', '.heic', '.heif'}
        _, ext = os.path.splitext(getattr(receipt_image, 'name', '') or '')
        content_type = (
            getattr(receipt_image, 'content_type', '') or '').lower()
        if not (content_type.startswith('image/') or ext.lower() in allowed_exts):
            raise exceptions.ValidationError(
                {'detail': 'Receipt upload must be a valid image file.'})

    return receipt_image


def _parse_optional_pk(value, field_name):
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise exceptions.ValidationError({'detail': f'Invalid {field_name}.'})


class PaymentViewSet(viewsets.ModelViewSet):
    queryset = Payment.objects.all().select_related(
        'paid_by', 'paid_by__role', 'collected_by', 'collected_by__role', 'claim', 'ledger', 'expense',
        'cash_office', 'cash_office__area', 'verified_otp'
    ).order_by('-paid_at', '-payment_id')
    serializer_class = PaymentSerializer
    pagination_class = FinancePagination

    def get_queryset(self):
        queryset = super().get_queryset()
        user = getattr(self.request, 'user', None)
        is_scoped_co, is_main_co, user_store_ids = classify_cash_officer_scope(
            user)
        if is_scoped_co and not is_main_co:
            allocated_claim_ids = list(
                get_cash_officer_allocated_claims_qs(
                    user, user_store_ids).values_list('claim_id', flat=True)
            )
            q_pay = Q(paid_by=user) | Q(claim_id__in=allocated_claim_ids)
            if user_store_ids:
                q_pay |= Q(cash_office_id__in=user_store_ids)
            queryset = queryset.filter(q_pay).distinct()

        from_date = self.request.query_params.get(
            "from_date") or self.request.query_params.get("date_from")
        if from_date:
            queryset = queryset.filter(paid_at__date__gte=from_date)

        to_date = self.request.query_params.get(
            "to_date") or self.request.query_params.get("date_to")
        if to_date:
            queryset = queryset.filter(paid_at__date__lte=to_date)
        return queryset

    @staticmethod
    def _resolve_target_for_receipt(payment_id=None, bundle_id=None, ledger_id=None, for_delete=False):
        """
        Resolve matching Payment rows and optional WorkerClaim / Ledger target under row locks.
        """
        bundle = None
        ledger = None
        payments = []

        if payment_id is not None:
            payment = Payment.objects.select_for_update().filter(pk=payment_id).first()
            if not payment:
                raise exceptions.ValidationError(
                    {'detail': f'Payment #{payment_id} not found.'})
            payments = [payment]
        elif bundle_id is not None:
            bundle = WorkerClaim.objects.select_for_update().filter(pk=bundle_id).first()
            if not bundle:
                raise exceptions.ValidationError(
                    {'detail': f'Bundle #{bundle_id} not found.'})
            direct = list(
                Payment.objects.select_for_update()
                .filter(claim=bundle)
                .order_by('-paid_at', '-payment_id')
            )
            parent_ledger_ids = list(
                bundle.ledgers.values_list('ledger_id', flat=True))
            if for_delete:
                direct_with_receipt = [
                    p for p in direct if getattr(p, 'receipt_image', None)]
                if direct_with_receipt:
                    payments = direct_with_receipt
                elif parent_ledger_ids:
                    ledger_payments = list(
                        Payment.objects.select_for_update()
                        .filter(ledger_id__in=parent_ledger_ids)
                        .order_by('-paid_at', '-payment_id')
                    )
                    payments = [p for p in ledger_payments if getattr(
                        p, 'receipt_image', None)]
            else:
                if direct:
                    payments = direct
                elif parent_ledger_ids:
                    ledger_payments = list(
                        Payment.objects.select_for_update()
                        .filter(ledger_id__in=parent_ledger_ids)
                        .order_by('-paid_at', '-payment_id')
                    )
                    # Reuse single-bundle ledger payment directly instead of inserting another row
                    if ledger_payments and ledger_payments[0].ledger and ledger_payments[0].ledger.bundles.count() <= 1:
                        payments = ledger_payments
        elif ledger_id is not None:
            ledger = Ledger.objects.select_for_update().filter(pk=ledger_id).first()
            if not ledger:
                raise exceptions.ValidationError(
                    {'detail': f'Ledger #{ledger_id} not found.'})
            direct = list(
                Payment.objects.select_for_update()
                .filter(ledger=ledger)
                .order_by('-paid_at', '-payment_id')
            )
            if for_delete:
                direct_with_receipt = [
                    p for p in direct if getattr(p, 'receipt_image', None)]
                if direct_with_receipt:
                    payments = direct_with_receipt
                else:
                    bundle_ids = list(
                        ledger.bundles.values_list('claim_id', flat=True))
                    if bundle_ids:
                        claim_payments = list(
                            Payment.objects.select_for_update()
                            .filter(claim_id__in=bundle_ids)
                            .order_by('-paid_at', '-payment_id')
                        )
                        payments = [p for p in claim_payments if getattr(
                            p, 'receipt_image', None)]
            else:
                payments = direct
        else:
            raise exceptions.ValidationError(
                {'detail': 'Must provide payment_id, bundle_id, or ledger_id.'})

        return payments, bundle, ledger

    @action(detail=False, methods=['post'], url_path='process-payment')
    def process_payment(self, request):
        user = request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(
            user, 'role') and user.role else '') if user else ''
        amount_paid = request.data.get('amount_paid')
        bundle_id = request.data.get('bundle_id')
        ledger_id = request.data.get('ledger_id')
        expense_id = request.data.get('expense_id')

        has_specific_perm = False
        if bundle_id:
            has_specific_perm = user.has_perm('finance.single_payment_process')
        elif ledger_id:
            has_specific_perm = (
                user.has_perm('finance.bulk_payment_process') or
                user.has_perm('finance.bulk_payment_processs')
            )

        is_cash_office = (
            has_specific_perm or
            role_name in ('cash office', 'cash officer', 'cashier') or
            user.has_perm('finance.single_payment_process') or
            user.has_perm('finance.bulk_payment_process') or
            user.has_perm('finance.bulk_payment_processs') or
            user.has_perm('finance.pay_ledger') or
            user.has_perm('finance.pay_ledger_group') or
            user.has_perm('finance.settle_cash_ledger') or
            user.is_superuser or
            role_name in ('administrator', 'admin')
        )
        if not is_cash_office:
            return Response(
                {'detail': 'Permission denied. Only Cash Office role or authorized payment officers can disburse cash settlement.'},
                status=status.HTTP_403_FORBIDDEN
            )
        remarks = request.data.get('remarks')
        recipient_name = request.data.get('recipient_name')
        otp_code = request.data.get('otp_code') or request.data.get('otp')
        collector_id = request.data.get('collector_id')
        receipt_image = _extract_and_validate_receipt_image(request)

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            payment = PaymentService.process_payment(
                actor=request.user,
                payment_method='Cash',
                amount_paid=amount_paid,
                bundle_id=bundle_id,
                ledger_id=ledger_id,
                expense_id=expense_id,
                remarks=remarks,
                recipient_name=recipient_name,
                receipt_image=receipt_image,
                otp_code=otp_code,
                collector_id=collector_id,
                ip_address=request.META.get('REMOTE_ADDR')
            )
            return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})

    @action(detail=False, methods=['post'], url_path='upload-receipt')
    def upload_receipt(self, request):
        if not _is_administrator_user(request.user):
            return Response(
                {'detail': 'Permission denied. Only Administrator users can upload or replace settlement receipts.'},
                status=status.HTTP_403_FORBIDDEN
            )

        receipt_image = _extract_and_validate_receipt_image(request)
        if not receipt_image:
            raise exceptions.ValidationError(
                {'detail': 'Please select a valid signed receipt image to upload.'})

        payment_id = _parse_optional_pk(
            request.data.get('payment_id'), 'payment_id')
        bundle_id = _parse_optional_pk(
            request.data.get('bundle_id'), 'bundle_id')
        ledger_id = _parse_optional_pk(
            request.data.get('ledger_id'), 'ledger_id')

        from django.db import transaction

        with transaction.atomic():
            payments, bundle, ledger = self._resolve_target_for_receipt(
                payment_id=payment_id,
                bundle_id=bundle_id,
                ledger_id=ledger_id,
                for_delete=False,
            )

            if payments:
                target_payment = payments[0]
                for existing in payments:
                    if getattr(existing, 'receipt_image', None):
                        existing.receipt_image.delete(save=False)
                        if existing.pk != target_payment.pk:
                            existing.receipt_image = None
                            existing.save(update_fields=['receipt_image'])
                target_payment.receipt_image = receipt_image
                target_payment.save(update_fields=['receipt_image'])
            elif bundle is not None:
                if bundle.status != 'Paid':
                    raise exceptions.ValidationError({
                        'detail': f"Cannot attach settlement receipt to Bundle #{bundle.claim_id} because its status is '{bundle.status}'."
                    })
                has_parent_payment = Payment.objects.filter(
                    ledger__in=bundle.ledgers.all()).exists()
                recipient_name = (
                    (bundle.worker.get_full_name() or bundle.worker.username)
                    if bundle.worker else None
                )
                target_payment = Payment.objects.create(
                    claim=bundle,
                    amount_paid=Decimal(
                        '0.000') if has_parent_payment else bundle.total_claimed_amount,
                    payment_method='Cash',
                    recipient_name=recipient_name,
                    paid_by=request.user,
                    receipt_image=receipt_image,
                    remarks=f"Signed receipt uploaded by Administrator for Bundle #{bundle.claim_id}",
                )
            elif ledger is not None:
                if ledger.status != 'Paid':
                    raise exceptions.ValidationError({
                        'detail': f"Cannot attach settlement receipt to Ledger #{ledger.ledger_id} because its status is '{ledger.status}'."
                    })
                recipient_name = (
                    (ledger.created_by.get_full_name()
                     or ledger.created_by.username)
                    if getattr(ledger, 'created_by', None) else None
                )
                target_payment = Payment.objects.create(
                    ledger=ledger,
                    amount_paid=ledger.total_amount,
                    payment_method='Cash',
                    recipient_name=recipient_name,
                    paid_by=request.user,
                    receipt_image=receipt_image,
                    remarks=f"Signed receipt uploaded by Administrator for Ledger #{ledger.ledger_id}",
                )

            receipt_url = target_payment.receipt_image.url if target_payment.receipt_image else None
            entity_name = 'WorkerClaim' if target_payment.claim_id else (
                'Ledger' if target_payment.ledger_id else 'Payment')
            entity_id = target_payment.claim_id or target_payment.ledger_id or target_payment.payment_id
            create_audit_event(
                entity_name,
                entity_id,
                'RECEIPT_UPLOADED',
                actor=request.user,
                payload={
                    'payment_id': target_payment.payment_id,
                    'receipt_image': receipt_url,
                },
                ip_address=request.META.get('REMOTE_ADDR'),
            )

        data = PaymentSerializer(target_payment).data
        data['payment_receipt_image'] = receipt_url
        return Response(data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post', 'delete'], url_path='delete-receipt')
    def delete_receipt(self, request):
        if not _is_administrator_user(request.user):
            return Response(
                {'detail': 'Permission denied. Only Administrator users can delete settlement receipts.'},
                status=status.HTTP_403_FORBIDDEN
            )

        req_data = request.data if isinstance(
            getattr(request, 'data', None), dict) else {}

        def _get_param(name):
            val = req_data.get(name)
            return val if val not in (None, '') else request.query_params.get(name)

        payment_id = _parse_optional_pk(_get_param('payment_id'), 'payment_id')
        bundle_id = _parse_optional_pk(_get_param('bundle_id'), 'bundle_id')
        ledger_id = _parse_optional_pk(_get_param('ledger_id'), 'ledger_id')

        from django.db import transaction

        with transaction.atomic():
            payments, bundle, ledger = self._resolve_target_for_receipt(
                payment_id=payment_id,
                bundle_id=bundle_id,
                ledger_id=ledger_id,
                for_delete=True,
            )

            deleted_payment_ids = []
            for p in payments:
                if getattr(p, 'receipt_image', None):
                    p.receipt_image.delete(save=False)
                    p.receipt_image = None
                    p.save(update_fields=['receipt_image'])
                    deleted_payment_ids.append(p.payment_id)

            entity_name = 'WorkerClaim' if bundle else (
                'Ledger' if ledger else 'Payment')
            entity_id = (
                (bundle.claim_id if bundle else None)
                or (ledger.ledger_id if ledger else None)
                or payment_id
            )
            create_audit_event(
                entity_name,
                entity_id,
                'RECEIPT_DELETED',
                actor=request.user,
                payload={
                    'deleted_count': len(deleted_payment_ids),
                    'payment_ids': deleted_payment_ids,
                },
                ip_address=request.META.get('REMOTE_ADDR'),
            )

        return Response(
            {
                'deleted_count': len(deleted_payment_ids),
                'receipt_image': None,
                'payment_receipt_image': None,
                'claim_id': bundle_id,
                'ledger_id': ledger_id,
                'payment_id': payment_id,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['post'], url_path='revert-payment')
    def revert_payment(self, request):
        if not _is_administrator_user(request.user):
            return Response(
                {'detail': 'Permission denied. Only Administrator users can revert settled payments.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        bundle_id = _parse_optional_pk(
            request.data.get('bundle_id'), 'bundle_id')
        if not bundle_id:
            raise exceptions.ValidationError(
                {'detail': 'bundle_id is required.'})

        reason = (request.data.get('reason') or request.data.get(
            'remarks') or '').strip() or None

        from django.core.exceptions import ValidationError as DjangoValidationError

        try:
            bundle = PaymentService.revert_bundle_payment(
                bundle_id=bundle_id,
                actor=request.user,
                reason=reason,
                ip_address=request.META.get('REMOTE_ADDR'),
            )
            fresh_bundle = (
                WorkerClaim.objects.select_related(
                    'worker', 'worker__role', 'worker__preferred_collection_store', 'worker__secondary_collection_store',
                    'submitted_by', 'approved_by', 'assigned_cash_office', 'assigned_cash_office__area',
                    'assigned_cash_officer', 'assigned_cash_officer__role', 'last_transferred_by',
                    'ticket', 'ticket__store'
                )
                .prefetch_related(
                    'expenses__receipts', 'ledgers__ledger_group', 'payments', 'payments__cash_office',
                    'approval_instances', 'transfer_logs__to_cash_office', 'transfer_logs__to_cash_officer',
                    'payment_otps__cash_office', 'payment_otps__cash_officer',
                )
                .filter(pk=bundle.pk)
                .first()
                or bundle
            )
            bundle_data = WorkerClaimSerializer(
                fresh_bundle,
                context={'request': request,
                         'pay_settings': PaymentSettings.get_settings()},
            ).data
            return Response(
                {
                    'status': 'success',
                    'message': f"Bundle #{bundle.claim_id} payment reverted back to Approved (Waiting in CO).",
                    'bundle': bundle_data,
                },
                status=status.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            msg = e.messages[0] if hasattr(
                e, 'messages') and e.messages else str(e)
            raise exceptions.ValidationError({'detail': msg})


def recalculate_reconciliation(instance):
    ticket = instance.ticket
    if not ticket:
        return

    all_expenses = ticket.expenses.filter(approved=True)
    all_worklogs = ticket.work_logs.all()

    labour_total = sum(wl.labour_amount for wl in all_worklogs)
    expense_total = sum(exp.amount for exp in all_expenses)

    if instance.labour_total is None or instance.labour_total == Decimal('0.00'):
        instance.labour_total = labour_total
    if instance.expense_total is None or instance.expense_total == Decimal('0.00'):
        instance.expense_total = expense_total
    if instance.material_total is None:
        instance.material_total = Decimal('0.00')

    instance.grand_total = instance.labour_total + \
        instance.expense_total + instance.material_total

    claimed_expenses = all_expenses.filter(is_claimed=True)
    claimed_worklogs = all_worklogs.filter(is_claimed=True)

    claimed_expense_total = sum(exp.amount for exp in claimed_expenses)
    claimed_labour_total = sum(wl.labour_amount for wl in claimed_worklogs)
    total_claimed_amount = claimed_expense_total + claimed_labour_total

    instance.claimed_labour_total = claimed_labour_total
    instance.claimed_expense_total = claimed_expense_total
    instance.total_claimed_amount = total_claimed_amount
    instance.net_payable_amount = max(
        Decimal('0.00'), instance.grand_total - total_claimed_amount)


class ReconciliationViewSet(viewsets.ModelViewSet):
    queryset = Reconciliation.objects.all()
    serializer_class = ReconciliationSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user
        if not user or user.is_anonymous:
            return Reconciliation.objects.none()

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

        return queryset

    def perform_create(self, serializer):
        instance = serializer.save()
        recalculate_reconciliation(instance)
        instance.save()

    def perform_update(self, serializer):
        instance = serializer.save()
        recalculate_reconciliation(instance)
        instance.save()


class LedgerBatchViewSet(viewsets.ModelViewSet):
    queryset = LedgerBatch.objects.all().prefetch_related('sub_departments__department')
    serializer_class = LedgerBatchSerializer

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return LedgerBatchWriteSerializer
        return LedgerBatchSerializer


class PaymentSettingsView(APIView):
    """
    Retrieves and updates singleton configurable PaymentSettings (OTP expiry, polling
    interval, default Cash Office store, digital receipt/signature rules, visibility mode).
    """

    def get(self, request):
        if not request.user or request.user.is_anonymous:
            return Response({'detail': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)
        pay_settings = PaymentSettings.get_settings()
        return Response(PaymentSettingsSerializer(pay_settings).data, status=status.HTTP_200_OK)

    def _update_settings(self, request, partial=True):
        user = request.user
        if not user or user.is_anonymous:
            return Response({'detail': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)
        if not _is_administrator_user(user) and not user.has_perm('finance.manage_payment_settings'):
            return Response(
                {'detail': 'Permission denied. Only Administrators or users with manage_payment_settings can update payment settings.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        pay_settings = PaymentSettings.get_settings()
        prev_default_store_id = pay_settings.default_collection_store_id

        serializer = PaymentSettingsSerializer(
            pay_settings, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save(updated_by=user)

        new_default_store_id = updated.default_collection_store_id
        sync_workers = request.data.get('sync_default_store_workers', True)
        if isinstance(sync_workers, str):
            sync_workers = sync_workers.strip().lower() in ('1', 'true', 'yes', 'on')

        if (
            new_default_store_id
            and sync_workers
            and (
                new_default_store_id != prev_default_store_id
                or 'default_collection_store' in request.data
            )
        ):
            from .services import sync_workers_main_cash_office
            sync_workers_main_cash_office(
                new_default_store_id,
                pay_settings=updated,
                sync_untransferred_bundles=True,
            )

        create_audit_event(
            'PaymentSettings',
            updated.settings_id,
            'SETTINGS_UPDATED',
            actor=user,
            payload={
                'default_collection_store': updated.default_collection_store_id,
                'otp_expiry_minutes': updated.otp_expiry_minutes,
                'otp_length': updated.otp_length,
                'max_otp_attempts': updated.max_otp_attempts,
                'worker_poll_interval_seconds': updated.worker_poll_interval_seconds,
                'require_otp_for_single_payment': updated.require_otp_for_single_payment,
                'auto_generate_receipt': updated.auto_generate_receipt,
                'require_signatures_for_auto_receipt': updated.require_signatures_for_auto_receipt,
                'enable_manual_receipt_upload': updated.enable_manual_receipt_upload,
                'cash_officer_visibility_mode': updated.cash_officer_visibility_mode,
                'strict_cash_officer_assignment': updated.strict_cash_officer_assignment,
                'allow_main_cash_office_override': updated.allow_main_cash_office_override,
                'allow_self_signature_setup': updated.allow_self_signature_setup,
                'enable_print_all_unsigned_slips': updated.enable_print_all_unsigned_slips,
                'enable_download_all_signed_slips': updated.enable_download_all_signed_slips,
            },
            ip_address=request.META.get('REMOTE_ADDR'),
        )
        return Response(PaymentSettingsSerializer(updated).data, status=status.HTTP_200_OK)

    def patch(self, request):
        return self._update_settings(request, partial=True)

    def put(self, request):
        return self._update_settings(request, partial=False)
