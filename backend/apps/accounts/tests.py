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


import tempfile
import shutil
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from .models import Role


class UserSignatureUploadAndVerificationTests(APITestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix="sig_test_media_")
        self.addCleanup(lambda: shutil.rmtree(self.temp_media, ignore_errors=True))

        self.admin_role, _ = Role.objects.get_or_create(role_name="Administrator")
        self.tech_role, _ = Role.objects.get_or_create(role_name="Technician")
        self.cash_role, _ = Role.objects.get_or_create(role_name="Cash Officer")

        self.admin = User.objects.create_user(
            username="admin_sig",
            employee_no="90001",
            full_name="Admin User",
            email="admin_sig@example.com",
            role=self.admin_role,
            active=True,
        )
        self.tech = User.objects.create_user(
            username="tech_sig",
            employee_no="90002",
            full_name="Tech User",
            email="tech_sig@example.com",
            role=self.tech_role,
            active=True,
        )
        self.cash_officer = User.objects.create_user(
            username="cash_sig",
            employee_no="90003",
            full_name="Cash Officer User",
            email="cash_sig@example.com",
            role=self.cash_role,
            active=True,
        )

    def _make_signature_image(self, filename="sig.png", color=(20, 30, 50), blank=False):
        img = Image.new("RGBA", (180, 70), (255, 255, 255, 255))
        if not blank:
            for x in range(25, 150):
                for y in range(25, 42):
                    img.putpixel((x, y), (*color, 255))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return SimpleUploadedFile(filename, buf.getvalue(), content_type="image/png")

    def test_self_upload_pending_then_admin_verify_and_reject(self):
        with override_settings(MEDIA_ROOT=self.temp_media):
            # Blank signature rejected
            self.client.force_authenticate(user=self.tech)
            blank_res = self.client.post(
                "/api/accounts/profile/signature/",
                {"signature": self._make_signature_image("blank.png", blank=True)},
                format="multipart",
            )
            self.assertEqual(blank_res.status_code, status.HTTP_400_BAD_REQUEST)

            # Technician uploads valid signature -> pending_verification + transparent PNG stored
            up_res = self.client.post(
                "/api/accounts/profile/signature/",
                {"signature": self._make_signature_image("tech.png")},
                format="multipart",
            )
            self.assertEqual(up_res.status_code, status.HTTP_200_OK)
            self.assertTrue(up_res.data["has_signature"])
            self.assertFalse(up_res.data["signature_verified"])
            self.assertEqual(up_res.data["signature_status"], "pending_verification")
            self.assertTrue(up_res.data["signature"])

            self.tech.refresh_from_db()
            with Image.open(self.tech.signature.path) as saved_img:
                self.assertEqual(saved_img.mode, "RGBA")
                self.assertEqual(saved_img.getpixel((0, 0))[3], 0)

            # Cash officer uploads valid signature -> pending_verification
            self.client.force_authenticate(user=self.cash_officer)
            co_res = self.client.post(
                "/api/accounts/profile/signature/",
                {"signature": self._make_signature_image("co.png")},
                format="multipart",
            )
            self.assertEqual(co_res.status_code, status.HTTP_200_OK)
            self.assertEqual(co_res.data["signature_status"], "pending_verification")

            # Non-admin cannot verify signatures
            forbidden_res = self.client.post(
                f"/api/accounts/customuser/{self.tech.pk}/verify-signature/",
                {"verified": True},
                format="json",
            )
            self.assertEqual(forbidden_res.status_code, status.HTTP_403_FORBIDDEN)

            # Admin verifies technician signature
            self.client.force_authenticate(user=self.admin)
            v_res = self.client.post(
                f"/api/accounts/customuser/{self.tech.pk}/verify-signature/",
                {"verified": True},
                format="json",
            )
            self.assertEqual(v_res.status_code, status.HTTP_200_OK)
            self.assertTrue(v_res.data["signature_verified"])
            self.assertEqual(v_res.data["signature_status"], "verified")
            self.assertEqual(v_res.data["signature_verified_by"], self.admin.pk)

            # Admin revokes verification without clearing file
            rev_res = self.client.post(
                f"/api/accounts/customuser/{self.tech.pk}/verify-signature/",
                {"verified": False, "clear_signature": False},
                format="json",
            )
            self.assertEqual(rev_res.status_code, status.HTTP_200_OK)
            self.assertTrue(rev_res.data["has_signature"])
            self.assertFalse(rev_res.data["signature_verified"])
            self.assertEqual(rev_res.data["signature_status"], "pending_verification")

            # Admin rejects and clears cash officer signature
            rej_res = self.client.post(
                f"/api/accounts/customuser/{self.cash_officer.pk}/verify-signature/",
                {"verified": False, "clear_signature": True},
                format="json",
            )
            self.assertEqual(rej_res.status_code, status.HTTP_200_OK)
            self.assertFalse(rej_res.data["has_signature"])
            self.assertEqual(rej_res.data["signature_status"], "missing")

            # Admin uploading via workforce customuser endpoint auto-verifies
            wf_res = self.client.post(
                f"/api/accounts/customuser/{self.cash_officer.pk}/signature/",
                {"signature": self._make_signature_image("wf_co.png")},
                format="multipart",
            )
            self.assertEqual(wf_res.status_code, status.HTTP_200_OK)
            self.assertTrue(wf_res.data["has_signature"])
            self.assertTrue(wf_res.data["signature_verified"])
            self.assertEqual(wf_res.data["signature_status"], "verified")

            # Admin deletes via workforce customuser endpoint
            del_res = self.client.delete(
                f"/api/accounts/customuser/{self.cash_officer.pk}/signature/"
            )
            self.assertEqual(del_res.status_code, status.HTTP_200_OK)
            self.assertFalse(del_res.data["has_signature"])
            self.assertEqual(del_res.data["signature_status"], "missing")

    def test_upload_removes_offwhite_background_over_threshold_and_command_cleans_old_files(self):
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


