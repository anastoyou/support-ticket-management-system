"""
Emergency-ticket drafts.

A worker can raise a ticket in an emergency and start work before the office
approves it: upload media, log hours and add expenses. Those records are saved
on the server straight away, but while the ticket is unapproved they are
*drafts*: the dashboard, bundles, ledgers, approvals and reports leave them out.
Once office staff approve the ticket, the same records count with no copying.

A ticket is a draft while nobody has approved it (``approved_by`` is empty) and
its status is Open or Rejected. Tickets in any later status count even without
``approved_by``, which older data relies on.
"""
import logging

from django.db.models import Q

logger = logging.getLogger(__name__)

DRAFT_STATUS_NAMES = ('open', 'rejected')

AUTO_ALLOCATION_REMARK = 'Auto-assigned: raised this ticket as an emergency job.'


def _draft_status_q(prefix=''):
    q = Q()
    for name in DRAFT_STATUS_NAMES:
        q |= Q(**{f'{prefix}status__status_name__iexact': name})
    return q


def draft_ticket_q(prefix=''):
    """Q matching draft tickets. ``prefix`` reaches a ticket from another model, e.g. 'ticket__'."""
    return Q(**{f'{prefix}approved_by__isnull': True}) & _draft_status_q(prefix)


def draft_ticket_ids():
    """Subquery of the ids of draft tickets."""
    from .models import Ticket
    return Ticket.objects.filter(draft_ticket_q()).values('pk')


def exclude_drafts(queryset, ticket_field='ticket'):
    """
    Drop the rows of ``queryset`` whose ticket is a draft. Rows with no ticket stay.
    ``ticket_field`` is the path from the queryset's model to the ticket.
    """
    return queryset.exclude(**{f'{ticket_field}__in': draft_ticket_ids()})


def is_ticket_draft(ticket):
    if ticket is None or ticket.approved_by_id is not None:
        return False
    status = getattr(ticket, 'status', None)
    name = (getattr(status, 'status_name', '') or '').strip().lower()
    return name in DRAFT_STATUS_NAMES


def is_record_draft(record):
    """True when an expense or work log belongs to a draft ticket."""
    if not getattr(record, 'ticket_id', None):
        return False
    return is_ticket_draft(record.ticket)


DRAFT_BLOCK_MESSAGE = (
    "Expense #{id} belongs to ticket {wo}, which is not approved yet. "
    "It stays a draft until office staff approve the ticket."
)


def draft_block_message(expense):
    ticket = expense.ticket
    wo = (getattr(ticket, 'work_order_no', None) or f'#{expense.ticket_id}')
    return DRAFT_BLOCK_MESSAGE.format(id=expense.expense_id, wo=wo)


def is_technician(user):
    if not user or getattr(user, 'is_anonymous', True):
        return False
    role = getattr(user, 'role', None)
    return 'technician' in ((getattr(role, 'role_name', '') or '').lower())


def ensure_creator_allocated(ticket, user):
    """
    Allocate a technician to the draft ticket they raised, so they can see it
    (technicians only see tickets allocated to them) and log work on it.
    Returns the new allocation, or None when nothing was needed.
    """
    from .models import Allocation

    if ticket is None or not is_technician(user):
        return None
    if ticket.created_by_id != user.pk or not is_ticket_draft(ticket):
        return None
    allocation, created = Allocation.objects.get_or_create(
        ticket=ticket,
        worker=user,
        defaults={
            'assigned_by': user,
            'planned_hours': 0,
            'remarks': AUTO_ALLOCATION_REMARK,
        },
    )
    return allocation if created else None


def activate_ticket_drafts(ticket, actor=None):
    """
    Run when a draft ticket is approved: start the approval workflow for its
    expenses that need approval, which was held back while the ticket was a draft.
    """
    from apps.finance.models import ApprovalWorkflow, Expense
    from apps.finance.services import ApprovalService

    if not ApprovalWorkflow.objects.filter(entity_type='Expense', is_active=True).exists():
        return 0

    pending = (
        Expense.objects.filter(ticket=ticket, approved=False,
                               expense_type__approve_required=True)
        .exclude(approval_instances__status='Pending')
        .select_related('expense_type')
    )
    started = 0
    for expense in pending:
        try:
            ApprovalService.start_workflow(expense, actor or expense.added_by)
            started += 1
        except Exception:
            logger.exception(
                'Could not start the approval workflow for draft expense %s', expense.pk)
    return started
