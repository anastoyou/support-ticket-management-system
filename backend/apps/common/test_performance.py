"""
Guards against slow list endpoints: the number of queries must not grow with the number of
rows, and large JSON responses must be compressed.
"""
import gzip
import json

from django.db import connection
from django.http import HttpResponse, StreamingHttpResponse
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.accounts.models import CustomUser, Role
from apps.common.middleware import ApiGZipMiddleware
from apps.common.models import Media, MediaCategory
from apps.finance.models import (
    ApprovalInstance, ApprovalStep, ApprovalWorkflow, Expense, ExpenseType, Ledger, LedgerGroup,
    Reconciliation, WorkerClaim,
)
from apps.maintenance.models import (
    Allocation, Priority, Status, Ticket, WorkLog, WorkNature,
)
from apps.stores.models import (
    Area, Department, Store, StoreDepartmentThrottle, SubDepartment,
    check_location_approval_throttle, location_approval_throttle_alerts,
)


class ListQueryCountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = CustomUser.objects.create_superuser(
            username='perf_admin', password='x', email='perf@example.com', full_name='Perf Admin')
        cls.department = Department.objects.create(
            department_name='Perf Dept', location_approval_throttle=2)
        cls.sub_department = SubDepartment.objects.create(
            department=cls.department, sub_department_name='Perf Sub')
        cls.priority = Priority.objects.filter(department=cls.department).first()
        cls.nature = WorkNature.objects.filter(sub_department=cls.sub_department).first()
        cls.status, _ = Status.objects.get_or_create(status_name='Location Approval')
        cls.category = MediaCategory.objects.create(
            department=cls.department, category_name='Perf Category')
        cls.area = Area.objects.create(area_name='Perf Area')
        cls.add_rows(0, 2)

    @classmethod
    def add_rows(cls, start, stop):
        """Each row gets its own store, role and worker, so nothing is shared between rows."""
        for i in range(start, stop):
            store = Store.objects.create(
                store_id=f'P{i}', store_name=f'Perf Store {i}', short_code=f'P{i}', area=cls.area)
            role = Role.objects.create(role_name=f'Perf Technician {i}')
            worker = CustomUser.objects.create(
                username=f'perf_worker_{i}', full_name=f'Perf Worker {i}', role=role, active=True)
            worker.sub_departments.add(cls.sub_department)
            worker.accessible_stores.add(store)
            ticket = Ticket.objects.create(
                store=store, department=cls.department, nature=cls.nature, priority=cls.priority,
                status=cls.status, created_by=worker, title=f'Perf {i}', description='x',
                work_order_no=f'PERF-{i}')
            allocation = Allocation.objects.create(ticket=ticket, worker=worker, planned_hours=1)
            WorkLog.objects.create(
                ticket=ticket, worker=worker, allocation=allocation, hours=1,
                work_date='2026-01-01', hourly_rate=1, labour_amount=1)
            Media.objects.create(
                ticket=ticket, uploaded_by=worker, category=cls.category,
                file_name='a.txt', file_url='a.txt')

    def _count(self, url):
        client = APIClient()
        client.force_authenticate(CustomUser.objects.get(pk=self.admin.pk))
        with CaptureQueriesContext(connection, ) as queries:
            response = client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return len(queries)

    def test_query_count_does_not_grow_with_rows(self):
        # RoleSerializer looks up each distinct role's permissions once: 2 queries per new role.
        per_new_role = 2
        urls = {
            '/api/accounts/customuser/': per_new_role,
            '/api/maintenance/ticket/?page_size=100': per_new_role,
            '/api/maintenance/worklog/': per_new_role,
            '/api/maintenance/allocation/': per_new_role,
            '/api/maintenance/tickethistory/': per_new_role,
            '/api/common/media/': 0,
            '/api/reports/dashboard-metrics/': 0,
        }
        before = {url: self._count(url) for url in urls}
        added = 6
        self.add_rows(2, 2 + added)
        for url, allowed_per_row in urls.items():
            with self.subTest(url=url):
                self.assertLessEqual(
                    self._count(url), before[url] + allowed_per_row * added)

    def test_large_lists_are_paged_only_without_a_filter(self):
        self.add_rows(2, 5)
        client = APIClient()
        client.force_authenticate(self.admin)
        ticket = Ticket.objects.get(work_order_no='PERF-1')
        worker = ticket.created_by_id
        for path in ('common/media', 'maintenance/worklog',
                     'maintenance/allocation', 'maintenance/tickethistory'):
            with self.subTest(path=path):
                pages, url = [], f'/api/{path}/?page_size=2'
                while url:
                    body = client.get(url).json()
                    self.assertLessEqual(len(body['results']), 2)
                    pages += [json.dumps(row, sort_keys=True) for row in body['results']]
                    url = body['next']
                self.assertEqual(len(pages), body['count'])
                self.assertEqual(len(set(pages)), body['count'])
                self.assertIn('results', client.get(f'/api/{path}/').json())
                rows = client.get(f'/api/{path}/?ticket={ticket.pk}').json()
                self.assertIsInstance(rows, list)
                self.assertTrue(rows)
        # What the timesheet print asks for.
        rows = client.get(f'/api/maintenance/worklog/?worker={worker}'
                          '&from_date=2026-01-01&to_date=2026-01-31').json()
        self.assertEqual(len(rows), 1)

    def test_nested_users_never_include_the_password(self):
        ticket = Ticket.objects.get(work_order_no='PERF-1')
        worker = ticket.created_by
        worker.set_password('secret')
        worker.save()
        Reconciliation.objects.create(
            ticket=ticket, verified_by=worker, labour_total=1, expense_total=1,
            material_total=1, grand_total=1)
        client = APIClient()
        client.force_authenticate(self.admin)
        media = client.get(f'/api/common/media/?ticket={ticket.pk}')
        self.assertEqual(media.json()[0]['uploaded_by'], {
            'user_id': worker.pk, 'username': worker.username, 'full_name': worker.full_name,
            'employee_no': worker.employee_no, 'profile_image': None, 'role': worker.role_id})
        reconciliation = client.get('/api/finance/reconciliation/')
        self.assertEqual(reconciliation.json()[0]['verified_by']['user_id'], worker.pk)
        for response in (media, reconciliation):
            self.assertNotIn(b'password', response.content)
            self.assertNotIn(worker.password.encode(), response.content)

    def test_queries_do_not_join_many_tables(self):
        """
        Postgres plans a query on every request and the time explodes with the number of
        joins: one expense took 0.76 s on the live server, nearly all of it planning.
        """
        ticket = Ticket.objects.get(work_order_no='PERF-1')
        worker = ticket.created_by
        expense_type = ExpenseType.objects.create(
            department=self.department, expense_name='Perf Type')
        claim = WorkerClaim.objects.create(worker=worker, status='Approved')
        expenses = [
            Expense.objects.create(
                ticket=ticket, worker=worker, added_by=self.admin, expense_type=expense_type,
                amount=1, expense_date='2026-01-01', approved=True, **extra)
            for extra in ({'claim': claim, 'is_claimed': True}, {})
        ]
        group = LedgerGroup.objects.create(group_name='Perf Group', created_by=self.admin)
        ledger = Ledger.objects.create(ledger_group=group, created_by=self.admin)
        ledger.bundles.add(claim)
        ledger.expenses.add(expenses[0])
        workflow = ApprovalWorkflow.objects.create(
            name='Perf Flow', entity_type='Bundle', is_active=False)
        step = ApprovalStep.objects.create(workflow=workflow, step_order=1, step_name='Perf Step')
        approvals = [
            ApprovalInstance.objects.create(step=step, **target)
            for target in ({'claim': claim}, {'ledger': ledger}, {'expense': expenses[1]})
        ]

        client = APIClient()
        client.force_authenticate(self.admin)
        for url in (
                '/api/finance/approvals/?page_size=all',
                '/api/finance/approvals/?page_size=all&summary=short',
                *(f'/api/finance/approvals/{a.pk}/' for a in approvals),
                '/api/maintenance/ticket/', f'/api/maintenance/ticket/{ticket.pk}/',
                '/api/finance/expense/', f'/api/finance/expense/{expenses[0].pk}/',
                '/api/finance/claim/', f'/api/finance/claim/{claim.pk}/',
                '/api/finance/ledgers/', f'/api/finance/ledgers/{ledger.pk}/',
                '/api/finance/ledgers/available-approved-expenses/'):
            with self.subTest(url=url):
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json())
                self.assertLessEqual(max(q['sql'].count(' JOIN ') for q in queries), 8)

    def test_short_approvals_match_the_full_ones(self):
        ticket = Ticket.objects.get(work_order_no='PERF-1')
        worker = ticket.created_by
        store = Store.objects.get(pk='P0')
        expense_type = ExpenseType.objects.create(
            department=self.department, expense_name='Perf Type')
        workflow = ApprovalWorkflow.objects.create(
            name='Perf Flow', entity_type='Bundle', is_active=False)
        step = ApprovalStep.objects.create(workflow=workflow, step_order=1, step_name='Perf Step')

        def expense(**extra):
            return Expense.objects.create(
                worker=worker, added_by=self.admin, expense_type=expense_type, amount=1,
                expense_date='2026-01-01', approved=True, **extra)

        def claim(**extra):
            return WorkerClaim.objects.create(worker=worker, status='In Review', **extra)

        with_store, with_ticket = claim(), claim(ticket=ticket)
        expense(claim=with_store, responsible_store=store)
        expense(claim=with_store)
        expense(claim=with_ticket, ticket=ticket)
        ledger = Ledger.objects.create(created_by=self.admin, store=store)
        ledger.bundles.add(with_store)
        for target in (
                {'claim': with_store}, {'claim': with_ticket}, {'claim': claim()},
                {'ledger': ledger}, {'ledger': Ledger.objects.create(created_by=self.admin)},
                {'expense': expense(responsible_store=store)}, {'expense': expense(ticket=ticket)},
                {'expense': expense()}):
            ApprovalInstance.objects.create(step=step, **target)

        client = APIClient()
        client.force_authenticate(self.admin)
        url = '/api/finance/approvals/?page_size=all'
        full, short = client.get(url).json(), client.get(f'{url}&summary=short').json()
        self.assertEqual(len(short), 8)
        for a, b in zip(full, short):
            a_target, b_target = a.pop('target_summary'), b.pop('target_summary')
            self.assertEqual(a, b)
            self.assertLessEqual(b_target.items(), {
                k: v for k, v in a_target.items() if not isinstance(v, (list, dict))}.items())
            self.assertEqual(
                b_target.keys() ^ {'type', 'id', 'label', 'amount', 'store_name'},
                set() if a['ledger'] else {'worker'})

    def test_tickets_can_be_filtered_by_approved_date(self):
        """A local import of F inside get_queryset once made this filter a server error."""
        Ticket.objects.filter(work_order_no='PERF-1').update(approved_date='2026-01-15T10:00:00Z')
        client = APIClient()
        client.force_authenticate(self.admin)
        for dates in ('from_date=2026-01-01&to_date=2026-01-31', 'from_date=2026-01-01',
                      'to_date=2026-01-31'):
            with self.subTest(dates=dates):
                response = client.get(f'/api/maintenance/ticket/?date_type=approved&{dates}')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    [t['work_order_no'] for t in response.json()['results']], ['PERF-1'])

    def test_superuser_can_search_users(self):
        client = APIClient()
        client.force_authenticate(self.admin)
        response = client.get('/api/accounts/customuser/?search=perf_worker_1')
        self.assertEqual([u['username'] for u in response.json()], ['perf_worker_1'])

    def test_throttle_alerts_match_the_single_pair_check(self):
        self.add_rows(2, 4)
        first = Store.objects.get(pk='P0')
        StoreDepartmentThrottle.objects.create(
            store=first, department=self.department, throttle_limit=1)
        Store.objects.filter(pk='P1').update(location_approval_throttle=0)
        Store.objects.filter(pk='P2').update(location_approval_throttle=1)

        stores = list(Store.objects.order_by('pk'))
        departments = list(Department.objects.order_by('pk'))
        expected = []
        for store in stores:
            for department in departments:
                result = check_location_approval_throttle(store, department)
                if result['count'] > 0:
                    expected.append((
                        store.pk, department.pk, result['count'], result['limit'],
                        result['is_throttled'], result['pending_tickets']))
        actual = [
            (a['store_id'], a['department_id'], a['count'], a['limit'],
             a['is_throttled'], a['pending_tickets'])
            for a in location_approval_throttle_alerts(stores, departments)
        ]
        self.assertEqual(actual, expected)
        self.assertEqual({a[0] for a in actual}, {'P0', 'P2', 'P3'})


class ApiGZipMiddlewareTests(TestCase):
    def _run(self, response):
        request = RequestFactory().get('/', HTTP_ACCEPT_ENCODING='gzip')
        return ApiGZipMiddleware(lambda r: response)(request)

    def test_json_is_compressed(self):
        payload = json.dumps(['row'] * 500).encode()
        response = self._run(HttpResponse(payload, content_type='application/json'))
        self.assertEqual(response.headers['Content-Encoding'], 'gzip')
        self.assertEqual(gzip.decompress(response.content), payload)

    def test_media_and_streams_are_left_alone(self):
        image = self._run(HttpResponse(b'x' * 5000, content_type='image/png'))
        stream = self._run(StreamingHttpResponse([b'x' * 5000], content_type='text/event-stream'))
        self.assertNotIn('Content-Encoding', image.headers)
        self.assertNotIn('Content-Encoding', stream.headers)
