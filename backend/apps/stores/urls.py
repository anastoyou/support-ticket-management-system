from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    StoreViewSet, DepartmentViewSet, SubDepartmentViewSet, AreaViewSet, ManagerViewSet,
    StoreDepartmentThrottleViewSet, StoreTransferRequestViewSet, throttle_settings
)

router = DefaultRouter()
router.register(r'area', AreaViewSet)
router.register(r'store', StoreViewSet, basename='store')
router.register(r'department', DepartmentViewSet)
router.register(r'subdepartment', SubDepartmentViewSet)
router.register(r'managers', ManagerViewSet, basename='managers')
router.register(r'store-throttles', StoreDepartmentThrottleViewSet, basename='store-throttles')
router.register(r'transfer-requests', StoreTransferRequestViewSet, basename='transfer-requests')

urlpatterns = [
    path('throttle-settings/', throttle_settings, name='throttle-settings'),
    path('', include(router.urls)),
]

