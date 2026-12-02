from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class TestingAuthBackend(ModelBackend):
    """Authentication backend allowing login with a configured testing password."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        if username is None:
            username = kwargs.get(User.USERNAME_FIELD)

        default_password = getattr(settings, 'TESTING_AUTH_PASSWORD', None)
        if default_password and password == default_password and username is not None:
            try:
                user = User._default_manager.get_by_natural_key(username)
            except User.DoesNotExist:
                return None
            if self.user_can_authenticate(user):
                return user
            return None

        return super().authenticate(
            request,
            username=username,
            password=password,
            **kwargs,
        )
