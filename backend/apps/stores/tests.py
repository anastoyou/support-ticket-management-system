from django.test import TestCase
from django.contrib.auth import get_user_model
from apps.stores.models import Store, StoreType

User = get_user_model()


class StoreManagerSignalTests(TestCase):
    def setUp(self):
        self.user1 = User.objects.create_user(
            username="manager1",
            employee_no="EMP001",
            full_name="Manager One"
        )
        self.user2 = User.objects.create_user(
            username="manager2",
            employee_no="EMP002",
            full_name="Manager Two"
        )
        self.store1 = Store.objects.create(
            store_id="ST001",
            store_name="Store One",
            type=StoreType.SUPER_MARKET
        )
        self.store2 = Store.objects.create(
            store_id="ST002",
            store_name="Store Two",
            type=StoreType.HYPER_MARKET
        )
        self.other_store = Store.objects.create(
            store_id="ST003",
            store_name="Other Store",
            type=StoreType.SUPER_MARKET
        )

    def test_assign_manager_adds_to_accessible_stores(self):
        self.store1.manager = self.user1
        self.store1.save()

        self.assertIn(self.store1, self.user1.accessible_stores.all())

    def test_change_manager_removes_old_store_keeps_other_accessible_stores(self):
        # Setup: user1 manages store1 and also has manual access to other_store
        self.store1.manager = self.user1
        self.store1.save()
        self.user1.accessible_stores.add(self.other_store)

        self.assertIn(self.store1, self.user1.accessible_stores.all())
        self.assertIn(self.other_store, self.user1.accessible_stores.all())

        # Change store1 manager to user2
        self.store1.manager = self.user2
        self.store1.save()

        # store1 must be removed from user1.accessible_stores
        self.assertNotIn(self.store1, self.user1.accessible_stores.all())
        # other_store must remain in user1.accessible_stores
        self.assertIn(self.other_store, self.user1.accessible_stores.all())

        # user2 should now have store1
        self.assertIn(self.store1, self.user2.accessible_stores.all())

    def test_reassign_manager_to_another_store(self):
        # User1 manages store1 and has access to other_store
        self.store1.manager = self.user1
        self.store1.save()
        self.user1.accessible_stores.add(self.other_store)

        # Move user1 to manage store2
        self.store2.manager = self.user1
        self.store2.save()

        # store1 (previous store) removed from user1.accessible_stores
        self.assertNotIn(self.store1, self.user1.accessible_stores.all())
        # store2 (new store) added to user1.accessible_stores
        self.assertIn(self.store2, self.user1.accessible_stores.all())
        # other_store preserved in user1.accessible_stores
        self.assertIn(self.other_store, self.user1.accessible_stores.all())


from rest_framework.test import APITestCase
from apps.accounts.models import Role, CustomUser
from apps.stores.models import Department, SubDepartment, StoreDepartmentThrottle


