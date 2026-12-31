from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from apps.accounts.models import Role
from apps.stores.models import Store, Department, SubDepartment
from apps.maintenance.models import Ticket, Status, Priority, WorkNature, Allocation, WorkLog
from apps.reports.metrics_engine import get_dashboard_metrics
from apps.reports.models import ReportDefinition

User = get_user_model()

class DashboardMetricsEngineTest(TestCase):
    def setUp(self):
        self.role_admin = Role.objects.create(role_name='Administrator')
        self.role_tech = Role.objects.create(role_name='Technician')
        self.role_office = Role.objects.create(role_name='Office Administrator')

        self.admin_user = User.objects.create_user(
            username='admin_user',
            password='password123',
            employee_no='E101',
            role=self.role_admin,
            active=True
        )

        self.tech_user = User.objects.create_user(
            username='tech_user',
            password='password123',
            employee_no='E102',
            role=self.role_tech,
            active=True
        )

        self.dept = Department.objects.create(department_name='Maintenance Dept')
        self.subdept = SubDepartment.objects.create(department=self.dept, sub_department_name='HVAC')
        self.store = Store.objects.create(store_name='Central Store', active=True)
        self.status_open = Status.objects.create(status_name='Open', order=1)
        self.status_completed = Status.objects.create(status_name='Completed', order=2)
        self.priority = Priority.objects.create(department=self.dept, priority_name='High', level=2)
        self.nature = WorkNature.objects.create(nature_name='HVAC Repair', sub_department=self.subdept)

        self.ticket = Ticket.objects.create(
            store=self.store,
            department=self.dept,
            nature=self.nature,
            priority=self.priority,
            status=self.status_open,
            title='AC Unit Leak',
            description='Fix water leakage',
            created_by=self.admin_user,
            approved_by=self.admin_user,  # approved: its costs count
        )

        self.alloc = Allocation.objects.create(
            ticket=self.ticket,
            worker=self.tech_user,
            assigned_by=self.admin_user,
            planned_hours=4.0
        )

        self.worklog = WorkLog.objects.create(
            ticket=self.ticket,
            worker=self.tech_user,
            allocation=self.alloc,
            work_date='2026-09-01',
            hours=3.5,
            hourly_rate=15.0,
            labour_amount=52.5,
            work_done='Repaired drainage pipe'
        )

    def test_get_dashboard_metrics_for_admin(self):
        metrics = get_dashboard_metrics(self.admin_user)
        self.assertIn('summary', metrics)
        self.assertEqual(metrics['summary']['total_tickets'], 1)
        self.assertEqual(metrics['summary']['open'], 1)
        self.assertEqual(metrics['worklog_summary']['total_logged_hours'], 3.5)
        self.assertEqual(metrics['worklog_summary']['total_planned_hours'], 4.0)

    def test_get_dashboard_metrics_for_technician(self):
        metrics = get_dashboard_metrics(self.tech_user)
        self.assertIn('summary', metrics)
        self.assertEqual(metrics['summary']['total_tickets'], 1)
        self.assertEqual(len(metrics['worker_performance']), 1)
        self.assertEqual(metrics['worker_performance'][0]['planned_hours'], 4.0)
        self.assertEqual(metrics['worker_performance'][0]['logged_hours'], 3.5)
        self.assertGreater(metrics['worker_performance'][0]['efficiency_pct'], 100.0)


class ReportDefinitionAccessTest(TestCase):
    """A normal (not superuser) user of saved reports."""
    url = '/api/reports/definitions/'

    def setUp(self):
        self.role = Role.objects.create(role_name='Administrator')
        self.user = User.objects.create_user(username='normal', password='x', role=self.role, active=True)
        self.owner = User.objects.create_superuser(username='owner', password='x', active=True)
        self.own = self.make('own', self.user)
        self.public = self.make('public', self.owner, is_public=True)
        self.shared = self.make('shared', self.owner, shared_roles=['Management', 'Administrator'])
        self.make('private', self.owner)
        self.make('no roles', self.owner, shared_roles=[])
        # A role whose name only contains the user's role name must not match.
        self.make('other role', self.owner, shared_roles=['Office Administrator'])
        # Visible for three reasons, but must be listed once.
        self.make('all', self.user, is_public=True, shared_roles=['Administrator'])

    def make(self, name, user, **extra):
        return ReportDefinition.objects.create(
            name=name, data_source='maintenance.ticket', definition={'columns': []},
            created_by=user, **extra)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_lists_own_public_and_shared_reports_once(self):
        response = self.client_for(self.user).get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(
            [r['name'] for r in response.json()], ['own', 'public', 'shared', 'all'])

    def test_user_without_a_role(self):
        from django.contrib.auth.models import Permission
        user = User.objects.create_user(username='norole', password='x', active=True)
        user.user_permissions.add(Permission.objects.get(
            codename='can_generate_report', content_type__app_label='reports'))
        response = self.client_for(user).get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual([r['name'] for r in response.json()], ['public', 'all'])

    def test_only_the_creator_can_change_a_visible_report(self):
        client = self.client_for(self.user)
        for report in (self.public, self.shared):
            url = f'{self.url}{report.pk}/'
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.patch(url, {'name': 'x'}, format='json').status_code, 403)
            self.assertEqual(client.delete(url).status_code, 403)
            self.assertEqual(client.post(f'{url}duplicate/').status_code, 201)
        url = f'{self.url}{self.own.pk}/'
        self.assertEqual(client.patch(url, {'name': 'x'}, format='json').status_code, 200)
        self.assertEqual(client.delete(url).status_code, 204)
        self.assertEqual(self.client_for(self.owner).delete(
            f'{self.url}{self.public.pk}/').status_code, 204)
