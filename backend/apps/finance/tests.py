from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from decimal import Decimal
from django.core.exceptions import ValidationError

from apps.accounts.models import Role
from apps.stores.models import Department, Store, SubDepartment
from apps.maintenance.models import Ticket, Priority, Status, WorkNature
from apps.finance.models import (
    ExpenseType, Expense, WorkerClaim, LedgerGroup, Ledger,
    ApprovalWorkflow, ApprovalStep, ApprovalInstance, AuditEvent, Payment,
    PaymentSettings, BundleTransferLog, BundlePaymentOTP
)
from apps.finance.services import BundleService, LedgerService, ApprovalService, PaymentService

User = get_user_model()


class FinancialSystemTestCase(TestCase):
    def setUp(self):
        # Create roles
        self.role_admin, _ = Role.objects.get_or_create(
            role_name="Office Administrator")
        self.role_manager, _ = Role.objects.get_or_create(
            role_name="Store Manager")
        self.role_auditor, _ = Role.objects.get_or_create(
            role_name="Internal Auditor")
        self.role_cashier, _ = Role.objects.get_or_create(
            role_name="Cash Officer")

        # Create users
        self.worker = User.objects.create_user(
            username="tech_john", password="password123")
        self.office_user = User.objects.create_user(
            username="office_mary", password="password123", role=self.role_admin)
        self.manager_user = User.objects.create_user(
            username="mgr_sam", password="password123", role=self.role_manager)
        self.auditor_user = User.objects.create_user(
            username="audit_dan", password="password123", role=self.role_auditor)
        self.cashier_user = User.objects.create_user(
            username="cash_lisa", password="password123", role=self.role_cashier)

        # Department & Store
        self.dept = Department.objects.create(
            department_name="HVAC Maintenance")
        self.store = Store.objects.create(
            store_id="S001", store_name="Main Branch")

        # Expense Type
        self.exp_type = ExpenseType.objects.create(
            department=self.dept,
            expense_name="Spare Parts",
            required=True,
            approve_required=False
        )

        # Priority, Status, Subdept, WorkNature
        self.priority = Priority.objects.create(
            department=self.dept, priority_name="High", level=1)
        self.status = Status.objects.create(status_name="Open")
        self.subdept = SubDepartment.objects.create(
            department=self.dept, sub_department_name="AC Repairs")
        self.nature = WorkNature.objects.create(
            nature_name="Compressor Repair", sub_department=self.subdept, default_priority=self.priority)
        from apps.finance.models import LedgerBatch
        self.ledger_batch = LedgerBatch.objects.create(
            batch_name="AC Batch", active=True)
        self.ledger_batch.sub_departments.add(self.subdept)

        # Ticket
        self.ticket = Ticket.objects.create(
            work_order_no="WO-9001",
            title="AC Repair",
            department=self.dept,
            store=self.store,
            nature=self.nature,
            priority=self.priority,
            status=self.status,
            created_by=self.office_user,
            approved_by=self.office_user,  # approved: its expenses count
        )

        # Seed Workflow
        self.workflow = ApprovalWorkflow.objects.create(
            name="Bundle 2-Step Workflow",
            entity_type="Bundle",
            is_active=True
        )
        self.step1 = ApprovalStep.objects.create(
            workflow=self.workflow,
            step_order=1,
            step_name="Office Check",
            assigned_role=self.role_admin,
            is_final_step=False
        )
        self.step2 = ApprovalStep.objects.create(
            workflow=self.workflow,
            step_order=2,
            step_name="Manager Approval",
            assigned_role=self.role_manager,
            is_final_step=True
        )

    def test_full_financial_workflow(self):
        # 1. Create individual expenses
        exp1 = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            added_by=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("150.00"),
            expense_date="2026-09-20",
            approved=True
        )
        exp2 = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            added_by=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("250.00"),
            expense_date="2026-09-21",
            approved=True
        )

        # 2. Bundle expenses into WorkerClaim (Bundle)
        bundle = BundleService.create_bundle(
            worker=self.worker,
            expense_ids=[exp1.expense_id, exp2.expense_id],
            period_from="2026-09-01",
            period_to="2026-09-20",
            remarks="Weekly HVAC repair expenses",
            created_by=self.worker
        )

        exp1.refresh_from_db()
        exp2.refresh_from_db()
        self.assertEqual(bundle.total_claimed_amount, Decimal("400.00"))
        self.assertEqual(bundle.status, "Draft")
        self.assertTrue(exp1.is_claimed)
        self.assertTrue(exp2.is_claimed)

        # 3. Submit Bundle for Approval
        BundleService.submit_bundle(bundle.claim_id, actor=self.worker)
        bundle.refresh_from_db()
        self.assertEqual(bundle.status, "In Review")

        # Verify ApprovalInstance created for Step 1
        inst1 = ApprovalInstance.objects.filter(
            claim=bundle, status="Pending").first()
        self.assertIsNotNone(inst1)
        self.assertEqual(inst1.step, self.step1)

        # 4. Action Step 1 (Office Check) -> Approve
        ApprovalService.action_step(
            inst1.instance_id, actor=self.office_user, action="APPROVED", comments="Verified receipts")
        bundle.refresh_from_db()
        self.assertEqual(bundle.status, "In Review")

        # Verify ApprovalInstance created for Step 2
        inst2 = ApprovalInstance.objects.filter(
            claim=bundle, status="Pending").first()
        self.assertIsNotNone(inst2)
        self.assertEqual(inst2.step, self.step2)

        # 5. Action Step 2 (Manager Approval) -> Final Approve
        ApprovalService.action_step(
            inst2.instance_id, actor=self.manager_user, action="APPROVED", comments="Approved by Manager")
        bundle.refresh_from_db()
        self.assertEqual(bundle.status, "Approved")

        # 6. Group Approved Bundle into Ledger
        ledger_group = LedgerGroup.objects.create(
            group_name="September Batch A", created_by=self.office_user)
        ledgers = LedgerService.create_ledger(
            bundle_ids=[bundle.claim_id],
            created_by=self.office_user,
            ledger_group_id=ledger_group.ledger_group_id,
            remarks="Batch 1 September"
        )
        ledger = ledgers[0] if isinstance(ledgers, list) else ledgers
        self.assertEqual(ledger.total_amount, Decimal("400.00"))
        self.assertEqual(ledger.status, "Draft")

        # 7. Process Payment for Bundle (disable OTP/strict assignment for legacy end-to-end flow)
        from apps.finance.models import PaymentSettings
        pay_cfg = PaymentSettings.get_settings()
        pay_cfg.require_otp_for_single_payment = False
        pay_cfg.auto_generate_receipt = False
        pay_cfg.strict_cash_officer_assignment = False
        pay_cfg.save()

        payment = PaymentService.process_payment(
            actor=self.cashier_user,
            payment_method="Bank Transfer",
            amount_paid=Decimal("400.00"),
            bundle_id=bundle.claim_id,
            transaction_reference="TRX-100200"
        )

        bundle.refresh_from_db()
        self.assertEqual(bundle.status, "Paid")
        self.assertEqual(payment.amount_paid, Decimal("400.00"))

        # 8. Verify Audit Trail
        audit_events = AuditEvent.objects.filter(
            entity_name="WorkerClaim", entity_id=str(bundle.claim_id))
        self.assertTrue(audit_events.count() >= 4)

    def test_audit_event_immutability(self):
        audit = AuditEvent.objects.create(
            entity_name="WorkerClaim",
            entity_id="1",
            action="TEST_ACTION",
            actor=self.worker
        )
        # Attempting to modify must raise ValueError
        with self.assertRaises(ValueError):
            audit.action = "MODIFIED"
            audit.save()

        # Attempting to delete must raise ValueError
        with self.assertRaises(ValueError):
            audit.delete()

    def test_rejection_retains_expenses(self):
        exp = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("100.00"),
            expense_date="2026-09-20",
            approved=True
        )
        bundle = BundleService.create_bundle(
            worker=self.worker,
            expense_ids=[exp.expense_id],
            period_from="2026-09-01",
            period_to="2026-09-20",
            remarks="Test bundle remarks",
            created_by=self.worker
        )
        BundleService.submit_bundle(bundle.claim_id, actor=self.worker)

        inst = ApprovalInstance.objects.filter(
            claim=bundle, status="Pending").first()
        ApprovalService.action_step(
            inst.instance_id, actor=self.office_user, action="REJECTED", comments="Invalid receipt")

        bundle.refresh_from_db()
        exp.refresh_from_db()

        self.assertEqual(bundle.status, "Rejected")
        self.assertTrue(exp.is_claimed)
        self.assertEqual(exp.claim, bundle)

    def test_guardian_object_permission_and_user_assignment(self):
        from guardian.shortcuts import assign_perm
        from apps.accounts.models import CustomUser

        custom_approver = CustomUser.objects.create_user(
            username="custom_approver", password="password123", full_name="Custom Approver"
        )

        exp = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("80.00"),
            expense_date="2026-09-22",
            approved=True
        )
        bundle = BundleService.create_bundle(
            worker=self.worker,
            expense_ids=[exp.expense_id],
            period_from="2026-09-01",
            period_to="2026-09-20",
            remarks="Custom approver bundle",
            created_by=self.worker
        )
        BundleService.submit_bundle(bundle.claim_id, actor=self.worker)

        inst = ApprovalInstance.objects.filter(
            claim=bundle, status="Pending").first()

        # Step 1 without assignment should fail
        with self.assertRaises(ValidationError):
            ApprovalService.action_step(
                inst.instance_id, actor=custom_approver, action="APPROVED")

        # 1. Test direct user assignment to step
        self.step1.assigned_users.add(custom_approver)
        self.assertTrue(ApprovalService.can_user_action_step(
            custom_approver, self.step1, inst))

        # Action Step 1 successfully
        ApprovalService.action_step(
            inst.instance_id, actor=custom_approver, action="APPROVED", comments="Step 1 OK")

        # Step 2 is now pending
        inst2 = ApprovalInstance.objects.filter(
            claim=bundle, status="Pending").first()
        self.assertIsNotNone(inst2)

        # 2. Test Guardian object-level permission assignment for Step 2
        assign_perm('approve_workerclaim', custom_approver, bundle)
        self.assertTrue(ApprovalService.can_user_action_step(
            custom_approver, inst2.step, inst2))

        # Action Step 2 with Guardian permission
        ApprovalService.action_step(
            inst2.instance_id, actor=custom_approver, action="APPROVED", comments="Step 2 OK via Guardian")

        bundle.refresh_from_db()
        self.assertEqual(bundle.status, "Approved")


