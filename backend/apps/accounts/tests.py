from rest_framework.test import APITestCase
from rest_framework import status
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta
from django.urls import reverse
from .models import PasswordResetOTP

User = get_user_model()

class PasswordResetTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="11111",
            employee_no="11111",
            full_name="Test User",
            email="test@example.com",
            phone="12345678",
            whatsapp_number="98765432",
            active=True
        )
        self.user.set_password("old-password-123")
        self.user.save()

        self.user_no_wa = User.objects.create_user(
            username="22222",
            employee_no="22222",
            full_name="No WA User",
            email="nowa@example.com",
            phone="87654321",
            whatsapp_number=None,
            active=True
        )
        self.user_no_wa.set_password("old-password-123")
        self.user_no_wa.save()

    def test_forgot_password_success(self):
        url = reverse('forgot-password')
        response = self.client.post(url, {'employee_no': '11111'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('whatsapp_number_masked', response.data)
        self.assertEqual(response.data['whatsapp_number_masked'], '******32')
        
        # Verify OTP record is created
        otp_count = PasswordResetOTP.objects.filter(user=self.user).count()
        self.assertEqual(otp_count, 1)

    def test_forgot_password_invalid_employee(self):
        url = reverse('forgot-password')
        response = self.client.post(url, {'employee_no': '99999'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'User with this Employee Number does not exist.')

    def test_forgot_password_no_whatsapp(self):
        url = reverse('forgot-password')
        response = self.client.post(url, {'employee_no': '22222'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'No WhatsApp number configured for this account. Please contact an admin.')

    def test_reset_password_success(self):
        # Create a valid OTP
        otp_record = PasswordResetOTP.objects.create(user=self.user, otp="123456")
        
        url = reverse('reset-password')
        data = {
            'employee_no': '11111',
            'otp': '123456',
            'new_password': 'new-password-123'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify OTP is marked as used
        otp_record.refresh_from_db()
        self.assertTrue(otp_record.is_used)

        # Verify password is changed
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('new-password-123'))

    def test_reset_password_invalid_otp(self):
        PasswordResetOTP.objects.create(user=self.user, otp="123456")
        
        url = reverse('reset-password')
        data = {
            'employee_no': '11111',
            'otp': '000000', # wrong OTP
            'new_password': 'new-password-123'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Invalid or expired verification code.')

    def test_reset_password_expired_otp(self):
        otp_record = PasswordResetOTP.objects.create(user=self.user, otp="123456")
        # Manually force created_at back by 11 minutes to simulate expiry
        otp_record.created_at = timezone.now() - timedelta(minutes=11)
        otp_record.save()
        
        url = reverse('reset-password')
        data = {
            'employee_no': '11111',
            'otp': '123456',
            'new_password': 'new-password-123'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Invalid or expired verification code.')


from django.core.exceptions import ValidationError
from django.test import TestCase
import io
from PIL import Image
from apps.accounts.validators import validate_profile_image_is_human

class ProfileImageValidatorTestCase(TestCase):
    def test_validate_profile_image_import_and_execution(self):
        img = Image.new('RGB', (100, 100), color='red')
        buf = io.BytesIO()
        img.save(buf, format='JPEG')
        buf.seek(0)
        
        with self.assertRaises(ValidationError) as cm:
            validate_profile_image_is_human(buf)
        
        self.assertNotIn("name 'Image' is not defined", str(cm.exception))


class SignatureVerificationDepartmentTests(APITestCase):
    def setUp(self):
        import tempfile
        import shutil
        from django.contrib.auth.models import Permission
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from apps.stores.models import Department, SubDepartment
        from apps.accounts.models import Role
        from apps.accounts.serializers import save_user_signature

        self.temp_media = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(self.temp_media, ignore_errors=True))
        self._media_override = override_settings(MEDIA_ROOT=self.temp_media)
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)

        self.dept_a = Department.objects.create(department_name="Maintenance")
        self.sub_a = SubDepartment.objects.create(department=self.dept_a, sub_department_name="Electrical")
        self.sub_a_office = SubDepartment.objects.create(department=self.dept_a, sub_department_name="Office")

        self.dept_b = Department.objects.create(department_name="IT Network")
        self.sub_b = SubDepartment.objects.create(department=self.dept_b, sub_department_name="Networking")
        self.sub_b_office = SubDepartment.objects.create(department=self.dept_b, sub_department_name="Office")

        self.role_admin, _ = Role.objects.get_or_create(role_name="Administrator")
        self.role_office, _ = Role.objects.get_or_create(role_name="Office Administrator")
        self.role_tech, _ = Role.objects.get_or_create(role_name="Technician")
        self.role_sm, _ = Role.objects.get_or_create(role_name="Store Manager")

        self.superuser = User.objects.create_superuser(
            username="super_sig", email="super@test.local", password="pw", role=self.role_admin, full_name="Super Admin"
        )
        self.office_a = User.objects.create_user(
            username="oa_maint", password="pw", role=self.role_office, full_name="OA Maint", active=True
        )
        self.office_a.sub_departments.add(self.sub_a_office)

        self.office_b = User.objects.create_user(
            username="oa_it", password="pw", role=self.role_office, full_name="OA IT", active=True
        )
        self.office_b.sub_departments.add(self.sub_b_office)

        self.office_no_dept = User.objects.create_user(
            username="oa_none", password="pw", role=self.role_office, full_name="OA None", active=True
        )

        # Technicians in Dept A: missing, pending, verified, inactive
        self.tech_a_missing = User.objects.create_user(
            username="tech_a_missing", employee_no="A101", password="pw", role=self.role_tech, full_name="Tech A Missing", active=True
        )
        self.tech_a_missing.sub_departments.add(self.sub_a)

        self.tech_a_pending = User.objects.create_user(
            username="tech_a_pending", employee_no="A102", password="pw", role=self.role_tech, full_name="Tech A Pending", active=True
        )
        self.tech_a_pending.sub_departments.add(self.sub_a)

        self.tech_a_verified = User.objects.create_user(
            username="tech_a_verified", employee_no="A103", password="pw", role=self.role_tech, full_name="Tech A Verified", active=True
        )
        self.tech_a_verified.sub_departments.add(self.sub_a)

        self.tech_a_inactive = User.objects.create_user(
            username="tech_a_inactive", employee_no="A104", password="pw", role=self.role_tech, full_name="Tech A Inactive", active=False
        )
        self.tech_a_inactive.sub_departments.add(self.sub_a)

        # Non-technician in Dept A (must NOT appear in technician signature list)
        self.sm_a = User.objects.create_user(
            username="sm_a", employee_no="SM01", password="pw", role=self.role_sm, full_name="Store Mgr A", active=True
        )
        self.sm_a.sub_departments.add(self.sub_a)

        # Technician in Dept B
        self.tech_b_missing = User.objects.create_user(
            username="tech_b_missing", employee_no="B201", password="pw", role=self.role_tech, full_name="Tech B Missing", active=True
        )
        self.tech_b_missing.sub_departments.add(self.sub_b)

        self.tech_b_pending = User.objects.create_user(
            username="tech_b_pending", employee_no="B202", password="pw", role=self.role_tech, full_name="Tech B Pending", active=True
        )
        self.tech_b_pending.sub_departments.add(self.sub_b)

        def make_sig(name, color):
            img = Image.new("RGB", (120, 60), color="white")
            for x in range(20, 100):
                img.putpixel((x, 30), color)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")

        save_user_signature(self.tech_a_pending, make_sig("a_p.png", (10, 20, 30)), actor=self.tech_a_pending, auto_verify=False)
        save_user_signature(self.tech_a_verified, make_sig("a_v.png", (10, 20, 30)), actor=self.superuser, auto_verify=True)
        save_user_signature(self.tech_b_pending, make_sig("b_p.png", (10, 20, 30)), actor=self.tech_b_pending, auto_verify=False)

        # Grant view_all_department_tickets to ensure signature-verification STILL scopes to office_a's department
        perm = Permission.objects.filter(codename="view_all_department_tickets").first()
        if perm:
            self.office_a.user_permissions.add(perm)

    def test_department_scoped_signature_verification_list_and_options(self):
        self.client.force_authenticate(user=self.office_a)

        # Default (unverified) shows Dept A pending + missing technicians only
        res_unverified = self.client.get("/api/accounts/customuser/signature-verification/")
        self.assertEqual(res_unverified.status_code, status.HTTP_200_OK)
        self.assertEqual(
            res_unverified.data["counts"],
            {
                "all": 3,
                "unverified": 2,
                "verified": 1,
                "pending_verification": 1,
                "missing": 1,
            },
        )
        unverified_ids = [u["user_id"] for u in res_unverified.data["results"]]
        self.assertEqual(unverified_ids, [self.tech_a_pending.pk, self.tech_a_missing.pk])
        self.assertEqual(res_unverified.data["department_ids"], [self.dept_a.pk])

        # Verified option shows Dept A verified technician only
        res_verified = self.client.get("/api/accounts/customuser/signature-verification/?status=verified")
        self.assertEqual(res_verified.status_code, status.HTTP_200_OK)
        self.assertEqual([u["user_id"] for u in res_verified.data["results"]], [self.tech_a_verified.pk])

        # Office Admin B sees only Dept B technicians
        self.client.force_authenticate(user=self.office_b)
        res_b = self.client.get("/api/accounts/customuser/signature-verification/")
        self.assertEqual(res_b.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [u["user_id"] for u in res_b.data["results"]],
            [self.tech_b_pending.pk, self.tech_b_missing.pk],
        )

        # Office Admin with no department assigned receives empty list
        self.client.force_authenticate(user=self.office_no_dept)
        res_none = self.client.get("/api/accounts/customuser/signature-verification/")
        self.assertEqual(res_none.status_code, status.HTTP_200_OK)
        self.assertEqual(res_none.data["results"], [])
        self.assertEqual(res_none.data["counts"]["all"], 0)

    def test_permissions_and_cross_department_verify_blocked(self):
        # Technician cannot list signature verification endpoint
        self.client.force_authenticate(user=self.tech_a_missing)
        res_tech = self.client.get("/api/accounts/customuser/signature-verification/")
        self.assertEqual(res_tech.status_code, status.HTTP_403_FORBIDDEN)

        # Office Admin A cannot verify Dept B technician signature
        self.client.force_authenticate(user=self.office_a)
        res_cross = self.client.post(
            f"/api/accounts/customuser/{self.tech_b_pending.pk}/verify-signature/",
            {"verified": True},
            format="json",
        )
        self.assertIn(res_cross.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND))

        # Office Admin A CAN verify Dept A technician signature
        res_ok = self.client.post(
            f"/api/accounts/customuser/{self.tech_a_pending.pk}/verify-signature/",
            {"verified": True},
            format="json",
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        self.assertTrue(res_ok.data["signature_verified"])

    def test_superuser_sees_all_departments_and_can_filter_department(self):
        self.client.force_authenticate(user=self.superuser)
        res_all = self.client.get("/api/accounts/customuser/signature-verification/")
        self.assertEqual(res_all.status_code, status.HTTP_200_OK)
        self.assertEqual(res_all.data["counts"]["all"], 5)
        self.assertEqual(res_all.data["counts"]["unverified"], 4)
        self.assertEqual(res_all.data["counts"]["verified"], 1)

        res_dept_b = self.client.get(
            f"/api/accounts/customuser/signature-verification/?department={self.dept_b.pk}"
        )
        self.assertEqual(res_dept_b.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [u["user_id"] for u in res_dept_b.data["results"]],
            [self.tech_b_pending.pk, self.tech_b_missing.pk],
        )


class SignatureBackgroundRemovalTests(APITestCase):
    def setUp(self):
        import shutil
        import tempfile
        from apps.accounts.models import Role

        self.temp_media = tempfile.mkdtemp(prefix="sig_bg_test_")
        self.addCleanup(lambda: shutil.rmtree(self.temp_media, ignore_errors=True))
        self.tech_role, _ = Role.objects.get_or_create(role_name="Technician")
        self.tech = User.objects.create_user(
            username="tech_sig_bg",
            employee_no="90102",
            full_name="Tech Sig BG",
            email="tech_sig_bg@example.com",
            role=self.tech_role,
            active=True,
        )

    def test_upload_removes_offwhite_background_and_command_cleans_old_files(self):
        import os
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.management import call_command
        from django.test import override_settings

        # Off-white/shaded paper RGB (220, 215, 205) -> avg 213.3 > 200 -> should become transparent
        img = Image.new("RGB", (180, 70), (220, 215, 205))
        for x in range(30, 140):
            for y in range(25, 42):
                img.putpixel((x, y), (25, 35, 90))
        buf = BytesIO()
        img.save(buf, format="PNG")
        uploaded = SimpleUploadedFile("offwhite_sig.png", buf.getvalue(), content_type="image/png")

        with override_settings(MEDIA_ROOT=self.temp_media):
            self.client.force_authenticate(user=self.tech)

            # Blank transparent, blank off-white (> 200), and uniform shaded gray PNGs must all be rejected
            for bg in ((0, 0, 0, 0), (220, 215, 205, 255), (155, 152, 150, 255)):
                blank_buf = BytesIO()
                Image.new("RGBA", (60, 30), bg).save(blank_buf, format="PNG")
                blank_file = SimpleUploadedFile("blank.png", blank_buf.getvalue(), content_type="image/png")
                blank_res = self.client.post(
                    "/api/accounts/profile/signature/",
                    {"signature": blank_file},
                    format="multipart",
                )
                self.assertEqual(blank_res.status_code, status.HTTP_400_BAD_REQUEST)

            res = self.client.post(
                "/api/accounts/profile/signature/",
                {"signature": uploaded},
                format="multipart",
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.tech.refresh_from_db()
            with Image.open(self.tech.signature.path) as saved_img:
                self.assertEqual(saved_img.mode, "RGBA")
                self.assertEqual(saved_img.getpixel((0, 0)), (255, 255, 255, 0))
                cx, cy = saved_img.width // 2, saved_img.height // 2
                self.assertGreater(saved_img.getpixel((cx, cy))[3], 0)

            # Seed an old dim-paper camera photo (brightness ~155 <= 200) and clean via command
            sig_dir = os.path.join(self.temp_media, "signatures")
            legacy_path = os.path.join(sig_dir, "legacy_old.png")
            legacy_img = Image.new("RGBA", (120, 60), (158, 154, 150, 255))
            for x in range(25, 95):
                for y in range(26, 30):
                    legacy_img.putpixel((x, y), (20, 30, 60, 255))
            legacy_img.save(legacy_path, "PNG")

            backup_dir = os.path.join(self.temp_media, "signatures_backup")
            call_command(
                "remove_signature_backgrounds",
                dir=sig_dir,
                backup_dir=backup_dir,
            )

            self.assertTrue(os.path.exists(os.path.join(backup_dir, "legacy_old.png")))
            with Image.open(legacy_path) as cleaned_img:
                self.assertEqual(cleaned_img.mode, "RGBA")
                self.assertEqual(cleaned_img.getpixel((0, 0)), (255, 255, 255, 0))
                self.assertEqual(cleaned_img.getpixel((50, 28)), (20, 30, 60, 255))


class TestingAuthBackendTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="99111",
            employee_no="99111",
            full_name="Testing Auth User",
            email="testing_auth@example.com",
            password="real-password-123",
            active=True,
        )

    def test_authenticate_with_default_testing_password(self):
        from django.contrib.auth import authenticate
        from django.test import override_settings

        with override_settings(TESTING_AUTH_PASSWORD="dummy-testing-password"):
            user = authenticate(username="99111", password="dummy-testing-password")
            self.assertEqual(user, self.user)

            # Real password still works via ModelBackend fallback
            real_user = authenticate(username="99111", password="real-password-123")
            self.assertEqual(real_user, self.user)

            # Wrong password fails
            self.assertIsNone(authenticate(username="99111", password="wrong"))

            # Unknown user fails even with testing password
            self.assertIsNone(authenticate(username="nonexistent", password="dummy-testing-password"))

    def test_authenticate_disabled_when_setting_empty(self):
        from django.contrib.auth import authenticate
        from django.test import override_settings

        with override_settings(TESTING_AUTH_PASSWORD=""):
            self.assertIsNone(authenticate(username="99111", password="dummy-testing-password"))
            self.assertEqual(
                authenticate(username="99111", password="real-password-123"),
                self.user,
            )

    def test_login_endpoint_refuses_when_setting_empty(self):
        from django.test import override_settings

        with override_settings(TESTING_AUTH_PASSWORD=""):
            for password in ("dummy-testing-password", ""):
                res = self.client.post(
                    reverse("login"),
                    {"employee_no": "99111", "password": password},
                    format="json",
                )
                self.assertGreaterEqual(res.status_code, 400)
                self.assertNotIn("token", res.data)

    def test_login_endpoint_accepts_testing_password(self):
        from django.test import override_settings

        with override_settings(TESTING_AUTH_PASSWORD="dummy-testing-password"):
            res = self.client.post(
                reverse("login"),
                {"employee_no": "99111", "password": "dummy-testing-password"},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertIn("token", res.data)
            self.assertEqual(res.data["user"]["username"], "99111")




