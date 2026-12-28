from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .speech import TranscribeView
from .views import MediaCategoryViewSet, MediaViewSet, NotificationViewSet, SubscribePushView, UnsubscribePushView, GithubWebhookView, DashboardUpdateViewSet, ServerStatusView, ServerRestartView

router = DefaultRouter()
router.register(r'mediacategory', MediaCategoryViewSet)
router.register(r"media", MediaViewSet, basename="media")
router.register(r'notification', NotificationViewSet)
router.register(r'dashboard-updates', DashboardUpdateViewSet, basename='dashboard-updates')

urlpatterns = [
    path('', include(router.urls)),

    path('speech/transcribe/', TranscribeView.as_view(), name='speech-transcribe'),

    path(
        'push/subscribe/',
        SubscribePushView.as_view(),
        name='push-subscribe'
    ),

    path(
        'push/unsubscribe/',
        UnsubscribePushView.as_view(),
        name='push-unsubscribe'
    ),

    path(
        'deploy/webhook/',
        GithubWebhookView.as_view(),
        name='deploy-webhook'
    ),

    path('system/status/', ServerStatusView.as_view(), name='system-status'),
    path('system/restart/', ServerRestartView.as_view(), name='system-restart'),

]
