from rest_framework import serializers
from .models import Store, Department, SubDepartment, Area, StoreDepartmentThrottle


class AreaSerializer(serializers.ModelSerializer):
    store_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Area
        fields = '__all__'
        depth = 1


class StoreSerializer(serializers.ModelSerializer):
    short_code = serializers.CharField(max_length=3, required=True, allow_blank=False)

    class Meta:
        model = Store
        fields = '__all__'

    def validate_short_code(self, value):
        if value:
            val = value.strip().upper()
            if len(val) > 3:
                raise serializers.ValidationError("Short code cannot exceed 3 characters.")
            return val
        raise serializers.ValidationError("Short code is required.")

    def update(self, instance, validated_data):
        from django.utils import timezone
        instance.store_updated_at = timezone.now()
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['store_name'] = str(instance)
        
        # Nested serialization for area
        if instance.area:
            representation['area'] = {
                'area_id': instance.area.area_id,
                'area_name': instance.area.area_name
            }
        else:
            representation['area'] = None

        # Nested serialization for manager
        if instance.manager:
            representation['manager'] = {
                'user_id': instance.manager.user_id,
                'full_name': instance.manager.full_name,
                'username': instance.manager.username,
                'employee_no': instance.manager.employee_no,
                'phone': getattr(instance.manager, 'phone', None),
                'whatsapp_number': getattr(instance.manager, 'whatsapp_number', None)
            }
        else:
            representation['manager'] = None

        return representation


class ManagerSerializer(serializers.ModelSerializer):
    store = serializers.SerializerMethodField()
    store_id = serializers.CharField(write_only=True, required=False, allow_null=True, allow_blank=True)
    accessible_stores = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Store.objects.all(),
        required=False
    )
    username = serializers.CharField(required=False)
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    employee_no = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta:
        from apps.accounts.models import CustomUser
        model = CustomUser
        fields = [
            'user_id', 'employee_no', 'username', 'password', 'email', 'full_name', 'phone', 
            'whatsapp_number', 'role', 'store', 'store_id', 'accessible_stores', 'active', 'last_login', 'profile_image'
        ]
        depth = 1

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        from apps.stores.serializers import StoreSerializer
        representation['accessible_stores'] = StoreSerializer(
            instance.accessible_stores.all(), many=True
        ).data
        return representation

    def validate(self, attrs):
        from apps.accounts.models import CustomUser
        instance = getattr(self, 'instance', None)

        emp_no = attrs.get('employee_no')
        if emp_no and isinstance(emp_no, str) and emp_no.strip():
            clean_emp_no = emp_no.strip()
            qs = CustomUser.objects.filter(employee_no__iexact=clean_emp_no)
            if instance:
                qs = qs.exclude(pk=instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'employee_no': 'A user with this Employee ID already exists.'})

        username = attrs.get('username')
        if username and isinstance(username, str) and username.strip():
            clean_username = username.strip()
            qs = CustomUser.objects.filter(username__iexact=clean_username)
            if instance:
                qs = qs.exclude(pk=instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'username': 'A user with this username already exists.'})

        email = attrs.get('email')
        if email and isinstance(email, str) and email.strip():
            clean_email = email.strip()
            qs = CustomUser.objects.filter(email__iexact=clean_email)
            if instance:
                qs = qs.exclude(pk=instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'email': 'A user with this email already exists.'})

        return attrs

    def get_store(self, obj):
        store = getattr(obj, 'managed_store', None)
        if store:
            return {
                'store_id': store.store_id,
                'store_name': store.store_name
            }
        return None

    def create(self, validated_data):
        from apps.accounts.models import CustomUser, Role
        store_id = validated_data.pop('store_id', None)
        password = validated_data.pop('password', None)
        accessible_stores = validated_data.pop('accessible_stores', None)
        
        try:
            role = Role.objects.get(role_name__icontains='Store Manager')
        except Role.DoesNotExist:
            try:
                role = Role.objects.get(pk=3)
            except Role.DoesNotExist:
                role = None

        email = validated_data.get('email')
        username = validated_data.get('username') or email

        user = CustomUser.objects.create(
            employee_no=validated_data.get('employee_no'),
            username=username,
            email=email,
            full_name=validated_data.get('full_name'),
            phone=validated_data.get('phone'),
            whatsapp_number=validated_data.get('whatsapp_number'),
            role=role,
            active=validated_data.get('active', False)
        )
        if password:
            user.set_password(password)
        else:
            user.set_password("123456")  # default password
        user.save()

        # Assign permission group
        from apps.accounts.serializers import assign_role_group
        assign_role_group(user)

        if store_id:
            try:
                store = Store.objects.get(pk=store_id)
                store.manager = user
                store.save()
            except Store.DoesNotExist:
                pass

        if accessible_stores is not None:
            user.accessible_stores.set(accessible_stores)

        return user

    def update(self, instance, validated_data):
        store_id = validated_data.pop('store_id', None)
        password = validated_data.pop('password', None)
        accessible_stores = validated_data.pop('accessible_stores', None)
        request = self.context.get('request')
        
        can_edit_full = True
        if request and hasattr(request, 'user') and request.user.is_authenticated:
            if not request.user.is_superuser and not request.user.has_perm('accounts.can_edit_full_manager_details'):
                can_edit_full = False

        instance.full_name = validated_data.get('full_name', instance.full_name)
        instance.email = validated_data.get('email', instance.email)
        instance.phone = validated_data.get('phone', instance.phone)
        instance.whatsapp_number = validated_data.get('whatsapp_number', instance.whatsapp_number)
        if 'active' in validated_data:
            instance.active = validated_data.get('active')

        if can_edit_full:
            if 'employee_no' in validated_data:
                emp_no = validated_data.get('employee_no')
                instance.employee_no = emp_no.strip() if (emp_no and isinstance(emp_no, str) and emp_no.strip()) else None
            if 'username' in validated_data and validated_data.get('username'):
                instance.username = validated_data.get('username')
            if password:
                instance.set_password(password)

        instance.save()

        if store_id is not None:
            # Clear existing store relation
            Store.objects.filter(manager=instance).update(manager=None)
            if store_id:
                try:
                    store = Store.objects.get(pk=store_id)
                    Store.objects.filter(manager=store.manager).exclude(pk=store_id).update(manager=None)
                    store.manager = instance
                    store.save()
                except Store.DoesNotExist:
                    pass
        else:
            Store.objects.filter(manager=instance).update(manager=None)

        if accessible_stores is not None:
            instance.accessible_stores.set(accessible_stores)

        return instance


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = '__all__'
        depth = 1


class SubDepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubDepartment
        fields = '__all__'
        depth = 1


class SubDepartmentWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubDepartment
        fields = '__all__'


def _store_brief(store):
    if not store:
        return None
    return {
        'store_id': store.store_id,
        'store_name': str(store),
        'short_code': store.short_code,
        'area': store.area.area_name if store.area_id and store.area else None,
    }


def _user_brief(user):
    if not user:
        return None
    return {
        'user_id': user.user_id,
        'full_name': user.full_name,
        'employee_no': user.employee_no,
        'username': user.username,
    }


class StoreTransferRequestSerializer(serializers.ModelSerializer):
    requested_store = serializers.PrimaryKeyRelatedField(
        queryset=Store.objects.filter(active=True), required=False, allow_null=True)
    requested_accessible_stores = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Store.objects.filter(active=True), required=False)

    class Meta:
        from .models import StoreTransferRequest
        model = StoreTransferRequest
        fields = [
            'request_id', 'requested_store', 'requested_accessible_stores', 'reason',
            'status', 'modified_by_admin', 'admin_remarks', 'reviewed_at',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'status', 'modified_by_admin', 'admin_remarks', 'reviewed_at',
            'created_at', 'updated_at',
        ]

    def validate(self, attrs):
        store = attrs.get('requested_store')
        access = attrs.get('requested_accessible_stores') or []
        if not store and not access:
            raise serializers.ValidationError(
                'Select the store you want to manage or at least one store to access.')
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        requester = instance.requester
        live_store = getattr(requester, 'managed_store', None) if requester else None

        data['requester'] = _user_brief(requester)
        data['reviewed_by'] = _user_brief(instance.reviewed_by)
        data['previous_store'] = _store_brief(instance.previous_store)
        data['previous_accessible_stores'] = [
            _store_brief(s) for s in instance.previous_accessible_stores.all()]
        data['requested_store'] = _store_brief(instance.requested_store)
        data['requested_accessible_stores'] = [
            _store_brief(s) for s in instance.requested_accessible_stores.all()]
        # Live assignment, so an admin sees what will actually change right now
        data['current_store'] = _store_brief(live_store)
        data['current_accessible_stores'] = [
            _store_brief(s) for s in requester.accessible_stores.all()] if requester else []

        # One store has only one manager: flag who would be displaced
        target = instance.requested_store
        conflict = None
        if target and target.manager_id and target.manager_id != instance.requester_id:
            conflict = _user_brief(target.manager)
        data['requested_store_current_manager'] = conflict
        return data


class StoreDepartmentThrottleSerializer(serializers.ModelSerializer):
    store_name = serializers.CharField(source='store.store_name', read_only=True)
    department_name = serializers.CharField(source='department.department_name', read_only=True)

    class Meta:
        from .models import StoreDepartmentThrottle
        model = StoreDepartmentThrottle
        fields = '__all__'

