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
