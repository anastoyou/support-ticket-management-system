import shutil
import tempfile
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import CustomUser, Role
from apps.finance.models import (
    ApprovalInstance, ApprovalStep, ApprovalWorkflow, Expense, ExpenseType,
)
from apps.finance.services import BundleService
from apps.maintenance.drafts import (
    ensure_creator_allocated, exclude_drafts, is_ticket_draft,
)
from apps.maintenance.models import (
    Allocation, Priority, Status, Ticket, WorkLog, WorkNature,
)
from apps.maintenance.utils import change_status
from apps.stores.models import Department, Store, SubDepartment


class EmergencyDraftTests(TestCase):
    """Work done on an unapproved (emergency) ticket stays a draft until approval."""

    def setUp(self):
        self.role_tech = Role.objects.create(role_name='Technician')
        self.role_store = Role.objects.create(role_name='Store Manager')
        self.tech = CustomUser.objects.create_user(
            username='draft_tech', password='pw', role=self.role_tech)
        self.store_user = CustomUser.objects.create_user(
            username='draft_store', password='pw', role=self.role_store)
        self.office = CustomUser.objects.create_superuser(
            username='draft_office', password='pw', email='office@example.invalid')

        self.store = Store.objects.create(
            store_id='DR-S1', store_name='Draft Store', short_code='DRS')
        self.dept = Department.objects.create(department_name='Draft Dept')
        self.priority = Priority.objects.create(
            priority_name='Normal', department=self.dept, level=1)
        self.subdept = SubDepartment.objects.create(
            sub_department_name='Draft Sub', department=self.dept)
        self.nature = WorkNature.objects.create(
            nature_name='Leak', sub_department=self.subdept, default_priority=self.priority)

        self.open = Status.objects.create(status_name='Open', order=2)
        self.in_progress = Status.objects.create(status_name='In Progress', order=4)
        self.completed = Status.objects.create(status_name='Completed', order=6)

        self.exp_type = ExpenseType.objects.create(
            department=self.dept, expense_name='Parts', approve_required=True)
        self.auto_type = ExpenseType.objects.create(
            department=self.dept, expense_name='Fuel', approve_required=False)

    def _ticket(self, status=None, created_by=None, **extra):
        return Ticket.objects.create(
            store=self.store, department=self.dept, nature=self.nature,
            priority=self.priority, status=status or self.open,
            title='Burst pipe', description='Emergency',
            created_by=created_by or self.tech, **extra)

    def _expense(self, ticket, expense_type=None, **extra):
        return Expense.objects.create(
            ticket=ticket, worker=self.tech, added_by=self.tech,
            expense_type=expense_type or self.exp_type,
            amount=Decimal('5.000'), expense_date=date(2026, 12, 20), **extra)

    # ---- what counts as a draft -------------------------------------------------

    def test_draft_rule(self):
        self.assertTrue(is_ticket_draft(self._ticket()))
        self.assertFalse(is_ticket_draft(self._ticket(status=self.in_progress)))
        # Older data: later status without approved_by still counts.
        self.assertFalse(is_ticket_draft(self._ticket(status=self.completed)))
        # Approved once, then moved back to Open: still counts.
        self.assertFalse(is_ticket_draft(self._ticket(approved_by=self.office)))

    def test_exclude_drafts_keeps_approved_and_ticketless_rows(self):
        draft = self._expense(self._ticket())
        counted = self._expense(self._ticket(status=self.in_progress))
        ticketless = self._expense(None)
        ids = set(exclude_drafts(Expense.objects.all()).values_list('pk', flat=True))
        self.assertNotIn(draft.pk, ids)
        self.assertIn(counted.pk, ids)
        self.assertIn(ticketless.pk, ids)

    def test_work_logs_on_draft_ticket_are_excluded(self):
        log = WorkLog.objects.create(
            ticket=self._ticket(), worker=self.tech, work_date=date(2026, 12, 20),
            hours=Decimal('2.00'), hourly_rate=Decimal('1.00'), labour_amount=Decimal('2.00'))
        self.assertFalse(exclude_drafts(WorkLog.objects.filter(pk=log.pk)).exists())

    # ---- auto-assignment ----------------------------------------------------------

    def test_technician_creator_is_allocated_once(self):
        ticket = self._ticket()
        self.assertIsNotNone(ensure_creator_allocated(ticket, self.tech))
        self.assertIsNone(ensure_creator_allocated(ticket, self.tech))
        self.assertEqual(Allocation.objects.filter(ticket=ticket, worker=self.tech).count(), 1)

    def test_no_allocation_for_store_staff_or_approved_ticket(self):
        self.assertIsNone(ensure_creator_allocated(
            self._ticket(created_by=self.store_user), self.store_user))
        self.assertIsNone(ensure_creator_allocated(
            self._ticket(status=self.in_progress), self.tech))
        # Someone else's ticket
        self.assertIsNone(ensure_creator_allocated(
            self._ticket(created_by=self.store_user), self.tech))

    def test_media_upload_on_normal_ticket_does_not_allocate(self):
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=media_root)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        ticket = self._ticket()
        client = APIClient()
        client.force_authenticate(self.tech)
        resp = client.post('/api/common/media/', {
            'ticket': ticket.ticket_id,
            'file_name': 'leak.jpg',
            'file_url': SimpleUploadedFile('leak.jpg', b'\xff\xd8\xff', content_type='image/jpeg'),
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(Allocation.objects.filter(ticket=ticket, worker=self.tech).exists())

    # ---- finance gates ----------------------------------------------------------

    def test_draft_expense_cannot_be_bundled(self):
        exp = self._expense(self._ticket(), expense_type=self.auto_type, approved=True)
        with self.assertRaises(ValidationError):
            BundleService.create_bundle(self.tech, [exp.pk], remarks='Week 51')

    def test_expense_list_hides_drafts_except_on_the_ticket(self):
        ticket = self._ticket()
        draft = self._expense(ticket)
        client = APIClient()
        client.force_authenticate(self.office)

        listed = client.get('/api/finance/expense/', {'page_size': 500}).data
        rows = listed['results'] if isinstance(listed, dict) else listed
        self.assertNotIn(draft.pk, [r['expense_id'] for r in rows])

        on_ticket = client.get('/api/finance/expense/', {'ticket': ticket.ticket_id}).data
        rows = on_ticket['results'] if isinstance(on_ticket, dict) else on_ticket
        self.assertEqual([r['expense_id'] for r in rows], [draft.pk])
        self.assertTrue(rows[0]['is_draft'])

    def test_draft_expense_cannot_be_approved(self):
        draft = self._expense(self._ticket())
        client = APIClient()
        client.force_authenticate(self.office)
        resp = client.post(f'/api/finance/expense/{draft.pk}/action/', {'action': 'APPROVED'}, format='json')
        self.assertEqual(resp.status_code, 400)
        draft.refresh_from_db()
        self.assertFalse(draft.approved)

    # ---- approval turns drafts into counted work ---------------------------------

    def test_approving_ticket_starts_held_back_expense_approvals(self):
        wf = ApprovalWorkflow.objects.create(name='Expense WF', entity_type='Expense')
        ApprovalStep.objects.create(workflow=wf, step_order=1, step_name='Office', is_final_step=True)
        ticket = self._ticket()
        Allocation.objects.create(ticket=ticket, worker=self.tech, planned_hours=0)

        client = APIClient()
        client.force_authenticate(self.tech)
        resp = client.post('/api/finance/expense/', {
            'ticket': ticket.ticket_id, 'worker': self.tech.pk,
            'expense_type': self.exp_type.pk, 'amount': '5.000',
            'expense_date': date.today().isoformat(), 'remarks': 'Pipe fitting',
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.content)
        expense_id = resp.data['expense_id']
        # Held back while the ticket is a draft.
        self.assertFalse(ApprovalInstance.objects.filter(expense_id=expense_id).exists())

        with self.captureOnCommitCallbacks(execute=True):
            change_status(ticket, self.in_progress, changed_by=self.office)

        ticket.refresh_from_db()
        self.assertEqual(ticket.approved_by, self.office)
        self.assertTrue(ApprovalInstance.objects.filter(
            expense_id=expense_id, status='Pending').exists())
        self.assertTrue(exclude_drafts(Expense.objects.filter(pk=expense_id)).exists())
