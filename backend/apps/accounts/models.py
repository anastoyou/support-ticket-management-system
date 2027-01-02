from django.db import models
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.validators import RegexValidator
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from django.conf import settings
from django.utils import timezone
import os
import re

phone_validator = RegexValidator(
    regex=r'^\d{8}$',
    message='Phone number must be exactly 8 digits.'
)

whatsapp_validator = RegexValidator(
    regex=r'^\d{8}$|^\d{10}$',
    message='WhatsApp number must be either 8 or 10 digits.'
)


def get_profile_image_path(instance, filename):
    dept_name = 'unassigned'
    subdept_name = 'unassigned'

    if instance.pk:
        # User exists, try to get the first subdepartment
        sub_dept = instance.sub_departments.first()
        if sub_dept:
            subdept_name = sub_dept.sub_department_name
            if sub_dept.department:
                dept_name = sub_dept.department.department_name

    def clean(s):
        cleaned = re.sub(r'[^a-zA-Z0-9_\-]', '_', s.lower())
        return cleaned.strip('_')

    dept_clean = clean(dept_name) or 'unassigned'
    subdept_clean = clean(subdept_name) or 'unassigned'
    username_clean = clean(instance.username or 'user')

    return f"profileimagse/{dept_clean}/{subdept_clean}/{username_clean}.png"


def move_profile_image_to_correct_path(instance):
    if not instance.profile_image:
        return

    old_name = instance.profile_image.name
    new_name = get_profile_image_path(instance, "")

    if old_name != new_name:
        old_full_path = os.path.join(settings.MEDIA_ROOT, old_name)
        new_full_path = os.path.join(settings.MEDIA_ROOT, new_name)

        if os.path.exists(old_full_path):
            os.makedirs(os.path.dirname(new_full_path), exist_ok=True)
            try:
                if os.path.exists(new_full_path) and old_full_path != new_full_path:
                    os.remove(new_full_path)
                os.rename(old_full_path, new_full_path)
                instance.profile_image.name = new_name
                instance.save(update_fields=['profile_image'])
            except Exception:
                pass


def get_signature_image_path(instance, filename):
    import uuid
    cleaned_user = re.sub(
        r'[^a-zA-Z0-9_\-]', '_', (instance.username or 'user').lower()
    ).strip('_') or 'user'
    uid = instance.pk or 'new'
    return f"signatures/{uid}_{cleaned_user}_{uuid.uuid4().hex[:8]}.png"


class Role(models.Model):
    role_id = models.AutoField(primary_key=True)
    role_name = models.CharField(max_length=100, unique=True)

    class Meta:
        permissions = [
            ("view_role_name", "Can view role name"),
            ("change_role_name", "Can change role name"),
        ]

    def __str__(self):
        return self.role_name


