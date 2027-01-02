from rest_framework.decorators import action
from django.conf import settings
from django.utils import timezone
import os
import shutil
import hashlib
import hmac
from rest_framework.permissions import AllowAny
from django.contrib.auth import get_user_model
import threading
import subprocess
from .models import PushSubscription
import json
from rest_framework import viewsets
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.authentication import TokenAuthentication
from rest_framework.permissions import IsAuthenticated
from .models import MediaCategory, Media, MediaProcessingJob, Notification, DashboardUpdate
from .media_processing import file_lock, queue_media
from .pagination import UnfilteredListPagination
from django.db.models import Q
from rest_framework import exceptions
from .serializers import MediaCategorySerializer, MediaSerializer, NotificationSerializer, MediaWriteSerializer, DashboardUpdateSerializer
from apps.stores.models import SubDepartment
from rest_framework.exceptions import ValidationError


class MediaCategoryViewSet(viewsets.ModelViewSet):
    queryset = MediaCategory.objects.all()
    serializer_class = MediaCategorySerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        sub_department_id = self.request.query_params.get("department")

        if sub_department_id:
            try:
                sub_department = SubDepartment.objects.select_related("department").get(
                    pk=sub_department_id
                )
                queryset = queryset.filter(
                    department=sub_department.department)
            except SubDepartment.DoesNotExist:
                raise ValidationError(
                    {"department": "Invalid sub-department ID."}
                )

        return queryset


def replace_or_copy(temp_path, target_path):
    if not os.path.exists(temp_path) or os.path.getsize(temp_path) == 0:
        return False
    try:
        os.replace(temp_path, target_path)
        return True
    except (PermissionError, OSError):
        pass

    try:
        shutil.copyfile(temp_path, target_path)
        try:
            os.remove(temp_path)
        except Exception:
            pass
        return True
    except Exception as err:
        print("replace_or_copy error:", err)
        return False