class ExpenseApiFlowTestCase(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.role_manager, _ = Role.objects.get_or_create(
            role_name="Store Manager")
        self.role_admin, _ = Role.objects.get_or_create(
            role_name="Office Administrator")

        self.worker = User.objects.create_user(
            username="worker_exp", password="password123")
        self.manager = User.objects.create_user(
            username="mgr_exp", password="password123", role=self.role_manager)
        self.office = User.objects.create_user(
            username="office_exp", password="password123", role=self.role_admin)

        self.dept = Department.objects.create(department_name="Electrical")
        self.store = Store.objects.create(
            store_id="S002", store_name="Branch Two")
        self.exp_type_req = ExpenseType.objects.create(
            department=self.dept,
            expense_name="Materials",
            required=False,
            approve_required=True,
        )
        self.exp_type_auto = ExpenseType.objects.create(
            department=self.dept,
            expense_name="Parking",
            required=False,
            approve_required=False,
        )
        self.priority = Priority.objects.create(
            department=self.dept, priority_name="Medium", level=2)
        self.status = Status.objects.create(status_name="Open")
        self.subdept = SubDepartment.objects.create(
            department=self.dept, sub_department_name="Wiring")
        self.nature = WorkNature.objects.create(
            nature_name="Socket Fix", sub_department=self.subdept, default_priority=self.priority
        )
        self.ticket = Ticket.objects.create(
            work_order_no="WO-9100",
            title="Socket Fix",
            department=self.dept,
            store=self.store,
            nature=self.nature,
            priority=self.priority,
            status=self.status,
            created_by=self.office,
            approved_by=self.office,  # approved: its expenses count
        )

        self.exp_wf = ApprovalWorkflow.objects.create(
            name="Expense 2-Step",
            entity_type="Expense",
            is_active=True,
        )
        self.step1 = ApprovalStep.objects.create(
            workflow=self.exp_wf,
            step_order=1,
            step_name="Manager Check",
            assigned_role=self.role_manager,
            is_final_step=False,
        )
        self.step2 = ApprovalStep.objects.create(
            workflow=self.exp_wf,
            step_order=2,
            step_name="Office Approval",
            assigned_role=self.role_admin,
            is_final_step=True,
        )

    def test_expense_status_flow_and_ticket_api(self):
        # 1. Create expense requiring approval
        self.client.force_authenticate(user=self.worker)
        res = self.client.post(
            "/api/finance/expense/",
            {
                "ticket": self.ticket.ticket_id,
                "worker": self.worker.pk,
                "expense_type": self.exp_type_req.expense_type_id,
                "amount": "12.500",
                "expense_date": timezone.localdate().isoformat(),
                "remarks": "Cable reel",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        exp_id = res.data["expense_id"]

        # Manager sees Pending Approval at Step 1 and actionable
        self.client.force_authenticate(user=self.manager)
        list_res = self.client.get(
            f"/api/finance/expense/?ticket={self.ticket.ticket_id}")
        self.assertEqual(list_res.status_code, 200)
        items = list_res.data["results"] if "results" in list_res.data else list_res.data
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status_display"], "Pending Approval")
        self.assertEqual(items[0]["current_step_name"], "Manager Check")
        self.assertTrue(items[0]["is_actionable_by_me"])
        self.assertFalse(items[0]["has_current_user_approved"])

        # Manager approves Step 1 -> moves to Step 2
        act1 = self.client.post(
            f"/api/finance/expense/{exp_id}/action/",
            {"action": "APPROVED", "comments": "Looks good"},
            format="json",
        )
        self.assertEqual(act1.status_code, 200)
        self.assertEqual(act1.data["expense"]
                         ["status_display"], "Pending Approval")
        self.assertEqual(act1.data["expense"]
                         ["current_step_name"], "Office Approval")
        self.assertTrue(act1.data["expense"]["has_current_user_approved"])
        self.assertFalse(act1.data["expense"]["is_actionable_by_me"])

        # Office Admin sees Step 2 actionable
        self.client.force_authenticate(user=self.office)
        list_res2 = self.client.get(
            f"/api/finance/expense/?ticket={self.ticket.ticket_id}")
        items2 = list_res2.data["results"] if "results" in list_res2.data else list_res2.data
        self.assertEqual(items2[0]["current_step_name"], "Office Approval")
        self.assertFalse(items2[0]["has_current_user_approved"])
        self.assertTrue(items2[0]["is_actionable_by_me"])

        # Office Admin requests Rework
        act2 = self.client.post(
            f"/api/finance/expense/{exp_id}/action/",
            {"action": "REWORK", "comments": "Upload clearer bill"},
            format="json",
        )
        self.assertEqual(act2.status_code, 200)
        self.assertEqual(act2.data["expense"]["status_display"], "Rework")
        self.assertEqual(act2.data["expense"]
                         ["reject_reason"], "Upload clearer bill")
        self.assertIsNone(act2.data["expense"]["current_step_name"])

        # Status filter for Rework returns it, Pending Approval does not
        rework_filter = self.client.get(
            "/api/finance/expense/?status=Rework").data
        rework_ids = [x["expense_id"] for x in (
            rework_filter["results"] if "results" in rework_filter else rework_filter)]
        self.assertIn(exp_id, rework_ids)

        pending_filter = self.client.get(
            "/api/finance/expense/?status=Pending%20Approval").data
        pending_ids = [x["expense_id"] for x in (
            pending_filter["results"] if "results" in pending_filter else pending_filter)]
        self.assertNotIn(exp_id, pending_ids)

        # Worker resubmits -> back to Step 1 Pending Approval, and Manager does NOT show has_current_user_approved from prior cycle
        self.client.force_authenticate(user=self.worker)
        sub_res = self.client.post(
            f"/api/finance/expense/{exp_id}/submit/", {}, format="json")
        self.assertEqual(sub_res.status_code, 200)
        self.assertEqual(sub_res.data["expense"]
                         ["status_display"], "Pending Approval")
        self.assertEqual(sub_res.data["expense"]
                         ["current_step_name"], "Manager Check")
        self.assertIsNone(sub_res.data["expense"]["reject_reason"])

        self.client.force_authenticate(user=self.manager)
        mgr_res = self.client.get(
            f"/api/finance/expense/?ticket={self.ticket.ticket_id}").data
        mgr_items = mgr_res["results"] if "results" in mgr_res else mgr_res
        self.assertFalse(mgr_items[0]["has_current_user_approved"])
        self.assertTrue(mgr_items[0]["is_actionable_by_me"])

        # Complete Step 1 and Step 2 -> Approved
        self.client.post(
            f"/api/finance/expense/{exp_id}/action/", {"action": "APPROVED"}, format="json")
        self.client.force_authenticate(user=self.office)
        act_final = self.client.post(
            f"/api/finance/expense/{exp_id}/action/", {"action": "APPROVED"}, format="json")
        self.assertEqual(act_final.status_code, 200)
        self.assertEqual(act_final.data["expense"]
                         ["status_display"], "Approved")

        # Also test auto-approved expense marked Paid -> status_display must be Paid
        exp_auto = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            added_by=self.worker,
            expense_type=self.exp_type_auto,
            amount=Decimal("2.000"),
            expense_date=timezone.localdate().isoformat(),
            approved=True,
            is_paid=True,
        )
        res_all = self.client.get(
            f"/api/finance/expense/?ticket={self.ticket.ticket_id}").data
        all_items = {x["expense_id"]: x for x in (
            res_all["results"] if "results" in res_all else res_all)}
        self.assertEqual(all_items[exp_auto.expense_id]
                         ["status_display"], "Paid")


class LedgerGroupBundleRemovalTestCase(TestCase):
    def setUp(self):
        from apps.finance.models import LedgerBatch

        self.role_super, _ = Role.objects.get_or_create(
            role_name="Administrator")
        self.role_office, _ = Role.objects.get_or_create(
            role_name="Office Administrator")

        self.admin_user = User.objects.create_user(
            username="super_admin_test", password="password123", role=self.role_super
        )
        self.office_user = User.objects.create_user(
            username="office_user_test", password="password123", role=self.role_office
        )
        self.worker = User.objects.create_user(
            username="tech_ledger_test", password="password123"
        )

        self.dept = Department.objects.create(department_name="Mechanical")
        self.store = Store.objects.create(
            store_id="S010", store_name="Test Store")
        self.exp_type = ExpenseType.objects.create(
            department=self.dept, expense_name="Parts", required=False, approve_required=False
        )
        self.priority = Priority.objects.create(
            department=self.dept, priority_name="Normal", level=1)
        self.status = Status.objects.create(status_name="Open")

        self.subdept1 = SubDepartment.objects.create(
            department=self.dept, sub_department_name="AC")
        self.subdept2 = SubDepartment.objects.create(
            department=self.dept, sub_department_name="Civil")
        self.batch1 = LedgerBatch.objects.create(
            batch_name="AC Batch", active=True)
        self.batch1.sub_departments.add(self.subdept1)
        self.batch2 = LedgerBatch.objects.create(
            batch_name="Civil Batch", active=True)
        self.batch2.sub_departments.add(self.subdept2)

        self.nature1 = WorkNature.objects.create(
            nature_name="AC Fix", sub_department=self.subdept1, default_priority=self.priority
        )
        self.nature2 = WorkNature.objects.create(
            nature_name="Wall Fix", sub_department=self.subdept2, default_priority=self.priority
        )
        self.ticket1 = Ticket.objects.create(
            work_order_no="WO-1001", title="AC", department=self.dept,
            store=self.store, nature=self.nature1, priority=self.priority,
            status=self.status, created_by=self.office_user,
            approved_by=self.office_user,  # approved: its expenses count
        )
        self.ticket2 = Ticket.objects.create(
            work_order_no="WO-1002", title="Civil", department=self.dept,
            store=self.store, nature=self.nature2, priority=self.priority,
            status=self.status, created_by=self.office_user,
            approved_by=self.office_user,  # approved: its expenses count
        )

    def _make_approved_bundle(self, ticket, amount_str):
        exp = Expense.objects.create(
            ticket=ticket, worker=self.worker, added_by=self.worker,
            expense_type=self.exp_type, amount=Decimal(amount_str),
            expense_date=timezone.localdate().isoformat(), approved=True
        )
        bundle = BundleService.create_bundle(
            worker=self.worker, expense_ids=[exp.expense_id],
            remarks="Test bundle", created_by=self.worker
        )
        bundle.status = "Approved"
        bundle.save(update_fields=["status"])
        return bundle

    def test_draft_group_with_stale_is_completed_allows_removing_bundle_and_resets_to_draft(self):
        b1 = self._make_approved_bundle(self.ticket1, "10.000")
        b2 = self._make_approved_bundle(self.ticket2, "20.000")
        group = LedgerGroup.objects.create(
            group_name="Group 10 Repro", created_by=self.admin_user)

        ledgers = LedgerService.create_ledger(
            bundle_ids=[
                b1.claim_id], created_by=self.admin_user, ledger_group_id=group.ledger_group_id
        )
        ledger1 = ledgers[0]
        ledger1.status = "Approved"
        ledger1.save(update_fields=["status"])
        group.is_completed = True
        group.completed_at = timezone.now()
        group.completed_by = self.admin_user
        group.save(update_fields=["is_completed",
                   "completed_at", "completed_by"])

        # Adding a bundle to the completed group resets existing non-paid batches to Draft and clears is_completed
        created2 = LedgerService.create_ledger(
            bundle_ids=[
                b2.claim_id], created_by=self.admin_user, ledger_group_id=group.ledger_group_id
        )
        ledger2 = created2[0]
        group.refresh_from_db()
        ledger1.refresh_from_db()
        self.assertFalse(group.is_completed)
        self.assertEqual(ledger1.status, "Draft")
        self.assertEqual(ledger2.status, "Draft")

        # Even if stale is_completed=True existed on a Draft group, removal succeeds and resets group to Draft
        group.is_completed = True
        group.save(update_fields=["is_completed"])

        LedgerService.remove_bundle_from_group(
            group.ledger_group_id, b2.claim_id, actor=self.admin_user)
        group.refresh_from_db()
        ledger1.refresh_from_db()
        self.assertFalse(group.is_completed)
        self.assertFalse(Ledger.objects.filter(pk=ledger2.ledger_id).exists())
        self.assertEqual(ledger1.status, "Draft")
        self.assertEqual(group.total_amount, Decimal("10.000"))

    def test_admin_removing_bundle_from_completed_approved_group_resets_all_to_draft(self):
        b1 = self._make_approved_bundle(self.ticket1, "15.000")
        b2 = self._make_approved_bundle(self.ticket1, "25.000")
        b3 = self._make_approved_bundle(self.ticket2, "30.000")
        group = LedgerGroup.objects.create(
            group_name="Approved Group", created_by=self.admin_user)

        ledgers = LedgerService.create_ledger(
            bundle_ids=[b1.claim_id, b2.claim_id, b3.claim_id],
            created_by=self.admin_user,
            ledger_group_id=group.ledger_group_id
        )
        for lg in ledgers:
            lg.status = "Approved"
            lg.save(update_fields=["status"])
        group.is_completed = True
        group.completed_at = timezone.now()
        group.completed_by = self.admin_user
        group.save(update_fields=["is_completed",
                   "completed_at", "completed_by"])

        # Non-admin cannot remove bundle from completed group
        with self.assertRaises(ValidationError):
            LedgerService.remove_bundle_from_group(
                group.ledger_group_id, b1.claim_id, actor=self.office_user)

        # Administrator removes b1 -> clears is_completed and resets all non-paid ledgers to Draft
        LedgerService.remove_bundle_from_group(
            group.ledger_group_id, b1.claim_id, actor=self.admin_user)
        group.refresh_from_db()
        self.assertFalse(group.is_completed)
        self.assertIsNone(group.completed_at)
        self.assertEqual(group.total_amount, Decimal("55.000"))
        for lg in group.ledgers.all():
            self.assertEqual(lg.status, "Draft")

    def test_paid_group_cannot_have_bundle_removed_even_by_admin(self):
        b1 = self._make_approved_bundle(self.ticket1, "10.000")
        b2 = self._make_approved_bundle(self.ticket1, "15.000")
        group = LedgerGroup.objects.create(
            group_name="Paid Group", created_by=self.admin_user
        )
        ledgers = LedgerService.create_ledger(
            bundle_ids=[
                b1.claim_id, b2.claim_id], created_by=self.admin_user, ledger_group_id=group.ledger_group_id
        )
        ledgers[0].status = "Paid"
        ledgers[0].save(update_fields=["status"])
        group.is_completed = True
        group.is_paid = True
        group.save(update_fields=["is_completed", "is_paid"])

        with self.assertRaises(ValidationError):
            LedgerService.remove_bundle_from_group(
                group.ledger_group_id, b1.claim_id, actor=self.admin_user)
        with self.assertRaises(ValidationError):
            LedgerService.remove_bundle(
                ledgers[0].ledger_id, b1.claim_id, actor=self.admin_user)

    def test_admin_removing_bundle_from_in_review_group_resets_to_draft(self):
        b1 = self._make_approved_bundle(self.ticket1, "12.000")
        b2 = self._make_approved_bundle(self.ticket2, "18.000")
        group = LedgerGroup.objects.create(
            group_name="In Review Group", created_by=self.office_user)
        ledgers = LedgerService.create_ledger(
            bundle_ids=[
                b1.claim_id, b2.claim_id], created_by=self.office_user, ledger_group_id=group.ledger_group_id
        )
        for lg in ledgers:
            lg.status = "In Review"
            lg.save(update_fields=["status"])

        LedgerService.remove_bundle_from_group(
            group.ledger_group_id, b2.claim_id, actor=self.admin_user)
        group.refresh_from_db()
        ledgers[0].refresh_from_db()
        self.assertFalse(group.is_completed)
        self.assertEqual(ledgers[0].status, "Draft")
        self.assertEqual(group.total_amount, Decimal("12.000"))

    def test_any_user_removing_draft_bundle_resets_remaining_batch_to_draft_not_approved(self):
        from apps.finance.serializers import LedgerGroupSerializer

        b1 = self._make_approved_bundle(self.ticket1, "40.000")
        b2 = self._make_approved_bundle(self.ticket2, "15.000")
        group = LedgerGroup.objects.create(
            group_name="Mixed Draft Group", created_by=self.office_user)
        wf = ApprovalWorkflow.objects.create(
            name="Ledger Workflow", entity_type="Ledger", is_active=True)
        step = ApprovalStep.objects.create(
            workflow=wf, step_order=1, step_name="ENGG Approval", assigned_role=self.role_super, is_final_step=True
        )

        # Batch 1 approved previously, Batch 2 currently in Draft inside the same group
        l1 = LedgerService.create_ledger(
            bundle_ids=[
                b1.claim_id], created_by=self.office_user, ledger_group_id=group.ledger_group_id
        )[0]
        LedgerService.submit_ledger(l1.ledger_id, actor=self.office_user)
        inst = ApprovalInstance.objects.get(ledger=l1, status="Pending")
        ApprovalService.action_step(
            inst.instance_id, actor=self.admin_user, action="APPROVED", comments="OK")
        group.refresh_from_db()
        self.assertTrue(group.is_completed)

        # Simulate pre-existing Draft Batch 2 inside the group while Batch 1 remained Approved
        l2 = Ledger.objects.create(
            ledger_group=group, ledger_batch=self.batch2, created_by=self.office_user,
            total_amount=Decimal("15.000"), status="Draft"
        )
        l2.bundles.add(b2)
        group.is_completed = False
        group.save(update_fields=["is_completed"])

        # Non-super user removes b2 from Draft l2 -> l2 deleted AND l1 must reset to Draft (never revert to Approved)
        LedgerService.remove_bundle_from_group(
            group.ledger_group_id, b2.claim_id, actor=self.office_user)
        l1.refresh_from_db()
        group.refresh_from_db()
        self.assertFalse(Ledger.objects.filter(pk=l2.ledger_id).exists())
        self.assertEqual(l1.status, "Draft")
        self.assertEqual(l1.approval_instances.count(), 0)
        self.assertFalse(group.is_completed)
        self.assertEqual(LedgerGroupSerializer(group).data["status"], "Draft")

        # Must be explicitly submitted and approved to become Approved again
        LedgerService.submit_ledger(l1.ledger_id, actor=self.office_user)
        l1.refresh_from_db()
        self.assertEqual(l1.status, "In Review")
        inst2 = ApprovalInstance.objects.get(ledger=l1, status="Pending")
        ApprovalService.action_step(
            inst2.instance_id, actor=self.admin_user, action="APPROVED", comments="Re-approved")
        l1.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(l1.status, "Approved")
        self.assertEqual(LedgerGroupSerializer(
            group).data["status"], "Approved")

    def test_add_bundle_and_add_bundle_to_group_always_reset_group_to_draft_until_approved(self):
        b1 = self._make_approved_bundle(self.ticket1, "20.000")
        b2 = self._make_approved_bundle(self.ticket2, "30.000")
        b3 = self._make_approved_bundle(self.ticket1, "10.000")
        group = LedgerGroup.objects.create(
            group_name="Re-Approval On Add", created_by=self.admin_user)
        wf = ApprovalWorkflow.objects.create(
            name="Ledger WF", entity_type="Ledger", is_active=True)
        ApprovalStep.objects.create(
            workflow=wf, step_order=1, step_name="Final Check", assigned_role=self.role_super, is_final_step=True
        )

        l1 = LedgerService.create_ledger(
            bundle_ids=[
                b1.claim_id], created_by=self.admin_user, ledger_group_id=group.ledger_group_id
        )[0]
        LedgerService.submit_ledger(l1.ledger_id, actor=self.admin_user)
        inst = ApprovalInstance.objects.get(ledger=l1, status="Pending")
        ApprovalService.action_step(
            inst.instance_id, actor=self.admin_user, action="APPROVED", comments="OK")
        group.refresh_from_db()
        self.assertTrue(group.is_completed)

        # Adding bundle of a different batch via add_bundle_to_group resets existing l1 back to Draft too
        LedgerService.add_bundle_to_group(
            group.ledger_group_id, bundle_id=b2.claim_id, actor=self.admin_user)
        l1.refresh_from_db()
        group.refresh_from_db()
        self.assertFalse(group.is_completed)
        self.assertEqual(l1.status, "Draft")
        self.assertEqual(l1.approval_instances.count(), 0)
        for lg in group.ledgers.all():
            self.assertEqual(lg.status, "Draft")

        # Approve all, then add_bundle directly onto a single batch -> resets sibling batches in group to Draft
        for lg in group.ledgers.all():
            LedgerService.submit_ledger(lg.ledger_id, actor=self.admin_user)
            pending = ApprovalInstance.objects.get(ledger=lg, status="Pending")
            ApprovalService.action_step(
                pending.instance_id, actor=self.admin_user, action="APPROVED", comments="OK")
        group.refresh_from_db()
        self.assertTrue(group.is_completed)

        LedgerService.add_bundle(
            l1.ledger_id, b3.claim_id, actor=self.admin_user)
        group.refresh_from_db()
        self.assertFalse(group.is_completed)
        for lg in group.ledgers.all():
            self.assertEqual(lg.status, "Draft")
            self.assertEqual(lg.approval_instances.count(), 0)

    def test_expense_type_default_fill_fields_and_serialization(self):
        from apps.finance.serializers import ExpenseTypeSerializer, ExpenseTypeWriteSerializer

        et = ExpenseType.objects.create(
            department=self.dept,
            expense_name="Bus Fare",
            required=False,
            approve_required=True,
            default_fill=True,
            default_fill_template="Bus ticket for {LOCATION}",
        )
        data = ExpenseTypeSerializer(et).data
        self.assertTrue(data["default_fill"])
        self.assertEqual(data["default_fill_template"],
                         "Bus ticket for {LOCATION}")

        # Updating default_fill via write serializer
        write_ser = ExpenseTypeWriteSerializer(
            instance=et,
            data={"default_fill": False,
                  "default_fill_template": "{Location} Taxi fair"},
            partial=True,
        )
        self.assertTrue(write_ser.is_valid(), write_ser.errors)
        updated = write_ser.save()
        self.assertFalse(updated.default_fill)
        self.assertEqual(updated.default_fill_template, "{Location} Taxi fair")

    def test_bundle_cash_settlement_saves_uploaded_receipt_image(self):
        import shutil
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from rest_framework.test import APIClient
        from apps.finance.models import PaymentSettings

        pay_cfg = PaymentSettings.get_settings()
        pay_cfg.require_otp_for_single_payment = False
        pay_cfg.enable_manual_receipt_upload = True
        pay_cfg.auto_generate_receipt = False
        pay_cfg.save()

        temp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=temp_media):
                bundle = self._make_approved_bundle(self.ticket1, "45.750")
                group = LedgerGroup.objects.create(
                    group_name="Receipt Test Group", created_by=self.admin_user
                )
                ledgers = LedgerService.create_ledger(
                    bundle_ids=[bundle.claim_id],
                    created_by=self.admin_user,
                    ledger_group_id=group.ledger_group_id,
                )
                ledger = ledgers[0]
                ledger.status = "Approved"
                ledger.save(update_fields=["status"])
                group.is_completed = True
                group.save(update_fields=["is_completed"])

                client = APIClient()
                client.force_authenticate(user=self.admin_user)

                receipt_file = SimpleUploadedFile(
                    "signed_voucher.png",
                    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
                    content_type="image/png",
                )
                resp = client.post(
                    "/api/finance/payments/process-payment/",
                    data={
                        "bundle_id": bundle.claim_id,
                        "payment_method": "Cash",
                        "amount_paid": "45.750",
                        "recipient_name": "tech_john",
                        "remarks": "Signed voucher attached",
                        "receipt_image": receipt_file,
                    },
                    format="multipart",
                )
                self.assertEqual(resp.status_code, 201, resp.data)
                self.assertTrue(resp.data.get("receipt_image"))
                self.assertIn("payment_receipts/", resp.data["receipt_image"])

                payment = Payment.objects.get(pk=resp.data["payment_id"])
                self.assertTrue(bool(payment.receipt_image))
                bundle.refresh_from_db()
                ledger.refresh_from_db()
                group.refresh_from_db()
                self.assertEqual(bundle.status, "Paid")
                self.assertEqual(ledger.status, "Paid")
                self.assertTrue(group.is_paid)

                ledger_resp = client.get(
                    f"/api/finance/ledgers/{ledger.ledger_id}/")
                self.assertEqual(ledger_resp.status_code,
                                 200, ledger_resp.data)
                bundles_data = ledger_resp.data.get("bundles") or []
                self.assertEqual(len(bundles_data), 1)
                self.assertTrue(bundles_data[0].get("payment_receipt_image"))
                self.assertIn("payment_receipts/",
                              bundles_data[0]["payment_receipt_image"])

                # Non-admin users (worker and Office Administrator) cannot upload/replace or delete settled receipts
                for non_admin in (self.worker, self.office_user):
                    non_admin_client = APIClient()
                    non_admin_client.force_authenticate(user=non_admin)
                    forbid_up = non_admin_client.post(
                        "/api/finance/payments/upload-receipt/",
                        data={
                            "bundle_id": bundle.claim_id,
                            "receipt_image": SimpleUploadedFile(
                                "unauth.png",
                                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
                                content_type="image/png",
                            ),
                        },
                        format="multipart",
                    )
                    self.assertEqual(forbid_up.status_code, 403)
                    forbid_del = non_admin_client.post(
                        "/api/finance/payments/delete-receipt/",
                        data={"bundle_id": bundle.claim_id},
                        format="json",
                    )
                    self.assertEqual(forbid_del.status_code, 403)

                # Administrator user (role="Administrator") can replace & delete receipt
                role_administrator, _ = Role.objects.get_or_create(
                    role_name="Administrator")
                admin_role_user = User.objects.create_user(
                    username="main_admin_receipt",
                    password="pw",
                    role=role_administrator,
                )
                admin_client = APIClient()
                admin_client.force_authenticate(user=admin_role_user)

                replace_file = SimpleUploadedFile(
                    "replaced_voucher.png",
                    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
                    content_type="image/png",
                )
                up_resp = admin_client.post(
                    "/api/finance/payments/upload-receipt/",
                    data={
                        "bundle_id": bundle.claim_id,
                        "receipt_image": replace_file,
                    },
                    format="multipart",
                )
                self.assertEqual(up_resp.status_code, 200, up_resp.data)
                self.assertTrue(up_resp.data.get("payment_receipt_image"))
                self.assertNotEqual(
                    up_resp.data["payment_receipt_image"],
                    bundles_data[0]["payment_receipt_image"],
                )

                del_resp = admin_client.delete(
                    f"/api/finance/payments/delete-receipt/?bundle_id={bundle.claim_id}"
                )
                self.assertEqual(del_resp.status_code, 200, del_resp.data)
                self.assertGreaterEqual(
                    del_resp.data.get("deleted_count", 0), 1)
                payment.refresh_from_db()
                self.assertFalse(bool(payment.receipt_image))

                after_del_resp = admin_client.get(
                    f"/api/finance/ledgers/{ledger.ledger_id}/")
                self.assertEqual(after_del_resp.status_code, 200)
                self.assertIsNone(after_del_resp.data["bundles"][0].get(
                    "payment_receipt_image"))
        finally:
            shutil.rmtree(temp_media, ignore_errors=True)

    def test_revert_bundle_payment_returns_to_approved_waiting_in_co(self):
        from django.contrib.auth.models import Permission
        from rest_framework.test import APIClient
        from apps.finance.models import PaymentSettings

        pay_cfg = PaymentSettings.get_settings()
        pay_cfg.require_otp_for_single_payment = False
        pay_cfg.auto_generate_receipt = False
        pay_cfg.save()

        b1 = self._make_approved_bundle(self.ticket1, "27.150")
        b2 = self._make_approved_bundle(self.ticket1, "22.750")
        group = LedgerGroup.objects.create(
            group_name="Civil Revert Test Group", created_by=self.admin_user, is_completed=True
        )
        ledgers = LedgerService.create_ledger(
            bundle_ids=[b1.claim_id, b2.claim_id],
            created_by=self.admin_user,
            ledger_group_id=group.ledger_group_id,
        )
        ledger = ledgers[0]
        ledger.status = "Approved"
        ledger.save(update_fields=["status"])
        group.is_completed = True
        group.save(update_fields=["is_completed"])

        # Pay b1 individually (matching Bundle 52 in Ledger 8 / Group 11)
        p1 = PaymentService.process_payment(
            actor=self.admin_user,
            amount_paid=Decimal("27.150"),
            bundle_id=b1.claim_id,
            recipient_name="Sudheesh",
        )
        b1.refresh_from_db()
        ledger.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(b1.status, "Paid")
        self.assertEqual(ledger.status, "Approved")
        self.assertFalse(group.is_paid)
        self.assertTrue(b1.expenses.filter(is_paid=True).exists())

        # Non-admin users (including Cash Office / users with payment perms) receive 403 Forbidden
        role_cash_office, _ = Role.objects.get_or_create(
            role_name="Cash Office")
        cash_office_user = User.objects.create_user(
            username="cash_office_test", password="password123", role=role_cash_office
        )
        single_pay_perm = Permission.objects.filter(
            codename="single_payment_process").first()
        if single_pay_perm:
            cash_office_user.user_permissions.add(single_pay_perm)

        for non_admin in (self.worker, self.office_user, cash_office_user):
            non_admin_client = APIClient()
            non_admin_client.force_authenticate(user=non_admin)
            forbid_resp = non_admin_client.post(
                "/api/finance/payments/revert-payment/",
                data={"bundle_id": b1.claim_id, "reason": "Unauthorized"},
                format="json",
            )
            self.assertEqual(forbid_resp.status_code, 403)

        # Administrator reverts b1 via API -> b1 returns to Approved, Payment deleted, expenses unpaid
        # Also verify no SQL query mixes FOR UPDATE with LEFT OUTER JOIN (PostgreSQL compatibility)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        with CaptureQueriesContext(connection) as captured_queries:
            rev_resp = admin_client.post(
                "/api/finance/payments/revert-payment/",
                data={"bundle_id": b1.claim_id, "reason": "Accidental click"},
                format="json",
            )
        for q in captured_queries:
            sql_upper = q["sql"].upper()
            if "FOR UPDATE" in sql_upper:
                self.assertNotIn("OUTER JOIN", sql_upper, q["sql"])
        self.assertEqual(rev_resp.status_code, 200, rev_resp.data)
        self.assertEqual(rev_resp.data["bundle"]["status"], "Approved")
        b1.refresh_from_db()
        ledger.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(b1.status, "Approved")
        self.assertEqual(ledger.status, "Approved")
        self.assertTrue(group.is_completed)
        self.assertFalse(group.is_paid)
        self.assertFalse(Payment.objects.filter(pk=p1.payment_id).exists())
        self.assertEqual(b1.expenses.filter(is_paid=True).count(), 0)
        self.assertTrue(
            AuditEvent.objects.filter(
                entity_name="WorkerClaim",
                entity_id=str(b1.claim_id),
                action="PAYMENT_REVERTED",
            ).exists()
        )

        # If both b1 and b2 are paid individually (triggering ALL_BUNDLES_PAID on ledger & group),
        # reverting b1 via service also reverts ledger & group back to Approved / unpaid
        PaymentService.process_payment(
            actor=self.admin_user, bundle_id=b1.claim_id)
        PaymentService.process_payment(
            actor=self.admin_user, bundle_id=b2.claim_id)
        ledger.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(ledger.status, "Paid")
        self.assertTrue(group.is_paid)

        PaymentService.revert_bundle_payment(
            b1.claim_id, actor=self.admin_user, reason="Revert to Waiting in CO")
        b1.refresh_from_db()
        b2.refresh_from_db()
        ledger.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(b1.status, "Approved")
        self.assertEqual(b2.status, "Paid")
        self.assertEqual(ledger.status, "Approved")
        self.assertTrue(group.is_completed)
        self.assertFalse(group.is_paid)

        # Reverting a non-paid bundle raises ValidationError
        with self.assertRaises(ValidationError):
            PaymentService.revert_bundle_payment(
                b1.claim_id, actor=self.admin_user)

    def test_revert_bundle_payment_blocks_bulk_ledger_settlement(self):
        b1 = self._make_approved_bundle(self.ticket1, "15.000")
        b2 = self._make_approved_bundle(self.ticket1, "20.000")
        group = LedgerGroup.objects.create(
            group_name="Bulk Pay Group", created_by=self.admin_user, is_completed=True
        )
        ledger = LedgerService.create_ledger(
            bundle_ids=[b1.claim_id, b2.claim_id],
            created_by=self.admin_user,
            ledger_group_id=group.ledger_group_id,
        )[0]
        ledger.status = "Approved"
        ledger.save(update_fields=["status"])
        PaymentService.pay_ledger_group(
            group.ledger_group_id, actor=self.admin_user)

        with self.assertRaises(ValidationError):
            PaymentService.revert_bundle_payment(
                b1.claim_id, actor=self.admin_user)


class PaymentTransferOtpSignatureTestCase(TestCase):
    @staticmethod
    def _make_signature_image_file(filename="sig.png", color=(15, 23, 42)):
        import io
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (260, 90), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.line([(20, 60), (80, 25), (140, 65),
                  (220, 30)], fill=color, width=5)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/png")

    @staticmethod
    def _make_signature_data_uri(color=(15, 23, 42)):
        import base64
        import io
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (260, 90), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.line([(20, 60), (80, 25), (140, 65),
                  (220, 30)], fill=color, width=5)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{b64}"

    def setUp(self):
        from django.contrib.auth.models import Permission
        from apps.finance.models import PaymentSettings

        self.store_803, _ = Store.objects.get_or_create(
            store_id="803", defaults={"store_name": "HAWALLY", "type": "HYPER_MARKET", "active": True}
        )
        self.store_sec, _ = Store.objects.get_or_create(
            store_id="805", defaults={"store_name": "SALMIYA", "type": "HYPER_MARKET", "active": True}
        )
        self.store_third, _ = Store.objects.get_or_create(
            store_id="807", defaults={"store_name": "FARWANIYA", "type": "SUPER_MARKET", "active": True}
        )

        self.dept = Department.objects.create(department_name="MEP Ops")
        self.subdept = SubDepartment.objects.create(
            department=self.dept, sub_department_name="Electrical")
        self.priority = Priority.objects.create(
            department=self.dept, priority_name="Normal", level=2)
        self.status_open = Status.objects.create(status_name="Open")
        self.nature = WorkNature.objects.create(
            nature_name="Wiring", sub_department=self.subdept, default_priority=self.priority
        )
        self.exp_type = ExpenseType.objects.create(
            department=self.dept, expense_name="Cable", required=False, approve_required=False
        )

        self.role_admin, _ = Role.objects.get_or_create(
            role_name="Administrator")
        self.role_office, _ = Role.objects.get_or_create(
            role_name="Office Administrator")
        self.role_tech, _ = Role.objects.get_or_create(role_name="Technician")
        self.role_cashier, _ = Role.objects.get_or_create(
            role_name="Cash Officer")

        self.admin_user = User.objects.create_superuser(
            username="super_admin_pay", email="admin@test.local", password="pw", role=self.role_admin
        )
        self.office_admin = User.objects.create_user(
            username="office_admin_pay", password="pw", role=self.role_office, full_name="Office Admin"
        )
        self.office_admin.sub_departments.add(self.subdept)
        self.worker1 = User.objects.create_user(
            username="worker_803", password="pw", role=self.role_tech, full_name="Worker Default 803"
        )
        self.worker1.sub_departments.add(self.subdept)
        self.worker2 = User.objects.create_user(
            username="worker_sec",
            password="pw",
            role=self.role_tech,
            full_name="Worker Secondary",
            preferred_collection_store=self.store_803,
            secondary_collection_store=self.store_sec,
        )

        # Cash Officer 1 at 803 (Main Cash Office)
        self.co1 = User.objects.create_user(
            username="co_hawally", password="pw", role=self.role_cashier, full_name="CO Hawally"
        )
        self.co1.accessible_stores.add(self.store_803)
        # Cash Officer 2 at 805 (Secondary Cash Office)
        self.co2 = User.objects.create_user(
            username="co_salmiya", password="pw", role=self.role_cashier, full_name="CO Salmiya"
        )
        self.co2.accessible_stores.add(self.store_sec)
        # Cash Officer 3 at 807 (Secondary Cash Office)
        self.co3 = User.objects.create_user(
            username="co_farwaniya", password="pw", role=self.role_cashier, full_name="CO Farwaniya"
        )
        self.co3.accessible_stores.add(self.store_third)

        perm_pay = Permission.objects.get(
            codename="single_payment_process", content_type__app_label="finance"
        )
        perm_worker_pay = Permission.objects.get(
            codename="can_view_worker_payments", content_type__app_label="finance"
        )
        self.co1.user_permissions.add(perm_pay)
        self.co2.user_permissions.add(perm_pay)
        self.co3.user_permissions.add(perm_pay)
        self.worker1.user_permissions.add(perm_worker_pay)
        self.worker2.user_permissions.add(perm_worker_pay)

        self.pay_settings = PaymentSettings.get_settings()
        self.pay_settings.default_collection_store = self.store_803
        self.pay_settings.otp_expiry_minutes = 5
        self.pay_settings.otp_length = 6
        self.pay_settings.max_otp_attempts = 2
        self.pay_settings.worker_poll_interval_seconds = 5
        self.pay_settings.require_otp_for_single_payment = True
        self.pay_settings.auto_generate_receipt = True
        self.pay_settings.require_signatures_for_auto_receipt = True
        self.pay_settings.cash_officer_visibility_mode = "SHOW_DISABLED"
        self.pay_settings.strict_cash_officer_assignment = True
        self.pay_settings.allow_self_signature_setup = True
        self.pay_settings.save()

        self.ticket = Ticket.objects.create(
            work_order_no="WO-PAY-1",
            title="Switch Fix",
            department=self.dept,
            store=self.store_803,
            nature=self.nature,
            priority=self.priority,
            status=self.status_open,
            created_by=self.office_admin,
            approved_by=self.office_admin,  # approved: its expenses count
        )

    def _create_bundle(self, worker, amount="33.500", approve=True):
        exp = Expense.objects.create(
            ticket=self.ticket,
            worker=worker,
            added_by=worker,
            expense_type=self.exp_type,
            amount=Decimal(amount),
            expense_date=timezone.now().date(),
            approved=True,
        )
        bundle = BundleService.create_bundle(
            worker=worker,
            expense_ids=[exp.expense_id],
            created_by=worker,
            remarks="Test claim",
        )
        if approve:
            BundleService.submit_bundle(bundle.claim_id, actor=worker)
            bundle.refresh_from_db()
        return bundle

    def test_payment_settings_api_and_collection_store_routing(self):
        from rest_framework.test import APIClient

        tech_client = APIClient()
        tech_client.force_authenticate(user=self.worker1)
        get_resp = tech_client.get("/api/finance/payment-settings/")
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.data["otp_expiry_minutes"], 5)
        self.assertEqual(get_resp.data["worker_poll_interval_seconds"], 5)
        self.assertEqual(get_resp.data["default_collection_store"], "803")
        self.assertFalse(get_resp.data["enable_print_all_unsigned_slips"])
        self.assertFalse(get_resp.data["enable_download_all_signed_slips"])

        # Worker cannot modify payment settings
        forbid_patch = tech_client.patch(
            "/api/finance/payment-settings/", {"otp_expiry_minutes": 15}, format="json"
        )
        self.assertEqual(forbid_patch.status_code, 403)

        # Admin can modify payment settings
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        ok_patch = admin_client.patch(
            "/api/finance/payment-settings/",
            {
                "otp_expiry_minutes": 8,
                "worker_poll_interval_seconds": 6,
                "enable_print_all_unsigned_slips": True,
                "enable_download_all_signed_slips": True,
            },
            format="json",
        )
        self.assertEqual(ok_patch.status_code, 200, ok_patch.data)
        self.assertEqual(ok_patch.data["otp_expiry_minutes"], 8)
        self.assertEqual(ok_patch.data["worker_poll_interval_seconds"], 6)
        self.assertTrue(ok_patch.data["enable_print_all_unsigned_slips"])
        self.assertTrue(ok_patch.data["enable_download_all_signed_slips"])

        # Auto-approved bundle routes to worker default (803) and secondary (805) respectively
        b_draft = self._create_bundle(self.worker1, approve=False)
        self.assertIsNone(b_draft.assigned_cash_office)

        b1 = self._create_bundle(self.worker1, approve=True)
        b2 = self._create_bundle(self.worker2, approve=True)
        self.assertEqual(b1.status, "Approved")
        self.assertEqual(b1.assigned_cash_office_id, "803")
        self.assertEqual(b2.assigned_cash_office_id, "805")

        # Worker cannot alter their own preferred_collection_store
        from apps.finance.models import EmployeeRate
        from apps.maintenance.models import NatureWorker
        self.worker1.active = True
        self.worker1.save(update_fields=["active"])
        self.worker1.accessible_stores.add(self.store_803)
        NatureWorker.objects.get_or_create(
            worker=self.worker1, nature=self.nature)
        EmployeeRate.objects.get_or_create(
            worker=self.worker1,
            defaults={"hourly_rate": Decimal(
                "3.00"), "effective_from": timezone.now().date()},
        )
        tech_client.patch(
            f"/api/accounts/customuser/{self.worker1.pk}/",
            {"secondary_collection_store": "807"},
            format="json",
        )
        self.worker1.refresh_from_db()
        self.assertIsNone(self.worker1.secondary_collection_store_id)

        # Office Admin CAN assign secondary_collection_store
        oa_client = APIClient()
        oa_client.force_authenticate(user=self.office_admin)
        oa_resp = oa_client.patch(
            f"/api/accounts/customuser/{self.worker1.pk}/",
            {"secondary_collection_store": "807"},
            format="json",
        )
        self.assertEqual(oa_resp.status_code, 200, oa_resp.data)
        self.worker1.refresh_from_db()
        self.assertEqual(self.worker1.secondary_collection_store_id, "807")

    def test_cash_officer_visibility_modes_and_multihop_transfer(self):
        from rest_framework.test import APIClient
        from apps.finance.models import BundleTransferLog

        b_803 = self._create_bundle(
            self.worker1, amount="12.000", approve=True)
        b_805 = self._create_bundle(
            self.worker2, amount="18.000", approve=True)

        co1_client = APIClient()
        co1_client.force_authenticate(user=self.co1)
        co2_client = APIClient()
        co2_client.force_authenticate(user=self.co2)
        co3_client = APIClient()
        co3_client.force_authenticate(user=self.co3)

        # Create a shared Approved Ledger containing both b_803 (KD 12) and b_805 (KD 18)
        from apps.finance.models import Ledger, LedgerGroup
        shared_group = LedgerGroup.objects.create(
            group_name="Shared Cash Office Batch", created_by=self.office_admin, is_completed=True)
        shared_ledger = Ledger.objects.create(ledger_group=shared_group, total_amount=Decimal(
            "30.000"), status="Approved", created_by=self.office_admin)
        shared_ledger.bundles.add(b_803, b_805)

        # In SHOW_DISABLED mode:
        # - Main Cash Office (CO1 at 803) sees ALL bundles & shared ledger totals (KD 30.000)
        # - Non-Main Cash Officers (CO2 at 805, CO3 at 807) see ONLY bundles/ledgers allocated to their current Cash Office
        list_resp = co1_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(list_resp.status_code, 200)
        by_id = {row["claim_id"]: row for row in list_resp.data}
        self.assertTrue(by_id[b_803.claim_id]["can_current_user_pay"])
        self.assertTrue(by_id[b_803.claim_id]["can_current_user_transfer"])
        self.assertTrue(by_id[b_805.claim_id]["can_current_user_pay"])
        self.assertTrue(by_id[b_805.claim_id]["can_current_user_transfer"])

        co1_ledgers = co1_client.get("/api/finance/ledgers/?no_page=true")
        self.assertEqual(co1_ledgers.status_code, 200)
        co1_ledger_row = next(
            l for l in co1_ledgers.data if l["ledger_id"] == shared_ledger.ledger_id)
        self.assertEqual(len(co1_ledger_row["bundles"]), 2)
        self.assertEqual(
            Decimal(co1_ledger_row["total_amount"]), Decimal("30.000"))

        # CO3 (807) has NO bundles allocated yet -> sees empty claims & empty ledgers even in SHOW_DISABLED mode
        co3_list = co3_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(co3_list.status_code, 200)
        self.assertEqual(len(co3_list.data), 0)
        co3_ledgers = co3_client.get("/api/finance/ledgers/?no_page=true")
        self.assertEqual(co3_ledgers.status_code, 200)
        self.assertFalse(
            any(l["ledger_id"] == shared_ledger.ledger_id for l in co3_ledgers.data))

        # CO2 (secondary store 805) sees ONLY b_805 (NOT b_803) and shared ledger scoped to KD 18.000
        co2_list = co2_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(co2_list.status_code, 200)
        co2_ids = {row["claim_id"] for row in co2_list.data}
        self.assertEqual(co2_ids, {b_805.claim_id})
        self.assertTrue(co2_list.data[0]["can_current_user_pay"])

        co2_ledgers = co2_client.get("/api/finance/ledgers/?no_page=true")
        self.assertEqual(co2_ledgers.status_code, 200)
        co2_ledger_row = next(
            l for l in co2_ledgers.data if l["ledger_id"] == shared_ledger.ledger_id)
        self.assertEqual([b["claim_id"]
                         for b in co2_ledger_row["bundles"]], [b_805.claim_id])
        self.assertEqual(
            Decimal(co2_ledger_row["total_amount"]), Decimal("18.000"))

        # Switch to ONLY_ASSIGNED mode:
        # - CO1 (Main Cash Office 803) still sees all Approved bundles when allow_main_cash_office_override=True
        # - CO2 (secondary store 805) sees ONLY b_805
        # - CO3 (unrelated store 807) sees NEITHER
        self.pay_settings.cash_officer_visibility_mode = "ONLY_ASSIGNED"
        self.pay_settings.save(update_fields=["cash_officer_visibility_mode"])
        scoped_resp = co1_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(scoped_resp.status_code, 200)
        scoped_ids = {row["claim_id"] for row in scoped_resp.data}
        self.assertIn(b_803.claim_id, scoped_ids)
        self.assertIn(b_805.claim_id, scoped_ids)

        co2_scoped = co2_client.get("/api/finance/claim/?no_page=true")
        co2_scoped_ids = {row["claim_id"] for row in co2_scoped.data}
        self.assertEqual(co2_scoped_ids, {b_805.claim_id})

        co3_scoped = co3_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(len(co3_scoped.data), 0)

        # Default Cash Office (CO1 at 803) can also generate OTP for worker2 (secondary store 805)
        otp_b805_from_default = co1_client.post(
            f"/api/finance/claim/{b_805.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(otp_b805_from_default.status_code,
                         201, otp_b805_from_default.data)
        self.assertEqual(
            otp_b805_from_default.data["otp_status"]["cash_office"]["store_id"], "803")

        # Switch back to SHOW_DISABLED and generate an OTP at CO1 before transfer
        self.pay_settings.cash_officer_visibility_mode = "SHOW_DISABLED"
        self.pay_settings.save(update_fields=["cash_officer_visibility_mode"])
        otp_resp = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(otp_resp.status_code, 201, otp_resp.data)
        self.assertNotIn("otp_code", otp_resp.data["otp_status"])
        old_otp = BundlePaymentOTP.objects.get(
            pk=otp_resp.data["otp_status"]["otp_id"])

        # CO1 transfers b_803 -> CO2 (805) -> cancels old OTP
        tr1 = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co2.pk, "to_cash_office_id": "805",
                "reason": "Worker moved to Salmiya"},
            format="json",
        )
        self.assertEqual(tr1.status_code, 200, tr1.data)
        b_803.refresh_from_db()
        old_otp.refresh_from_db()
        self.assertTrue(old_otp.is_cancelled)
        self.assertEqual(b_803.assigned_cash_officer_id, self.co2.pk)
        self.assertEqual(b_803.assigned_cash_office_id, "805")

        # CO2 (non-Main Cash Office) gets 403 trying to transfer onward
        forbid_tr = co2_client.post(
            f"/api/finance/claim/{b_803.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co3.pk, "to_cash_office_id": "807"},
            format="json",
        )
        self.assertEqual(forbid_tr.status_code, 403)

        # Main Cash Office (CO1 at 803) transfers onward to CO3 (807) (multiple hops allowed)
        tr2 = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co3.pk,
                "to_cash_office_id": "807", "reason": "Second hop"},
            format="json",
        )
        self.assertEqual(tr2.status_code, 200, tr2.data)
        b_803.refresh_from_db()
        self.assertEqual(b_803.assigned_cash_officer_id, self.co3.pk)
        self.assertEqual(b_803.assigned_cash_office_id, "807")
        self.assertEqual(BundleTransferLog.objects.filter(
            claim=b_803).count(), 2)

        # CO2 can no longer generate OTP after transfer to CO3
        forbid_otp = co2_client.post(
            f"/api/finance/claim/{b_803.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(forbid_otp.status_code, 400)

        # CO3 generates OTP cleanly
        ok_otp_co3 = co3_client.post(
            f"/api/finance/claim/{b_803.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(ok_otp_co3.status_code, 201, ok_otp_co3.data)

        # Main Cash Office (803, CO1) CAN override transferred b_803 and generate OTP from 803
        ok_otp_main_override = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(ok_otp_main_override.status_code,
                         201, ok_otp_main_override.data)
        self.assertEqual(
            ok_otp_main_override.data["otp_status"]["cash_office"]["store_id"], "803")

        # Main Cash Office (CO1) can also override by re-transferring back to 803
        tr_override = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co1.pk, "to_cash_office_id": "803",
                "reason": "Main office override"},
            format="json",
        )
        self.assertEqual(tr_override.status_code, 200, tr_override.data)
        b_803.refresh_from_db()
        self.assertEqual(b_803.assigned_cash_office_id, "803")
        self.assertEqual(b_803.assigned_cash_officer_id, self.co1.pk)

        # If allow_main_cash_office_override is turned OFF, Main Cash Office can no longer override a transfer to CO3
        self.pay_settings.allow_main_cash_office_override = False
        self.pay_settings.save(
            update_fields=["allow_main_cash_office_override"])
        tr_to_co3 = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co3.pk,
                "to_cash_office_id": "807", "reason": "Back to CO3"},
            format="json",
        )
        self.assertEqual(tr_to_co3.status_code, 200, tr_to_co3.data)
        blocked_override = co1_client.post(
            f"/api/finance/claim/{b_803.claim_id}/create-otp/", {}, format="json")
        self.assertEqual(blocked_override.status_code, 400)
        self.pay_settings.allow_main_cash_office_override = True
        self.pay_settings.save(
            update_fields=["allow_main_cash_office_override"])

    def test_worker_polling_banner_signatures_otp_and_auto_receipt(self):
        import shutil
        import tempfile
        from datetime import timedelta
        from django.test import override_settings
        from PIL import Image
        from rest_framework.test import APIClient

        temp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=temp_media):
                worker_client = APIClient()
                worker_client.force_authenticate(user=self.worker1)
                co1_client = APIClient()
                co1_client.force_authenticate(user=self.co1)

                # Draft bundle MUST NOT appear in waiting_bundles banner list
                b_draft = self._create_bundle(
                    self.worker1, amount="10.000", approve=False)
                wp_initial = worker_client.get(
                    "/api/finance/claim/worker-payments/")
                self.assertEqual(wp_initial.status_code, 200, wp_initial.data)
                self.assertEqual(len(wp_initial.data["waiting_bundles"]), 0)

                # Approved bundle (Waiting in CO) DOES appear
                BundleService.submit_bundle(
                    b_draft.claim_id, actor=self.worker1)
                b_draft.refresh_from_db()
                wp_approved = worker_client.get(
                    "/api/finance/claim/worker-payments/")
                self.assertEqual(len(wp_approved.data["waiting_bundles"]), 1)
                self.assertEqual(
                    wp_approved.data["waiting_bundles"][0]["status_label"], "Waiting in CO")
                self.assertEqual(
                    wp_approved.data["waiting_bundles"][0]["collecting_point"]["store_id"], "803")
                self.assertIsNone(
                    wp_approved.data["waiting_bundles"][0]["active_otp"])

                # CO1 clicks Create OTP -> worker polling immediately sees OTP code!
                create_otp_resp = co1_client.post(
                    f"/api/finance/claim/{b_draft.claim_id}/create-otp/", {}, format="json")
                self.assertEqual(create_otp_resp.status_code,
                                 201, create_otp_resp.data)
                self.assertNotIn(
                    "otp_code", create_otp_resp.data["otp_status"])

                wp_with_otp = worker_client.get(
                    "/api/finance/claim/worker-payments/")
                active_otp_payload = wp_with_otp.data["waiting_bundles"][0]["active_otp"]
                self.assertIsNotNone(active_otp_payload)
                code = active_otp_payload["otp_code"]
                self.assertEqual(len(code), 6)

                # Wrong OTP twice locks OTP (max_otp_attempts=2) and persists failed_attempts
                bad1 = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {"bundle_id": b_draft.claim_id, "amount_paid": "10.000",
                        "otp_code": "000000" if code != "000000" else "999999"},
                    format="json",
                )
                self.assertEqual(bad1.status_code, 400)
                bad2 = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {"bundle_id": b_draft.claim_id, "amount_paid": "10.000",
                        "otp_code": "000000" if code != "000000" else "999999"},
                    format="json",
                )
                self.assertEqual(bad2.status_code, 400)
                otp_db = BundlePaymentOTP.objects.get(
                    pk=active_otp_payload["otp_id"])
                self.assertTrue(otp_db.is_cancelled)
                self.assertEqual(otp_db.failed_attempts, 2)

                # Expired OTP test
                co1_client.post(
                    f"/api/finance/claim/{b_draft.claim_id}/create-otp/", {}, format="json")
                exp_otp = BundlePaymentOTP.objects.filter(
                    claim=b_draft, is_cancelled=False).first()
                exp_otp.expires_at = timezone.now() - timedelta(minutes=1)
                exp_otp.save(update_fields=["expires_at"])
                exp_try = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {"bundle_id": b_draft.claim_id, "amount_paid": "10.000",
                        "otp_code": exp_otp.otp_code},
                    format="json",
                )
                self.assertEqual(exp_try.status_code, 400)

                # Generate fresh OTP, verify signature gate blocks before both signatures exist
                co1_client.post(
                    f"/api/finance/claim/{b_draft.claim_id}/create-otp/", {}, format="json")
                fresh_code = worker_client.get(
                    "/api/finance/claim/worker-payments/").data["waiting_bundles"][0]["active_otp"]["otp_code"]

                no_sig_try = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {"bundle_id": b_draft.claim_id,
                        "amount_paid": "10.000", "otp_code": fresh_code},
                    format="json",
                )
                self.assertEqual(no_sig_try.status_code, 400)
                self.assertIn("signature", str(no_sig_try.data).lower())

                # Base64 digital canvas drawing must be rejected; image file upload is required
                draw_try = worker_client.post(
                    "/api/accounts/profile/signature/",
                    {"signature_data": self._make_signature_data_uri(
                        (15, 23, 42))},
                    format="json",
                )
                self.assertEqual(draw_try.status_code, 400)

                # Worker & CO1 upload signature image files -> saved as pending_verification
                w_sig = worker_client.post(
                    "/api/accounts/profile/signature/",
                    {"signature": self._make_signature_image_file(
                        "worker_sig.png", (15, 23, 42))},
                    format="multipart",
                )
                self.assertEqual(w_sig.status_code, 200, w_sig.data)
                self.assertTrue(w_sig.data["has_signature"])
                self.assertFalse(w_sig.data["signature_verified"])
                self.assertEqual(
                    w_sig.data["signature_status"], "pending_verification")

                c_sig = co1_client.post(
                    "/api/accounts/profile/signature/",
                    {"signature": self._make_signature_image_file(
                        "co_sig.png", (180, 31, 36))},
                    format="multipart",
                )
                self.assertEqual(c_sig.status_code, 200, c_sig.data)
                self.assertTrue(c_sig.data["has_signature"])
                self.assertFalse(c_sig.data["signature_verified"])

                # Settlement blocked until Administrator verifies both signatures
                unverified_try = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {"bundle_id": b_draft.claim_id,
                        "amount_paid": "10.000", "otp_code": fresh_code},
                    format="json",
                )
                self.assertEqual(unverified_try.status_code, 400)
                self.assertIn("verification", str(unverified_try.data).lower())

                # Non-admin cannot verify signature
                forbid_ver = co1_client.post(
                    f"/api/accounts/customuser/{self.worker1.pk}/verify-signature/",
                    {"verified": True},
                    format="json",
                )
                self.assertEqual(forbid_ver.status_code, 403)

                # Administrator verifies both signatures
                admin_client = APIClient()
                admin_client.force_authenticate(user=self.admin_user)
                v_w = admin_client.post(
                    f"/api/accounts/customuser/{self.worker1.pk}/verify-signature/",
                    {"verified": True},
                    format="json",
                )
                self.assertEqual(v_w.status_code, 200, v_w.data)
                self.assertTrue(v_w.data["signature_verified"])
                self.assertEqual(v_w.data["signature_status"], "verified")

                v_c = admin_client.post(
                    f"/api/accounts/customuser/{self.co1.pk}/verify-signature/",
                    {"verified": True},
                    format="json",
                )
                self.assertEqual(v_c.status_code, 200, v_c.data)
                self.assertTrue(v_c.data["signature_verified"])

                self.co1.refresh_from_db()
                co1_client.force_authenticate(user=self.co1)
                self.worker1.refresh_from_db()
                worker_client.force_authenticate(user=self.worker1)

                # Complete settlement with valid OTP -> auto-generates PNG receipt with both signatures
                pay_resp = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {
                        "bundle_id": b_draft.claim_id,
                        "amount_paid": "10.000",
                        "otp_code": fresh_code,
                        "remarks": "Verified in person",
                    },
                    format="json",
                )
                self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
                payment = Payment.objects.get(pk=pay_resp.data["payment_id"])
                self.assertTrue(bool(payment.receipt_image))
                self.assertEqual(payment.cash_office_id, "803")
                self.assertIsNotNone(payment.verified_otp_id)
                self.assertTrue(payment.verified_otp.is_used)
                with Image.open(payment.receipt_image.path) as receipt_img:
                    self.assertEqual(receipt_img.format, "PNG")
                    self.assertGreater(receipt_img.width, 1000)

                # Worker dashboard & payment page now move bundle from waiting_bundles to paid_history
                wp_after = worker_client.get(
                    "/api/finance/claim/worker-payments/")
                self.assertEqual(len(wp_after.data["waiting_bundles"]), 0)
                self.assertEqual(len(wp_after.data["paid_history"]), 1)
                self.assertTrue(
                    wp_after.data["paid_history"][0]["otp_verified"])
                self.assertTrue(
                    bool(wp_after.data["paid_history"][0]["receipt_image"]))
        finally:
            shutil.rmtree(temp_media, ignore_errors=True)

    def test_main_cash_office_migration_ledger_secondary_routing_and_assignment_mode(self):
        from rest_framework.test import APIClient
        from apps.stores.models import Store
        from apps.finance.models import Ledger, LedgerGroup, PaymentSettings
        from apps.finance.services import ApprovalService

        User = get_user_model()
        store_main_new = Store.objects.create(
            store_id="809", store_name="New Main Cash Office 809", active=True)
        co_new_main = User.objects.create_user(
            username="co_main_809", password="pw", role=self.role_cashier, full_name="CO Main 809"
        )
        co_new_main.accessible_stores.add(store_main_new)
        from django.contrib.auth.models import Permission
        perm_pay = Permission.objects.get(
            codename="single_payment_process", content_type__app_label="finance"
        )
        co_new_main.user_permissions.add(perm_pay)

        # Give worker1 a different first store (805) initially to prove full migration when Main Cash Office changes
        self.worker1.preferred_collection_store = self.store_sec
        self.worker1.save(update_fields=["preferred_collection_store"])

        # Create a bundle before changing Main Cash Office (untransferred -> Auto)
        b_worker1_default = self._create_bundle(
            self.worker1, amount="14.000", approve=True)
        # Create a manually transferred bundle that must preserve its transfer across Main Cash Office migration
        b_manual = self._create_bundle(
            self.worker1, amount="16.000", approve=True)
        co1_client = APIClient()
        co1_client.force_authenticate(user=self.co1)
        tr_resp = co1_client.post(
            f"/api/finance/claim/{b_manual.claim_id}/transfer-payment/",
            {"to_cash_office_id": "807", "to_cash_officer_id": self.co3.pk,
                "reason": "Manual route to Farwaniya"},
            format="json",
        )
        self.assertEqual(tr_resp.status_code, 200, tr_resp.data)

        # Admin updates Main Cash Office to 809 -> ALL users migrate their 1st store to 809,
        # preserving manually added secondary stores (worker2 stays secondary 805).
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        cfg_resp = admin_client.patch(
            "/api/finance/payment-settings/",
            {"default_collection_store": "809", "sync_default_store_workers": True},
            format="json",
        )
        self.assertEqual(cfg_resp.status_code, 200, cfg_resp.data)
        self.worker1.refresh_from_db()
        self.worker2.refresh_from_db()
        b_worker1_default.refresh_from_db()
        b_manual.refresh_from_db()

        self.assertEqual(self.worker1.preferred_collection_store_id, "809")
        self.assertIsNone(self.worker1.secondary_collection_store_id)
        self.assertEqual(self.worker2.preferred_collection_store_id, "809")
        self.assertEqual(self.worker2.secondary_collection_store_id, "805")
        # Untransferred worker1 bundle follows Main Cash Office when worker1 has no secondary store;
        # manually transferred bundle preserves 807 + CO3.
        self.assertEqual(b_worker1_default.assigned_cash_office_id, "809")
        self.assertEqual(b_manual.assigned_cash_office_id, "807")
        self.assertEqual(b_manual.assigned_cash_officer_id, self.co3.pk)

        # Manually assign secondary store 807 for worker1 in Workforce -> first store remains 809
        oa_client = APIClient()
        oa_client.force_authenticate(user=self.office_admin)
        wf_resp = oa_client.patch(
            f"/api/accounts/customuser/{self.worker1.pk}/",
            {"secondary_collection_store": "807"},
            format="json",
        )
        self.assertEqual(wf_resp.status_code, 200, wf_resp.data)
        self.worker1.refresh_from_db()
        self.assertEqual(self.worker1.preferred_collection_store_id, "809")
        self.assertEqual(self.worker1.secondary_collection_store_id, "807")

        # Create an Approved bundle lacking assigned_cash_office (simulating pre-ledger bundle) inside a Ledger,
        # and approve the Ledger -> ready-for-payment Ledger forces untransferred bundle to secondary store (807)
        b_for_ledger = self._create_bundle(
            self.worker1, amount="22.000", approve=True)
        b_for_ledger.assigned_cash_office = None
        b_for_ledger.save(update_fields=["assigned_cash_office"])

        grp = LedgerGroup.objects.create(
            group_name="Secondary Auto Select Group", created_by=self.office_admin)
        ledger = Ledger.objects.create(
            ledger_group=grp,
            total_amount=Decimal("22.000"),
            status="Draft",
            created_by=self.office_admin,
        )
        ledger.bundles.add(b_for_ledger)
        ApprovalService.start_workflow(ledger, actor=self.office_admin)
        ledger.refresh_from_db()
        b_for_ledger.refresh_from_db()
        self.assertEqual(ledger.status, "Approved")
        self.assertEqual(b_for_ledger.assigned_cash_office_id, "807")

        # API serialization exposes Auto vs Manual AND Main Cash Office can still pay 807
        main_client = APIClient()
        main_client.force_authenticate(user=co_new_main)
        claims_resp = main_client.get("/api/finance/claim/?no_page=true")
        self.assertEqual(claims_resp.status_code, 200)
        by_id = {row["claim_id"]: row for row in claims_resp.data}

        self.assertEqual(by_id[b_for_ledger.claim_id]
                         ["assigned_cash_office"], "807")
        self.assertEqual(by_id[b_for_ledger.claim_id]
                         ["cash_office_assignment_mode"], "auto_selected")
        self.assertEqual(by_id[b_for_ledger.claim_id]
                         ["cash_office_assignment_label"], "Auto")
        self.assertTrue(by_id[b_for_ledger.claim_id]["can_current_user_pay"])

        self.assertEqual(by_id[b_manual.claim_id]
                         ["assigned_cash_office"], "807")
        self.assertEqual(by_id[b_manual.claim_id]
                         ["cash_office_assignment_mode"], "manual_transfer")
        self.assertEqual(
            by_id[b_manual.claim_id]["cash_office_assignment_label"], "Manual")
        self.assertTrue(by_id[b_manual.claim_id]["can_current_user_pay"])

        # Main Cash Office (809) can generate OTP and settle an Auto secondary (807) bundle directly
        cfg = PaymentSettings.get_settings()
        cfg.require_signatures_for_auto_receipt = False
        cfg.save(update_fields=["require_signatures_for_auto_receipt"])

        otp_resp = main_client.post(
            f"/api/finance/claim/{b_for_ledger.claim_id}/create-otp/",
            {},
            format="json",
        )
        self.assertEqual(otp_resp.status_code, 201, otp_resp.data)

        from apps.finance.models import BundlePaymentOTP, Payment
        worker_client = APIClient()
        worker_client.force_authenticate(user=self.worker1)
        wp_resp = worker_client.get("/api/finance/claim/worker-payments/")
        self.assertEqual(wp_resp.status_code, 200)
        otp_row = next(
            w for w in wp_resp.data["waiting_bundles"] if w["claim_id"] == b_for_ledger.claim_id)
        otp_code = otp_row["active_otp"]["otp_code"]

        settle_resp = main_client.post(
            "/api/finance/payments/process-payment/",
            {
                "bundle_id": b_for_ledger.claim_id,
                "amount_paid": "22.000",
                "otp_code": otp_code,
            },
            format="json",
        )
        self.assertEqual(settle_resp.status_code, 201, settle_resp.data)
        b_for_ledger.refresh_from_db()
        self.assertEqual(b_for_ledger.status, "Paid")
        # Paid payment recorded under the Main Cash Office (809)
        payment = Payment.objects.get(pk=settle_resp.data["payment_id"])
        self.assertEqual(payment.cash_office_id, "809")

    def test_cash_officer_cannot_transfer_to_self_or_own_store(self):
        from django.contrib.auth.models import Permission
        from rest_framework.test import APIClient

        perm_pay = Permission.objects.get(
            codename="single_payment_process", content_type__app_label="finance"
        )
        co_hawally_peer = User.objects.create_user(
            username="co_hawally_peer",
            password="pw",
            role=self.role_cashier,
            full_name="CO Hawally Peer",
        )
        co_hawally_peer.accessible_stores.add(self.store_803, self.store_sec)
        co_hawally_peer.user_permissions.add(perm_pay)

        bundle = self._create_bundle(
            self.worker1, amount="15.000", approve=True)
        co1_client = APIClient()
        co1_client.force_authenticate(user=self.co1)

        # Cannot transfer to current cash officer (self)
        self_resp = co1_client.post(
            f"/api/finance/claim/{bundle.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.co1.pk, "to_cash_office_id": "803"},
            format="json",
        )
        self.assertEqual(self_resp.status_code, 400)

        # Cannot transfer to another officer at current cash officer's store (803)
        same_store_resp = co1_client.post(
            f"/api/finance/claim/{bundle.claim_id}/transfer-payment/",
            {"to_cash_officer_id": co_hawally_peer.pk, "to_cash_office_id": "803"},
            format="json",
        )
        self.assertEqual(same_store_resp.status_code, 400)

        # CAN transfer to peer officer at a different store (805)
        ok_resp = co1_client.post(
            f"/api/finance/claim/{bundle.claim_id}/transfer-payment/",
            {"to_cash_officer_id": co_hawally_peer.pk, "to_cash_office_id": "805"},
            format="json",
        )
        self.assertEqual(ok_resp.status_code, 200, ok_resp.data)

        # Admin cannot transfer to the exact same officer & store already assigned
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        dup_resp = admin_client.post(
            f"/api/finance/claim/{bundle.claim_id}/transfer-payment/",
            {"to_cash_officer_id": co_hawally_peer.pk, "to_cash_office_id": "805"},
            format="json",
        )
        self.assertEqual(dup_resp.status_code, 400)

    def test_same_department_technician_can_collect_with_otp_and_signature(self):
        import shutil
        import tempfile
        from django.contrib.auth.models import Permission
        from django.test import override_settings
        from rest_framework.test import APIClient
        from apps.finance.models import Payment

        other_dept = Department.objects.create(department_name="HVAC Ops")
        other_subdept = SubDepartment.objects.create(
            department=other_dept, sub_department_name="Chillers")
        perm_worker_pay = Permission.objects.get(
            codename="can_view_worker_payments", content_type__app_label="finance"
        )

        temp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=temp_media):
                tech_same = User.objects.create_user(
                    username="tech_same_dept",
                    password="pw",
                    role=self.role_tech,
                    full_name="Tech Same Dept",
                    employee_no="EMP-901",
                )
                tech_same.sub_departments.add(self.subdept)
                tech_same.user_permissions.add(perm_worker_pay)

                tech_other = User.objects.create_user(
                    username="tech_other_dept",
                    password="pw",
                    role=self.role_tech,
                    full_name="Tech Other Dept",
                )
                tech_other.sub_departments.add(other_subdept)
                tech_other.user_permissions.add(perm_worker_pay)

                # Office Administrator in same department IS eligible
                self.office_admin.sub_departments.add(self.subdept)

                # Other roles (e.g. Cash Officer) in same department must NOT be eligible
                cashier_same = User.objects.create_user(
                    username="cashier_same_dept",
                    password="pw",
                    role=self.role_cashier,
                    full_name="Cashier Same Dept",
                )
                cashier_same.sub_departments.add(self.subdept)

                bundle = self._create_bundle(
                    self.worker1, amount="25.000", approve=True)

                co1_client = APIClient()
                co1_client.force_authenticate(user=self.co1)

                # Eligible collectors: same-dept technicians and office admins (not worker1, not other dept, not cashier)
                elig_resp = co1_client.get(
                    f"/api/finance/claim/{bundle.claim_id}/eligible-collectors/")
                self.assertEqual(elig_resp.status_code, 200, elig_resp.data)
                elig_ids = {r["user_id"] for r in elig_resp.data}
                self.assertEqual(elig_ids, {tech_same.pk, self.office_admin.pk})

                # Reject other-dept technician
                bad_otp = co1_client.post(
                    f"/api/finance/claim/{bundle.claim_id}/create-otp/",
                    {"collector_id": tech_other.pk},
                    format="json",
                )
                self.assertEqual(bad_otp.status_code, 400)

                # Reject roles other than Technician / Office Administrator
                bad_role_otp = co1_client.post(
                    f"/api/finance/claim/{bundle.claim_id}/create-otp/",
                    {"collector_id": cashier_same.pk},
                    format="json",
                )
                self.assertEqual(bad_role_otp.status_code, 400)

                # Office Administrator in same department can receive an OTP,
                # and it shows on their Payment screen
                admin_otp = co1_client.post(
                    f"/api/finance/claim/{bundle.claim_id}/create-otp/",
                    {"collector_id": self.office_admin.pk},
                    format="json",
                )
                self.assertEqual(admin_otp.status_code, 201, admin_otp.data)
                self.assertEqual(
                    admin_otp.data["otp_status"]["collector_id"], self.office_admin.pk)
                oa_client = APIClient()
                oa_client.force_authenticate(user=self.office_admin)
                oa_wp = oa_client.get("/api/finance/claim/worker-payments/")
                self.assertEqual(oa_wp.status_code, 200)
                oa_wb = next(
                    w for w in oa_wp.data["waiting_bundles"] if w["claim_id"] == bundle.claim_id)
                self.assertIsNotNone(oa_wb["active_otp"])
                self.assertTrue(oa_wb["is_alternate_collector"])

                # Generate OTP for same-department technician
                ok_otp = co1_client.post(
                    f"/api/finance/claim/{bundle.claim_id}/create-otp/",
                    {"collector_id": tech_same.pk},
                    format="json",
                )
                self.assertEqual(ok_otp.status_code, 201, ok_otp.data)
                self.assertTrue(
                    ok_otp.data["otp_status"]["is_alternate_collector"])
                self.assertEqual(
                    ok_otp.data["otp_status"]["collector_id"], tech_same.pk)

                # Original worker does NOT see the OTP generated for tech_same
                orig_client = APIClient()
                orig_client.force_authenticate(user=self.worker1)
                orig_wp = orig_client.get(
                    "/api/finance/claim/worker-payments/")
                self.assertEqual(orig_wp.status_code, 200)
                orig_wb = next(
                    w for w in orig_wp.data["waiting_bundles"] if w["claim_id"] == bundle.claim_id)
                self.assertIsNone(orig_wb["active_otp"])

                # Receiving technician DOES see the OTP + original worker name
                col_client = APIClient()
                col_client.force_authenticate(user=tech_same)
                col_wp = col_client.get("/api/finance/claim/worker-payments/")
                self.assertEqual(col_wp.status_code, 200)
                col_wb = next(
                    w for w in col_wp.data["waiting_bundles"] if w["claim_id"] == bundle.claim_id)
                self.assertTrue(col_wb["is_alternate_collector"])
                self.assertEqual(
                    col_wb["original_worker_name"], "Worker Default 803")
                otp_code = col_wb["active_otp"]["otp_code"]

                # Cannot settle without verified signature on receiving technician
                no_sig_pay = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {
                        "bundle_id": bundle.claim_id,
                        "amount_paid": "25.000",
                        "otp_code": otp_code,
                        "collector_id": tech_same.pk,
                    },
                    format="json",
                )
                self.assertEqual(no_sig_pay.status_code, 400)

                # Upload & verify signatures for receiving technician and CO1
                tech_same.signature = self._make_signature_image_file(
                    "col_sig.png")
                tech_same.has_signature = True
                tech_same.signature_verified = True
                tech_same.save()
                self.co1.signature = self._make_signature_image_file(
                    "co_sig.png")
                self.co1.has_signature = True
                self.co1.signature_verified = True
                self.co1.save()
                self.co1 = User.objects.get(pk=self.co1.pk)
                co1_client.force_authenticate(user=self.co1)

                # Cannot settle for original worker using OTP generated for tech_same
                mismatch_pay = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {
                        "bundle_id": bundle.claim_id,
                        "amount_paid": "25.000",
                        "otp_code": otp_code,
                    },
                    format="json",
                )
                self.assertEqual(mismatch_pay.status_code, 400)

                # Settle cleanly with tech_same
                pay_resp = co1_client.post(
                    "/api/finance/payments/process-payment/",
                    {
                        "bundle_id": bundle.claim_id,
                        "amount_paid": "25.000",
                        "otp_code": otp_code,
                        "collector_id": tech_same.pk,
                    },
                    format="json",
                )
                self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
                payment = Payment.objects.get(pk=pay_resp.data["payment_id"])
                self.assertEqual(payment.collected_by_id, tech_same.pk)
                self.assertTrue(bool(payment.receipt_image))

                # Receiving technician sees payment history with original worker name
                col_after = col_client.get(
                    "/api/finance/claim/worker-payments/")
                col_paid = next(
                    p for p in col_after.data["paid_history"] if p["claim_id"] == bundle.claim_id)
                self.assertTrue(col_paid["is_collected_for_other"])
                self.assertEqual(
                    col_paid["original_worker_name"], "Worker Default 803")

                # Original worker sees payment history with received technician name
                orig_after = orig_client.get(
                    "/api/finance/claim/worker-payments/")
                orig_paid = next(
                    p for p in orig_after.data["paid_history"] if p["claim_id"] == bundle.claim_id)
                self.assertTrue(orig_paid["is_collected_by_other"])
                self.assertEqual(
                    orig_paid["collected_by_name"], "Tech Same Dept")
        finally:
            shutil.rmtree(temp_media, ignore_errors=True)