class ThrottleSettingsAPITests(APITestCase):
    def setUp(self):
        self.role_admin = Role.objects.create(role_name="Administrator")
        self.role_office = Role.objects.create(role_name="Office Administrator")

        self.dept_it = Department.objects.create(department_name="IT Support", location_approval_throttle=5)
        self.dept_maint = Department.objects.create(department_name="Maintenance", location_approval_throttle=5)

        self.subdept_it = SubDepartment.objects.create(department=self.dept_it, sub_department_name="IT Helpdesk")
        self.subdept_maint = SubDepartment.objects.create(department=self.dept_maint, sub_department_name="Electrical")

        self.store = Store.objects.create(store_id="ST100", store_name="Store 100")

        self.admin = CustomUser.objects.create_user(
            username="admin_user", password="pwd",
            full_name="Admin", role=self.role_admin
        )
        self.office_admin_it = CustomUser.objects.create_user(
            username="office_it", password="pwd",
            full_name="Office Admin IT", role=self.role_office
        )
        self.office_admin_it.sub_departments.add(self.subdept_it)

    def test_admin_can_update_any_department_throttle(self):
        self.client.force_authenticate(user=self.admin)
        url = "/api/stores/throttle-settings/"

        # Admin updates IT
        resp = self.client.post(url, {"type": "department", "department_id": self.dept_it.department_id, "throttle_limit": 8})
        self.assertEqual(resp.status_code, 200)

        # Admin updates Maintenance
        resp2 = self.client.post(url, {"type": "department", "department_id": self.dept_maint.department_id, "throttle_limit": 12})
        self.assertEqual(resp2.status_code, 200)

        self.dept_it.refresh_from_db()
        self.dept_maint.refresh_from_db()
        self.assertEqual(self.dept_it.location_approval_throttle, 8)
        self.assertEqual(self.dept_maint.location_approval_throttle, 12)

    def test_office_admin_can_update_their_own_department_throttle(self):
        self.client.force_authenticate(user=self.office_admin_it)
        url = "/api/stores/throttle-settings/"

        # Office Admin IT updates IT department -> Allowed
        resp = self.client.post(url, {"type": "department", "department_id": self.dept_it.department_id, "throttle_limit": 7})
        self.assertEqual(resp.status_code, 200)
        self.dept_it.refresh_from_db()
        self.assertEqual(self.dept_it.location_approval_throttle, 7)

    def test_office_admin_cannot_update_other_department_throttle(self):
        self.client.force_authenticate(user=self.office_admin_it)
        url = "/api/stores/throttle-settings/"

        # Office Admin IT attempts to update Maintenance department -> 403 Forbidden
        resp = self.client.post(url, {"type": "department", "department_id": self.dept_maint.department_id, "throttle_limit": 15})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("own assigned department", resp.data.get("error", ""))

    def test_office_admin_cannot_set_global_store_throttle(self):
        self.client.force_authenticate(user=self.office_admin_it)
        url = "/api/stores/throttle-settings/"

        # Office Admin attempts to set global store throttle -> 403 Forbidden
        resp = self.client.post(url, {"type": "store", "store_id": self.store.store_id, "throttle_limit": 20})
        self.assertEqual(resp.status_code, 403)

    def test_office_admin_can_set_store_department_throttle_for_their_department(self):
        self.client.force_authenticate(user=self.office_admin_it)
        url = "/api/stores/throttle-settings/"

        # Office Admin sets store override for IT department -> Allowed
        resp = self.client.post(url, {
            "type": "store_department",
            "store_id": self.store.store_id,
            "department_id": self.dept_it.department_id,
            "throttle_limit": 10
        })
        self.assertEqual(resp.status_code, 200)

        # But not for Maintenance department -> 403 Forbidden
        resp_maint = self.client.post(url, {
            "type": "store_department",
            "store_id": self.store.store_id,
            "department_id": self.dept_maint.department_id,
            "throttle_limit": 10
        })
        self.assertEqual(resp_maint.status_code, 403)



from rest_framework.test import APIClient
from apps.accounts.models import Role
from apps.stores.models import StoreTransferRequest