class CustomUserManager(BaseUserManager):
    """Creates users from a username and password. Accounts have no email."""

    def _create_user(self, username, password, **extra_fields):
        if not username:
            raise ValueError("The given username must be set")
        user = self.model(username=self.model.normalize_username(username), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, password, **extra_fields)

    create_user.alters_data = True

    def create_superuser(self, username, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields["is_staff"] is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields["is_superuser"] is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(username, password, **extra_fields)

    create_superuser.alters_data = True


class CustomUser(AbstractBaseUser, PermissionsMixin):
    """
    Same fields as Django's AbstractUser, minus email. AbstractUser is not used as the base
    because setting `email = None` on it still leaves an `email` attribute, which third-party
    code (e.g. the oauth2_provider admin) takes to mean the column exists.
    """
    user_id = models.AutoField(primary_key=True)
    username = models.CharField(
        "username", max_length=150, unique=True,
        help_text="Required. 150 characters or fewer. Letters, digits and @/./+/-/_ only.",
        validators=[UnicodeUsernameValidator()],
        error_messages={"unique": "A user with that username already exists."},
    )
    first_name = models.CharField("first name", max_length=150, blank=True)
    last_name = models.CharField("last name", max_length=150, blank=True)
    is_staff = models.BooleanField(
        "staff status", default=False,
        help_text="Designates whether the user can log into this admin site.",
    )
    is_active = models.BooleanField(
        "active", default=True,
        help_text=(
            "Designates whether this user should be treated as active. "
            "Unselect this instead of deleting accounts."
        ),
    )
    date_joined = models.DateTimeField("date joined", default=timezone.now)
    employee_no = models.CharField(
        max_length=50, unique=True, null=True, blank=True)
    full_name = models.CharField(max_length=255)
    phone = models.CharField(max_length=50, null=True,
                             blank=True, validators=[phone_validator])
    whatsapp_number = models.CharField(
        max_length=50, null=True, blank=True, validators=[whatsapp_validator])
    from apps.accounts.validators import validate_profile_image_is_human
    profile_image = models.ImageField(
        upload_to=get_profile_image_path, null=True, blank=True,
        validators=[validate_profile_image_is_human])
    signature = models.ImageField(
        upload_to=get_signature_image_path, null=True, blank=True)
    has_signature = models.BooleanField(default=False)
    signature_verified = models.BooleanField(default=False)
    signature_verified_by = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='verified_user_signatures')
    signature_verified_at = models.DateTimeField(null=True, blank=True)
    preferred_collection_store = models.ForeignKey(
        'stores.Store', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='primary_collection_workers')
    secondary_collection_store = models.ForeignKey(
        'stores.Store', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='secondary_collection_workers')
    role = models.ForeignKey(
        Role, on_delete=models.SET_NULL, null=True, blank=True, related_name='users')
    accessible_stores = models.ManyToManyField(
        'stores.Store', blank=True, related_name='accessible_users')
    sub_departments = models.ManyToManyField(
        'stores.SubDepartment', blank=True, related_name='users')
    active = models.BooleanField(default=False)
    profile_updated_at = models.DateTimeField(null=True, blank=True)

    objects = CustomUserManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = []

    class Meta:
        permissions = [
            ("view_employee_no", "Can view employee no"),
            ("change_employee_no", "Can change employee no"),
            ("view_full_name", "Can view full name"),
            ("change_full_name", "Can change full name"),
            ("view_phone", "Can view phone"),
            ("change_phone", "Can change phone"),
            ("view_whatsapp_number", "Can view whatsapp number"),
            ("change_whatsapp_number", "Can change whatsapp number"),
            ("view_profile_image", "Can view profile image"),
            ("change_profile_image", "Can change profile image"),
            ("view_role", "Can view role"),
            ("change_role", "Can change role"),
            ("view_store", "Can view store"),
            ("change_store", "Can change store"),
            ("view_accessible_stores", "Can view accessible stores"),
            ("change_accessible_stores", "Can change accessible stores"),
            ("view_sub_departments", "Can view sub departments"),
            ("change_sub_departments", "Can change sub departments"),
            ("view_active", "Can view active"),
            ("change_active", "Can change active"),
            ("can_edit_full_manager_details", "Can edit full manager details"),
            ("can_edit_half_manager_details", "Can edit half manager details"),
            ("change_collection_store", "Can change worker preferred cash collection store"),
            ("verify_user_signature", "Can verify employee uploaded signature"),
        ]

    def clean(self):
        super().clean()
        if self.employee_no == "" or (isinstance(self.employee_no, str) and not self.employee_no.strip()):
            self.employee_no = None

    def save(self, *args, **kwargs):
        if self.employee_no == "" or (isinstance(self.employee_no, str) and not self.employee_no.strip()):
            self.employee_no = None
        self.has_signature = bool(self.signature)
        if not self.has_signature:
            self.signature_verified = False
            self.signature_verified_by = None
            self.signature_verified_at = None
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and 'signature' in update_fields:
            uf = list(update_fields)
            for extra in ('has_signature', 'signature_verified', 'signature_verified_by', 'signature_verified_at'):
                if extra not in uf:
                    uf.append(extra)
            kwargs['update_fields'] = uf
        super().save(*args, **kwargs)

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    def get_signature_status(self):
        if not self.has_signature or not self.signature:
            return 'missing'
        if self.signature_verified:
            return 'verified'
        return 'pending_verification'

    def get_effective_collection_store(self):
        if self.secondary_collection_store_id:
            return self.secondary_collection_store
        if self.preferred_collection_store_id:
            return self.preferred_collection_store
        from apps.finance.models import PaymentSettings
        return PaymentSettings.get_settings().default_collection_store

    def __str__(self):
        return self.full_name if self.full_name else self.username


class PasswordResetOTP(models.Model):
    user = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name='password_reset_otps')
    otp = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    is_used = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} - {self.otp}"

    def is_valid(self):
        from django.utils import timezone
        import datetime
        return not self.is_used and (timezone.now() - self.created_at) < datetime.timedelta(minutes=10)


class WhatsAppLog(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.SET_NULL,
                             null=True, blank=True, related_name='whatsapp_logs')
    whatsapp_number = models.CharField(max_length=50)
    message_type = models.CharField(max_length=50, default='OTP')
    otp = models.CharField(max_length=6, null=True, blank=True)
    payload = models.TextField(null=True, blank=True)
    response = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=50)  # 'success' or 'failed'
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.whatsapp_number} - {self.status} - {self.created_at}"


@receiver(m2m_changed, sender=CustomUser.sub_departments.through)
def update_user_approval(sender, instance, action, **kwargs):
    if kwargs.get('raw', False):
        return
    if action in ['post_add', 'post_remove', 'post_clear']:
        # Relocate the profile image to correct department/sub-department folder
        move_profile_image_to_correct_path(instance)


@receiver(models.signals.post_save, sender=CustomUser)
def sync_user_role_to_group(sender, instance, **kwargs):
    if kwargs.get('raw', False):
        return
    if instance.role:
        from django.contrib.auth.models import Group
        group, _ = Group.objects.get_or_create(name=instance.role.role_name)
        if not instance.groups.filter(id=group.id).exists():
            instance.groups.add(group)