class CreditBillMainCashOfficeTestCase(TestCase):
    def setUp(self):
        from apps.finance.models import LedgerBatch

        self.dept = Department.objects.create(department_name="Maintenance")
        self.sub_dept = SubDepartment.objects.create(
            sub_department_name="Electrical", department=self.dept
        )
        self.batch = LedgerBatch.objects.create(
            batch_name="Electrical Batch", active=True)
        self.batch.sub_departments.add(self.sub_dept)

        self.main_store, _ = Store.objects.get_or_create(
            store_id="803", defaults={"store_name": "Main Cash Office", "type": "HYPER_MARKET", "active": True}
        )
        self.branch_store, _ = Store.objects.get_or_create(
            store_id="807", defaults={"store_name": "Branch Cash Office", "type": "SUPER_MARKET", "active": True}
        )

        self.tech_role, _ = Role.objects.get_or_create(role_name="Technician")
        self.office_admin_role, _ = Role.objects.get_or_create(
            role_name="Office Administrator")
        self.co_role, _ = Role.objects.get_or_create(role_name="Cash Officer")

        self.worker = User.objects.create_user(
            username="tech_credit_1",
            password="password",
            role=self.tech_role,
            full_name="Tech Credit Worker",
            preferred_collection_store=self.branch_store,
        )
        self.worker.sub_departments.add(self.sub_dept)

        self.office_admin = User.objects.create_user(
            username="office_admin_credit",
            password="password",
            role=self.office_admin_role,
            full_name="Sarah Office Admin",
        )
        self.main_co = User.objects.create_user(
            username="main_co_credit",
            password="password",
            role=self.co_role,
            full_name="Main CO Officer",
        )
        self.main_co.accessible_stores.add(self.main_store)

        self.branch_co = User.objects.create_user(
            username="branch_co_credit",
            password="password",
            role=self.co_role,
            full_name="Branch CO Officer",
        )
        self.branch_co.accessible_stores.add(self.branch_store)

        self.cfg = PaymentSettings.get_settings()
        self.cfg.default_collection_store = self.main_store
        self.cfg.require_otp_for_single_payment = True
        self.cfg.require_signatures_for_auto_receipt = False
        self.cfg.save()

        self.exp_type = ExpenseType.objects.create(
            department=self.dept,
            expense_name="Credit Materials",
            required=False,
            approve_required=True,
        )
        self.status_open, _ = Status.objects.get_or_create(status_name="Open")
        self.priority, _ = Priority.objects.get_or_create(
            department=self.dept, priority_name="Medium", defaults={"level": 2}
        )
        self.nature = WorkNature.objects.create(
            nature_name="Lighting", sub_department=self.sub_dept, default_priority=self.priority
        )
        self.ticket = Ticket.objects.create(
            work_order_no="WO-CR-101",
            title="Credit Bill Ticket",
            store=self.branch_store,
            department=self.dept,
            nature=self.nature,
            status=self.status_open,
            priority=self.priority,
            created_by=self.worker,
            approved_by=self.worker,  # approved: its expenses count
        )

    def test_credit_bill_lifecycle_and_main_cash_office_only_settlement(self):
        from rest_framework.test import APIClient

        regular_exp = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("10.000"),
            expense_date=timezone.now().date(),
            remarks="Regular taxi",
            approved=True,
        )
        credit_exp = Expense.objects.create(
            ticket=self.ticket,
            worker=self.worker,
            expense_type=self.exp_type,
            amount=Decimal("45.000"),
            expense_date=timezone.now().date(),
            remarks="Supplier credit invoice",
            approved=False,
        )

        office_client = APIClient()
        office_client.force_authenticate(user=self.office_admin)

        # 0. A vendor is required: approving as credit without one is refused,
        #    and nothing is half-applied (expense stays unapproved and not credit).
        no_vendor_resp = office_client.post(
            f"/api/finance/expense/{credit_exp.expense_id}/action/",
            {"action": "APPROVED", "mark_as_credit": True,
                "comments": "Vendor credit bill"},
            format="json",
        )
        self.assertEqual(no_vendor_resp.status_code, 400, no_vendor_resp.data)
        self.assertIn("vendor", str(no_vendor_resp.data["detail"]).lower())
        credit_exp.refresh_from_db()
        self.assertFalse(credit_exp.approved)
        self.assertFalse(credit_exp.is_credit)

        # Add the vendor on the spot through the vendors API
        vendor_resp = office_client.post(
            "/api/finance/vendors/", {"vendor_name": "  Gulf   Pipes  Trading ", "phone": "55512345"}, format="json")
        self.assertEqual(vendor_resp.status_code, 201, vendor_resp.data)
        self.assertEqual(vendor_resp.data["vendor_name"], "Gulf Pipes Trading")
        dup_resp = office_client.post(
            "/api/finance/vendors/", {"vendor_name": "gulf pipes trading"}, format="json")
        self.assertEqual(dup_resp.status_code, 400)
        vendor_id = vendor_resp.data["vendor_id"]

        # 1. Approve credit_exp AND mark as credit in one step
        act_resp = office_client.post(
            f"/api/finance/expense/{credit_exp.expense_id}/action/",
            {"action": "APPROVED", "mark_as_credit": True,
                "comments": "Vendor credit bill", "vendor": vendor_id},
            format="json",
        )
        self.assertEqual(act_resp.status_code, 200, act_resp.data)
        credit_exp.refresh_from_db()
        self.assertTrue(credit_exp.approved)
        self.assertTrue(credit_exp.is_credit)
        self.assertEqual(credit_exp.vendor_id, vendor_id)
        self.assertEqual(act_resp.data["expense"]["vendor_detail"]["vendor_name"], "Gulf Pipes Trading")

        # Rename a vendor: name is re-cased, duplicates of another vendor are refused
        other_resp = office_client.post(
            "/api/finance/vendors/", {"vendor_name": "al noor electricals"}, format="json")
        self.assertEqual(other_resp.status_code, 201, other_resp.data)
        rename_resp = office_client.patch(
            f"/api/finance/vendors/{vendor_id}/", {"vendor_name": "gulf pipes and fittings"}, format="json")
        self.assertEqual(rename_resp.status_code, 200, rename_resp.data)
        self.assertEqual(rename_resp.data["vendor_name"], "Gulf Pipes and Fittings")
        clash_resp = office_client.patch(
            f"/api/finance/vendors/{vendor_id}/", {"vendor_name": "AL NOOR electricals"}, format="json")
        self.assertEqual(clash_resp.status_code, 400)

        # Change the vendor of a Credit Bill on edit; cannot clear it
        change_resp = office_client.patch(
            f"/api/finance/expense/{credit_exp.expense_id}/",
            {"vendor": other_resp.data["vendor_id"]}, format="json")
        self.assertEqual(change_resp.status_code, 200, change_resp.data)
        credit_exp.refresh_from_db()
        self.assertEqual(credit_exp.vendor_id, other_resp.data["vendor_id"])
        clear_resp = office_client.patch(
            f"/api/finance/expense/{credit_exp.expense_id}/", {"vendor": None}, format="json")
        self.assertEqual(clear_resp.status_code, 400)
        # A normal bill cannot get a vendor by edit
        normal_vendor_resp = office_client.patch(
            f"/api/finance/expense/{regular_exp.expense_id}/", {"vendor": vendor_id}, format="json")
        self.assertEqual(normal_vendor_resp.status_code, 400)

        # Moving an approved normal bill to credit also needs a vendor
        mark_resp = office_client.post(
            f"/api/finance/expense/{regular_exp.expense_id}/mark-credit/", {"is_credit": True}, format="json")
        self.assertEqual(mark_resp.status_code, 400)
        regular_exp.refresh_from_db()
        self.assertFalse(regular_exp.is_credit)
        self.assertEqual(credit_exp.worker_id, self.worker.pk)
        self.assertEqual(credit_exp.credit_assigned_to_id,
                         self.office_admin.pk)

        # 2. Unclaimed workers pool separates worker vs Office Admin credit pool
        pool_resp = office_client.get("/api/finance/claim/unclaimed-workers/")
        self.assertEqual(pool_resp.status_code, 200)
        worker_pool = next(
            w for w in pool_resp.data if w["id"] == self.worker.pk and not w["is_credit_payee"]
        )
        credit_pool = next(
            w for w in pool_resp.data if w["id"] == self.office_admin.pk and w["is_credit_payee"]
        )
        self.assertEqual(worker_pool["unclaimed_count"], 1)
        self.assertEqual(worker_pool["unclaimed_total"], 10.0)
        self.assertEqual(credit_pool["unclaimed_count"], 1)
        self.assertEqual(credit_pool["unclaimed_total"], 45.0)

        # 3. Cannot mix regular + credit expenses in one bundle
        mix_resp = office_client.post(
            "/api/finance/claim/create-bundle/",
            {
                "worker_id": self.worker.pk,
                "expense_ids": [regular_exp.expense_id, credit_exp.expense_id],
                "remarks": "Mixed attempt",
            },
            format="json",
        )
        self.assertEqual(mix_resp.status_code, 400)

        # 4. Create Credit Bundle -> locked to Main Cash Office (803)
        bundle_resp = office_client.post(
            "/api/finance/claim/create-bundle/",
            {
                "worker_id": self.office_admin.pk,
                "expense_ids": [credit_exp.expense_id],
                "remarks": "Credit Bill Settlement",
            },
            format="json",
        )
        self.assertEqual(bundle_resp.status_code, 201, bundle_resp.data)
        bundle = WorkerClaim.objects.get(pk=bundle_resp.data["claim_id"])
        self.assertTrue(bundle.is_credit_bundle)
        self.assertEqual(bundle.worker_id, self.office_admin.pk)
        self.assertEqual(bundle.assigned_cash_office_id,
                         self.main_store.store_id)
        bundle.status = "Approved"
        bundle.save(update_fields=["status"])

        # 5. Cannot transfer Credit Bundle away from Main Cash Office
        main_co_client = APIClient()
        main_co_client.force_authenticate(user=self.main_co)
        xfer_resp = main_co_client.post(
            f"/api/finance/claim/{bundle.claim_id}/transfer-payment/",
            {"to_cash_officer_id": self.branch_co.pk,
                "to_cash_office_id": self.branch_store.store_id},
            format="json",
        )
        self.assertEqual(xfer_resp.status_code, 400)

        # 6. Branch Cash Officer (807) CANNOT generate OTP or settle Credit Bundle
        branch_co_client = APIClient()
        branch_co_client.force_authenticate(user=self.branch_co)
        branch_otp_resp = branch_co_client.post(
            f"/api/finance/claim/{bundle.claim_id}/create-otp/", {}, format="json"
        )
        self.assertEqual(branch_otp_resp.status_code, 400)

        # 7. Main Cash Officer (803) CAN generate OTP, Office Admin sees it, and Main CO settles it
        main_otp_resp = main_co_client.post(
            f"/api/finance/claim/{bundle.claim_id}/create-otp/", {}, format="json"
        )
        self.assertEqual(main_otp_resp.status_code, 201, main_otp_resp.data)

        oa_payments = office_client.get("/api/finance/claim/worker-payments/")
        self.assertEqual(oa_payments.status_code, 200)
        waiting_row = next(
            w for w in oa_payments.data["waiting_bundles"] if w["claim_id"] == bundle.claim_id)
        self.assertTrue(waiting_row["is_credit_bundle"])
        otp_code = waiting_row["active_otp"]["otp_code"]

        pay_resp = main_co_client.post(
            "/api/finance/payments/process-payment/",
            {
                "bundle_id": bundle.claim_id,
                "amount_paid": "45.000",
                "otp_code": otp_code,
            },
            format="json",
        )
        self.assertEqual(pay_resp.status_code, 201, pay_resp.data)
        payment = Payment.objects.get(pk=pay_resp.data["payment_id"])
        self.assertEqual(payment.cash_office_id, self.main_store.store_id)
        self.assertEqual(payment.collected_by_id, self.office_admin.pk)

        # 8. Cannot unmark credit once claimed/paid
        unmark_resp = office_client.post(
            f"/api/finance/expense/{credit_exp.expense_id}/mark-credit/",
            {"is_credit": False},
            format="json",
        )
        self.assertEqual(unmark_resp.status_code, 400)
