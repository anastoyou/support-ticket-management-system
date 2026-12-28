from datetime import timedelta
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.common.models import DashboardUpdate


class NewUserDashboardUpdateTests(TestCase):
    def setUp(self):
        self.store_manager = Role.objects.create(role_name='Store Manager')
        self.area_manager = Role.objects.create(role_name='Area Manager')
        self.technician = Role.objects.create(role_name='Technician')

        seed = import_module(
            'apps.common.migrations.0018_seed_manager_onboarding_videos').seed
        seed(apps, None)
        seed(apps, None)  # must not duplicate

        self.regular = DashboardUpdate.objects.create(title='Regular')
        self.expired = DashboardUpdate.objects.create(
            title='Expired', hide_after=timezone.now() - timedelta(days=1))

    def titles(self, role, age):
        user = get_user_model().objects.create_user(
            username=f'u{get_user_model().objects.count()}', password='pwd',
            full_name='U', role=role, active=True,
            date_joined=timezone.now() - age)
        client = APIClient()
        token, _ = Token.objects.get_or_create(user=user)
        client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        res = client.get('/api/common/dashboard-updates/')
        self.assertEqual(res.status_code, 200)
        data = res.json()
        rows = data if isinstance(data, list) else data['results']
        return [row['title'] for row in rows]

    def test_new_managers_see_videos_in_order(self):
        for role in (self.store_manager, self.area_manager):
            for age in (timedelta(0), timedelta(days=3, hours=23)):
                self.assertEqual(self.titles(role, age), [
                    'How to create a ticket',
                    'How to location approve a ticket',
                    'Regular',
                ])

    def test_videos_stop_after_four_days(self):
        self.assertEqual(
            self.titles(self.store_manager, timedelta(days=4, minutes=1)),
            ['Regular'])

    def test_other_roles_do_not_see_videos(self):
        self.assertEqual(
            self.titles(self.technician, timedelta(0)), ['Regular'])


class ServerRestartTests(TestCase):
    """The restart script itself is not run: Popen and `sc query` are mocked."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from django.contrib.auth.models import Permission
        from apps.common import server_control

        tmp = Path(tempfile.mkdtemp())
        for name, value in (('LOG_DIR', tmp), ('STATE_FILE', tmp / 'last_restart.json')):
            patcher = mock.patch.object(server_control, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (('is_supported', lambda: True),
                            ('get_service_state', lambda n: 'RUNNING')):
            patcher = mock.patch.object(server_control, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.popen = mock.patch.object(server_control.subprocess, 'Popen').start()
        self.addCleanup(mock.patch.stopall)

        User = get_user_model()
        self.allowed = User.objects.create_user(
            username='ops', password='pwd', full_name='Ops', active=True)
        self.allowed.user_permissions.add(
            Permission.objects.get(codename='can_restart_servers'))
        self.denied = User.objects.create_user(
            username='plain', password='pwd', full_name='Plain', active=True)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_user_without_permission_cannot_restart_or_see_status(self):
        client = self.client_for(self.denied)
        self.assertEqual(client.post('/api/common/system/restart/', {'target': 'all'}).status_code, 403)
        self.assertEqual(client.get('/api/common/system/status/').status_code, 403)
        self.popen.assert_not_called()

    def test_restart_launches_script_detached(self):
        res = self.client_for(self.allowed).post('/api/common/system/restart/', {'target': 'all'})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(res.json()['last_restart']['status'], 'running')
        args = self.popen.call_args.args[0]
        self.assertEqual(args[-2:], ['launch', 'all'])

    def test_second_restart_is_refused_while_first_runs(self):
        client = self.client_for(self.allowed)
        self.assertEqual(client.post('/api/common/system/restart/', {'target': 'db'}).status_code, 202)
        self.assertEqual(client.post('/api/common/system/restart/', {'target': 'server'}).status_code, 409)

    def test_finished_restart_reports_result(self):
        from apps.common import server_control
        client = self.client_for(self.allowed)
        client.post('/api/common/system/restart/', {'target': 'server'})
        state = server_control._read_state()
        with open(state['log_file'], 'a', encoding='utf-8') as f:
            f.write('RESULT: FAILED\n')
        status = client.get('/api/common/system/status/').json()
        self.assertEqual(status['last_restart']['status'], 'failed')
        self.assertEqual([s['state'] for s in status['services']], ['RUNNING', 'RUNNING'])

    def test_bad_target_is_rejected(self):
        res = self.client_for(self.allowed).post('/api/common/system/restart/', {'target': 'everything'})
        self.assertEqual(res.status_code, 400)
        self.popen.assert_not_called()