class StoreTransferRequestTests(TestCase):
    def setUp(self):
        manager_role = Role.objects.create(role_name="Store Manager")
        admin_role = Role.objects.create(role_name="Administrator")
        self.manager = User.objects.create_user(
            username="sm1", employee_no="SM1", full_name="Store Manager One", role=manager_role)
        self.other_manager = User.objects.create_user(
            username="sm2", employee_no="SM2", full_name="Store Manager Two", role=manager_role)
        self.admin = User.objects.create_user(
            username="adm", employee_no="ADM", full_name="Admin", role=admin_role)
        self.store_a = Store.objects.create(store_id="A", store_name="Store A", short_code="A")
        self.store_b = Store.objects.create(store_id="B", store_name="Store B", short_code="B")
        self.store_c = Store.objects.create(store_id="C", store_name="Store C", short_code="C")
        self.store_a.manager = self.manager
        self.store_a.save()
        self.store_b.manager = self.other_manager
        self.store_b.save()
        self.client = APIClient()

    def _raise(self, payload):
        self.client.force_authenticate(self.manager)
        return self.client.post('/api/stores/transfer-requests/', payload, format='json')

    def test_create_snapshots_old_assignment_and_blocks_duplicates(self):
        res = self._raise({'requested_store': 'B', 'requested_accessible_stores': ['B', 'C']})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['previous_store']['store_id'], 'A')
        self.assertEqual(res.data['requested_store_current_manager']['user_id'],
                         self.other_manager.pk)
        self.assertEqual(self._raise({'requested_store': 'C'}).status_code, 400)

    def test_non_manager_cannot_request(self):
        self.client.force_authenticate(self.admin)
        res = self.client.post('/api/stores/transfer-requests/', {'requested_store': 'C'},
                               format='json')
        self.assertEqual(res.status_code, 403)

        superuser = User.objects.create_superuser(
            username="root", employee_no="ROOT", full_name="Root", password="x")
        self.client.force_authenticate(superuser)
        res = self.client.post('/api/stores/transfer-requests/', {'requested_store': 'C'},
                               format='json')
        self.assertEqual(res.status_code, 403)

    def test_approve_with_admin_override_keeps_one_manager_per_store(self):
        req_id = self._raise({'requested_store': 'C'}).data['request_id']
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(
            '/api/stores/transfer-requests/pending-count/').data['pending'], 1)

        res = self.client.post(f'/api/stores/transfer-requests/{req_id}/approve/', {
            'requested_store': 'B', 'requested_accessible_stores': ['A'],
        }, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(res.data['modified_by_admin'])

        for s in (self.store_a, self.store_b):
            s.refresh_from_db()
        self.assertEqual(self.store_b.manager, self.manager)
        self.assertIsNone(self.store_a.manager)
        self.assertEqual(Store.objects.filter(manager=self.manager).count(), 1)
        self.assertEqual(set(self.manager.accessible_stores.values_list('store_id', flat=True)),
                         {'A', 'B'})
        self.assertNotIn(self.store_b, self.other_manager.accessible_stores.all())
        self.assertEqual(self.client.get(
            '/api/stores/transfer-requests/pending-count/').data['pending'], 0)

    def test_pending_count_is_pushed_to_approvers(self):
        import asyncio
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        channel = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(f'user_{self.admin.pk}', channel)

        async def receive():
            return await asyncio.wait_for(layer.receive(channel), timeout=2)

        def next_count():
            while True:  # skip the ordinary notification sent alongside
                event = async_to_sync(receive)()
                if event['type'] == 'transfer_request_count':
                    return event['pending']

        for action, actor in (('cancel', self.manager), ('reject', self.admin),
                              ('approve', self.admin)):
            req_id = self._raise({'requested_store': 'C'}).data['request_id']
            self.assertEqual(next_count(), 1)
            self.client.force_authenticate(actor)
            res = self.client.post(f'/api/stores/transfer-requests/{req_id}/{action}/',
                                   {}, format='json')
            self.assertEqual(res.status_code, 200, res.data)
            self.assertEqual(next_count(), 0)

    def test_reject_and_cancel(self):
        req_id = self._raise({'requested_store': 'C'}).data['request_id']
        self.client.force_authenticate(self.manager)
        self.assertEqual(self.client.post(
            f'/api/stores/transfer-requests/{req_id}/approve/').status_code, 403)
        self.assertEqual(self.client.post(
            f'/api/stores/transfer-requests/{req_id}/cancel/').status_code, 200)

        req2 = self._raise({'requested_store': 'C'}).data['request_id']
        self.client.force_authenticate(self.admin)
        res = self.client.post(f'/api/stores/transfer-requests/{req2}/reject/',
                               {'admin_remarks': 'Not now'}, format='json')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(StoreTransferRequest.objects.get(pk=req2).status, 'REJECTED')
        self.store_a.refresh_from_db()
        self.assertEqual(self.store_a.manager, self.manager)


class ManagerWithoutEmailTests(TestCase):
    """Manager accounts have no email; the login name is the username or the employee number."""

    def setUp(self):
        Role.objects.create(role_name="Store Manager")
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_superuser(
            username="root", employee_no="ROOT", full_name="Root", password="x"))

    def _create(self, **payload):
        return self.client.post(
            '/api/stores/managers/', {'full_name': 'New Manager', **payload}, format='json')

    def test_username_falls_back_to_employee_no(self):
        res = self._create(employee_no='E100')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['username'], 'E100')
        self.assertNotIn('email', res.data)

    def test_given_username_is_kept(self):
        res = self._create(employee_no='E101', username='john')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['username'], 'john')

    def test_username_or_employee_no_is_required(self):
        res = self._create()
        self.assertEqual(res.status_code, 400)
        self.assertIn('username', res.data)

    def test_fallback_username_must_be_free(self):
        User.objects.create_user(username='E102', full_name='Someone Else')
        res = self._create(employee_no='E102')
        self.assertEqual(res.status_code, 400)
        self.assertIn('username', res.data)