def rotate_video_file(file_path, angle):
    """
    Physically transposes video frame pixels upright using FFmpeg so watermark is stamped at the correct bottom-left location.
    """
    if not os.path.exists(file_path):
        return False

    angle = angle % 360
    if angle == 0:
        return True

    temp_path = file_path + ".tmp_rotated.mp4"
    ffmpeg_cmd = "ffmpeg"
    if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe"):
        ffmpeg_cmd = r"C:\ffmpeg\bin\ffmpeg.exe"

    vf = "transpose=1"
    if angle == 180:
        vf = "transpose=1,transpose=1"
    elif angle == 270:
        vf = "transpose=2"

    try:
        cmd = [
            ffmpeg_cmd, "-y", "-i", file_path,
            "-vf", vf,
            "-metadata:s:v:0", "rotate=0",
            "-c:a", "copy",
            temp_path
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            # Fallback for silent / audio-less videos
            cmd = [
                ffmpeg_cmd, "-y", "-i", file_path,
                "-vf", vf,
                "-metadata:s:v:0", "rotate=0",
                temp_path
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)

        if res.returncode == 0 and os.path.exists(temp_path) and os.path.getsize(temp_path) > 0:
            if replace_or_copy(temp_path, file_path):
                return True
    except Exception as e:
        print("FFmpeg physical video rotation error:", e)

    if os.path.exists(temp_path):
        try:
            os.remove(temp_path)
        except Exception:
            pass
    return False


class MediaViewSet(viewsets.ModelViewSet):
    queryset = Media.objects.all()
    serializer_class = MediaSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = UnfilteredListPagination
    unpaged_filters = (('ticket',),)

    def perform_create(self, serializer):
        if not serializer.validated_data.get('uploaded_by') and self.request.user and self.request.user.is_authenticated:
            media = serializer.save(uploaded_by=self.request.user)
        else:
            media = serializer.save()
        # No auto-assign here: the worker is assigned only when they raise the
        # ticket as Emergency (see TicketViewSet.perform_create).

    def perform_update(self, serializer):
        if 'file_url' not in serializer.validated_data:
            serializer.save()
            return
        # A replacement file: the old file's rotation does not apply to it.
        media = serializer.save(rotation=serializer.validated_data.get('rotation', 0))
        queue_media(media)

    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return MediaWriteSerializer
        return MediaSerializer

    def get_queryset(self):
        queryset = self.queryset

        ticket = self.request.query_params.get("ticket")
        if ticket:
            queryset = queryset.filter(ticket_id=ticket)

        if self.action in ('list', 'retrieve'):
            # MediaSerializer nests these with all their fields, many-to-many ids included.
            queryset = queryset.select_related(
                'ticket', 'category', 'expense', 'complaint', 'uploaded_by'
            ).prefetch_related('complaint__related_tickets')

        return queryset

    @action(detail=True, methods=['post'], url_path='rotate')
    def rotate_media(self, request, pk=None):
        media = self.get_object()
        angle = request.data.get('angle', 90)
        try:
            angle = int(angle)
        except (ValueError, TypeError):
            return Response({'detail': 'Invalid rotation angle.'}, status=status.HTTP_400_BAD_REQUEST)

        with file_lock:
            media.refresh_from_db(fields=['rotation'])
            # The file itself may not include the rotation chosen at upload yet
            angle = (angle + (media.rotation or 0)) % 360
            still_queued = MediaProcessingJob.objects.filter(media=media).exists()
            if still_queued:
                # The background worker turns the file when it adds the watermark
                media.rotation = angle
                media.save(update_fields=['rotation'])
        if still_queued:
            return Response(MediaSerializer(media).data)

        if media.file_url:
            file_path = media.file_url.path
            if os.path.exists(file_path):
                ext = os.path.splitext(file_path)[1].lower()
                if ext in ['.mp4', '.mov', '.webm', '.avi', '.mkv', '.m4v']:
                    rotate_video_file(file_path, angle)
                    media.rotation = 0
                else:
                    try:
                        from PIL import Image, ImageOps
                        with Image.open(file_path) as img:
                            img = ImageOps.exif_transpose(img)
                            rotated_img = img.rotate(-angle, expand=True)
                            fmt = img.format or 'JPEG'
                            if fmt.upper() in ['JPEG', 'JPG']:
                                rotated_img.save(
                                    file_path, format='JPEG', quality=95)
                            else:
                                rotated_img.save(file_path, format=fmt)
                        media.rotation = 0
                    except Exception as img_err:
                        print("PIL rotation note:", img_err)
                        media.rotation = angle

        from django.utils import timezone
        media.uploaded_date = timezone.now()
        media.save(update_fields=['rotation', 'uploaded_date'])
        return Response(MediaSerializer(media).data)

    def perform_destroy(self, instance):
        if instance.ticket and instance.category:
            cat_name = (instance.category.category_name or '').lower().strip()
            if cat_name == 'before repair' or 'issue' in cat_name:
                file_name = (instance.file_name or '').lower()
                is_audio = 'voice_note' in file_name or 'recording' in file_name or file_name.endswith(('.mp3', '.wav', '.ogg', '.m4a', '.aac'))
                if not is_audio:
                    before_media = Media.objects.filter(
                        ticket=instance.ticket,
                        category=instance.category
                    ).exclude(media_id=instance.media_id)
                    non_audio_remaining = [
                        m for m in before_media
                        if not ('voice_note' in (m.file_name or '').lower() or 'recording' in (m.file_name or '').lower() or (m.file_name or '').lower().endswith(('.mp3', '.wav', '.ogg', '.m4a', '.aac')))
                    ]
                    if len(non_audio_remaining) < 1:
                        from rest_framework.exceptions import ValidationError
                        raise ValidationError({'detail': 'Cannot delete media: At least one Before Repair photo or video must be kept.'})
        instance.delete()


class NotificationViewSet(viewsets.ModelViewSet):
    queryset = Notification.objects.all()
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if user and user.is_authenticated:
            return self.queryset.filter(user=user)
        return self.queryset.none()


class SubscribePushView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            subscription = request.data.get("subscription")
            old_endpoint = request.data.get("old_endpoint")

            if not subscription:
                return Response(
                    {"success": False, "message": "Subscription is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            endpoint = subscription.get("endpoint")
            keys = subscription.get("keys", {})
            p256dh = keys.get("p256dh")
            auth = keys.get("auth")

            if not endpoint:
                return Response(
                    {"success": False, "message": "Endpoint is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not p256dh or not auth:
                return Response(
                    {"success": False, "message": "Subscription keys are required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if old_endpoint and old_endpoint != endpoint:
                PushSubscription.objects.filter(
                    user=request.user, endpoint=old_endpoint).delete()

            PushSubscription.objects.update_or_create(
                endpoint=endpoint,
                defaults={
                    "user": request.user,
                    "p256dh": p256dh,
                    "auth": auth,
                    "is_active": True,
                },
            )

            return Response({"success": True, "message": "Push subscription saved."})

        except Exception as error:
            return Response(
                {"success": False, "message": str(error)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class UnsubscribePushView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            endpoint = request.data.get("endpoint")

            if not endpoint:
                return Response(
                    {"success": False, "message": "Endpoint is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            PushSubscription.objects.filter(
                user=request.user,
                endpoint=endpoint,
            ).update(is_active=False)

            return Response({"success": True})

        except Exception as error:
            return Response(
                {"success": False, "message": str(error)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


PROJECT_DIR = str(settings.BASE_DIR.parent)


def run_command(command, cwd=None):
    result = subprocess.run(
        command,
        cwd=cwd,
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    return {
        "command": command,
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "success": result.returncode == 0,
    }


def create_deployment_notification(title, message):
    from apps.common.models import Notification
    User = get_user_model()

    # Notify superusers so they know deployment status
    users = User.objects.filter(is_superuser=True)
    if not users.exists():
        users = User.objects.filter(is_staff=True)
    if not users.exists():
        users = User.objects.all()[:1]

    for user in users:
        try:
            Notification.objects.create(
                user=user,
                notification_type="deployment",
                title=title,
                message=message,
            )
        except Exception as e:
            print("Failed to create deployment notification:", e)


def log_to_file(text):
    log_file_path = os.path.join(PROJECT_DIR, "deploy.log")
    try:
        with open(log_file_path, "a", encoding="utf-8") as f:
            f.write(f"[{timezone.now().isoformat()}] {text}\n\n")
    except Exception as e:
        print("Failed to write to deploy.log file:", e)


def run_deployment():
    from django.db import connection
    try:
        _run_deployment()
    finally:
        # Runs in its own thread, so nothing else returns its connection to the pool.
        connection.close()


def _run_deployment():
    start_msg = "Deployment process has started on the server."
    create_deployment_notification("Deployment Started", start_msg)
    log_to_file(f"STATUS: Deployment Started\n{start_msg}")

    logs = []

    commands = [
        (
            "refresh.bat",
            PROJECT_DIR,
        ),
    ]

    try:
        for command, cwd in commands:
            result = run_command(command, cwd)
            log_entry = (
                f"COMMAND: {command}\n"
                f"RETURN CODE: {result['returncode']}\n"
                f"STDOUT:\n{result['stdout']}\n"
                f"STDERR:\n{result['stderr']}\n"
                f"{'='*40}"
            )
            logs.append(log_entry + "\n")
            log_to_file(log_entry)

            if not result["success"]:
                error_msg = result["stderr"] or result["stdout"]
                fail_msg = f"Command '{command}' failed.\n\nError:\n{error_msg}\n\nFull Logs:\n" + "\n".join(
                    logs)
                create_deployment_notification("Deployment Failed", fail_msg)
                log_to_file(f"STATUS: Deployment Failed\n{fail_msg}")
                return

        success_msg = "Deployment completed successfully!\n\nFull Logs:\n" + \
            "\n".join(logs)
        create_deployment_notification("Deployment Success", success_msg)
        log_to_file(f"STATUS: Deployment Success\n{success_msg}")

    except Exception as exc:
        err_msg = f"An unexpected error occurred: {exc}\n\nFull Logs:\n" + "\n".join(
            logs)
        create_deployment_notification("Deployment Failed", err_msg)
        log_to_file(f"STATUS: Deployment Failed\n{err_msg}")


class GithubWebhookView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        # Verify Github Signature if secret is configured
        signature = request.headers.get("X-Hub-Signature-256")
        secret = os.getenv("GITHUB_WEBHOOK_SECRET") or getattr(
            settings, "GITHUB_WEBHOOK_SECRET", None)

        if secret:
            if not signature:
                return Response(
                    {"success": False, "message": "Signature is required when GITHUB_WEBHOOK_SECRET is set."},
                    status=status.HTTP_401_UNAUTHORIZED
                )
            try:
                sha_name, signature_hash = signature.split('=')
                if sha_name != 'sha256':
                    return Response(
                        {"success": False,
                            "message": "Only sha256 signature is supported."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                mac = hmac.new(secret.encode('utf-8'),
                               msg=request.body, digestmod=hashlib.sha256)
                if not hmac.compare_digest(mac.hexdigest(), signature_hash):
                    return Response(
                        {"success": False, "message": "Invalid signature check."},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Exception as e:
                return Response(
                    {"success": False,
                        "message": f"Verification error: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )

        thread = threading.Thread(target=run_deployment)
        thread.daemon = True
        thread.start()
        return Response({"success": True, "message": "Deployment triggered."})



class CanRestartServers(IsAuthenticated):
    message = "You do not have permission to restart the servers."

    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.has_perm(
            "common.can_restart_servers")


class ServerStatusView(APIView):
    """GET: state of the app and database services and the last restart."""
    permission_classes = [CanRestartServers]

    def get(self, request):
        from . import server_control
        return Response(server_control.get_status())


class ServerRestartView(APIView):
    """POST {"target": "server" | "db" | "all"}: restart those services (no code pull)."""
    permission_classes = [CanRestartServers]

    def post(self, request):
        from . import server_control
        target = str(request.data.get("target", "")).strip().lower()
        try:
            restart = server_control.start_restart(target, request.user)
        except server_control.RestartError as exc:
            return Response({"success": False, "message": exc.message}, status=exc.status_code)
        return Response(
            {"success": True, "message": "Restart started.", "last_restart": restart},
            status=status.HTTP_202_ACCEPTED,
        )


class DashboardUpdateViewSet(viewsets.ModelViewSet):
    """
    API endpoint for viewing and managing Dashboard Updates (What's New / Tutorials).
    """
    queryset = DashboardUpdate.objects.all()
    serializer_class = DashboardUpdateSerializer
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def _check_admin_permission(self):
        user = self.request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(user, 'role') and user.role else '') if user else ''
        is_admin = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'management', 'main administrator', 'main_admin') or
            user.has_perm('common.add_dashboardupdate') or
            user.has_perm('common.change_dashboardupdate')
        )
        if not is_admin:
            raise exceptions.PermissionDenied({'detail': 'You do not have permission to manage dashboard updates.'})

    def perform_create(self, serializer):
        self._check_admin_permission()
        serializer.save()

    def perform_update(self, serializer):
        self._check_admin_permission()
        serializer.save()

    def perform_destroy(self, instance):
        self._check_admin_permission()
        instance.delete()

    def get_queryset(self):
        user = self.request.user
        role_name = (user.role.role_name.lower().strip() if hasattr(user, 'role') and user.role else '') if user else ''
        is_admin = (
            user.is_superuser or
            getattr(user, 'is_staff', False) or
            role_name in ('administrator', 'admin', 'office administrator', 'office admin', 'management', 'main administrator', 'main_admin') or
            user.has_perm('common.change_dashboardupdate')
        )

        # For single object actions (retrieve, update, partial_update, destroy), allow access if admin
        if self.action in ['retrieve', 'update', 'partial_update', 'destroy']:
            if is_admin:
                return DashboardUpdate.objects.all().prefetch_related('roles')

        all_param = self.request.query_params.get('all', '').lower() in ('true', '1')
        if is_admin and all_param:
            return DashboardUpdate.objects.all().prefetch_related('roles').order_by('-priority', '-created_at')

        now = timezone.now()
        qs = DashboardUpdate.objects.filter(is_active=True).filter(
            Q(hide_after__isnull=True) | Q(hide_after__gt=now)
        )

        # Onboarding updates: visible only during the user's first N days.
        account_age_days = (now - user.date_joined).days
        qs = qs.filter(
            Q(new_user_days__isnull=True) | Q(new_user_days__gt=account_age_days)
        )

        if user and not user.is_anonymous and hasattr(user, 'role') and user.role:
            qs = qs.filter(
                Q(roles__isnull=True) | Q(roles=user.role)
            )
        elif not is_admin:
            qs = qs.filter(roles__isnull=True)

        return qs.prefetch_related('roles').distinct().order_by('-priority', '-created_at')
