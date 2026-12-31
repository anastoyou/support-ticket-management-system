"""
Views for Reports App.
"""

from django.db.models import Q
from django.http import HttpResponse
from rest_framework import viewsets, status, permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.response import Response

from .models import ReportDefinition, ReportGenerationLog, ReportSchedule
from .serializers import (
    ReportDefinitionSerializer,
    ReportGenerationLogSerializer,
    ReportExecuteRequestSerializer,
    ReportScheduleSerializer,
)
from .registry import registry
from .query_engine import execute_report
from .renderers.html_renderer import HtmlRenderer
from .renderers.pdf_renderer import PdfRenderer
from .renderers.excel_renderer import ExcelRenderer
from .renderers.csv_renderer import CsvRenderer


class CanGenerateReportPermission(permissions.BasePermission):
    """
    Allows access to users with 'reports.can_generate_report' permission,
    superusers, or admin roles.
    """
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True
        role_name = getattr(getattr(request.user, 'role', None), 'role_name', '').lower()
        if role_name in ('admin', 'administrator', 'main administrator'):
            return True
        return request.user.has_perm('reports.can_generate_report')


class ReportScheduleViewSet(viewsets.ModelViewSet):
    """ViewSet for managing automated report schedules."""

    permission_classes = [permissions.IsAuthenticated, CanGenerateReportPermission]
    serializer_class = ReportScheduleSerializer

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return ReportSchedule.objects.all()
        return ReportSchedule.objects.filter(report__created_by=user)


class ReportDefinitionViewSet(viewsets.ModelViewSet):
    """ViewSet for managing saved report definitions."""

    permission_classes = [permissions.IsAuthenticated, CanGenerateReportPermission]
    serializer_class = ReportDefinitionSerializer

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            return ReportDefinition.objects.all()

        visible = Q(created_by=user) | Q(is_public=True)
        if user.role:
            # Matched here, not with shared_roles__contains, which SQLite does not support.
            shared = ReportDefinition.objects.filter(
                shared_roles__isnull=False).values_list('pk', 'shared_roles')
            visible |= Q(pk__in=[
                pk for pk, roles in shared if user.role.role_name in (roles or [])])
        return ReportDefinition.objects.filter(visible)

    def _check_can_change(self, report):
        """Seeing a public or shared report does not allow changing it for everyone."""
        user = self.request.user
        if not user.is_superuser and report.created_by_id != user.pk:
            raise PermissionDenied('Only the person who created this report can change it.')

    def _sanitize_definition(self, definition):
        if not isinstance(definition, dict):
            return definition
        definition = dict(definition)
        filters = definition.get('filters', {})
        if isinstance(filters, dict) and 'conditions' in filters:
            clean_conds = []
            for cond in filters.get('conditions', []):
                if isinstance(cond, dict):
                    op = cond.get('operator', 'equals')
                    val = cond.get('value')
                    if op not in ('is_null', 'is_not_null') and (val is None or (isinstance(val, str) and str(val).strip() == '')):
                        continue
                    clean_conds.append(cond)
            definition['filters']['conditions'] = clean_conds
        return definition

    def perform_create(self, serializer):
        definition = self._sanitize_definition(serializer.validated_data.get('definition', {}))
        serializer.save(created_by=self.request.user, definition=definition)

    def perform_update(self, serializer):
        self._check_can_change(serializer.instance)
        definition = self._sanitize_definition(serializer.validated_data.get('definition', {}))
        serializer.save(updated_by=self.request.user, definition=definition)

    def perform_destroy(self, instance):
        self._check_can_change(instance)
        instance.delete()

    @action(detail=True, methods=['post'])
    def duplicate(self, request, pk=None):
        report = self.get_object()
        new_report = ReportDefinition.objects.create(
            name=f"{report.name} (Copy)",
            description=report.description,
            data_source=report.data_source,
            definition=report.definition,
            theme=report.theme,
            page_orientation=report.page_orientation,
            page_size=report.page_size,
            created_by=request.user,
            is_public=False,
        )
        serializer = self.get_serializer(new_report)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated, CanGenerateReportPermission])
def list_data_sources(request):
    """List all registered reportable data sources."""
    sources = registry.list_sources()
    return Response(sources)


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated, CanGenerateReportPermission])
def get_source_fields(request, key):
    """Get hierarchical field tree for a data source."""
    rm = registry.get(key)
    if not rm:
        return Response({'detail': f'Data source {key} not found.'}, status=status.HTTP_404_NOT_FOUND)

    fields = registry.get_field_tree(key)
    return Response({
        'key': key,
        'label': rm.label,
        'description': rm.description,
        'fields': fields,
    })


@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated, CanGenerateReportPermission])
def preview_report(request):
    """Execute report definition and return preview data (JSON)."""
    serializer = ReportExecuteRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    data = serializer.validated_data
    try:
        res = execute_report(
            data_source=data['data_source'],
            definition=data['definition'],
            user=request.user,
            runtime_filters=data.get('runtime_filters'),
            export_format='preview',
        )

        # Log preview execution
        ReportGenerationLog.objects.create(
            report_name=data['definition'].get('name', 'Ad-hoc Preview'),
            data_source=data['data_source'],
            generated_by=request.user,
            export_format='preview',
            filters_used=data.get('runtime_filters', {}),
            definition_snapshot=data['definition'],
            row_count=res['row_count'],
            duration_ms=res['duration_ms'],
        )

        return Response(res)
    except Exception as e:
        return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated, CanGenerateReportPermission])
def export_report(request):
    """Export report to PDF, Excel, or CSV."""
    serializer = ReportExecuteRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    data = serializer.validated_data
    export_format = data.get('format', 'pdf').lower()

    try:
        report_data = execute_report(
            data_source=data['data_source'],
            definition=data['definition'],
            user=request.user,
            runtime_filters=data.get('runtime_filters'),
            export_format=export_format,
        )

        metadata = {
            'name': data['definition'].get('name', 'Report'),
            'description': data['definition'].get('description', ''),
            'theme': data['definition'].get('theme', 'corporate_blue'),
            'page_orientation': data['definition'].get('page_orientation', 'portrait'),
            'page_size': data['definition'].get('page_size', 'A4'),
        }

        # Select renderer
        if export_format == 'pdf':
            renderer = PdfRenderer(report_data, data['definition'], metadata)
        elif export_format == 'excel':
            renderer = ExcelRenderer(report_data, data['definition'], metadata)
        elif export_format == 'csv':
            renderer = CsvRenderer(report_data, data['definition'], metadata)
        else:
            renderer = HtmlRenderer(report_data, data['definition'], metadata)

        output = renderer.render()
        filename = f"{metadata['name'].lower().replace(' ', '_')}.{renderer.file_extension}"

        # Audit Log
        ReportGenerationLog.objects.create(
            report_name=metadata['name'],
            data_source=data['data_source'],
            generated_by=request.user,
            export_format=export_format,
            filters_used=data.get('runtime_filters', {}),
            definition_snapshot=data['definition'],
            row_count=report_data['row_count'],
            duration_ms=report_data['duration_ms'],
        )

        if isinstance(output, str):
            output_bytes = output.encode('utf-8')
        else:
            output_bytes = output

        response = HttpResponse(output_bytes, content_type=renderer.content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Content-Length'] = str(len(output_bytes))
        return response

    except Exception as e:
        return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def generation_logs(request):
    """List generation logs for audit/history."""
    logs = ReportGenerationLog.objects.select_related('generated_by')[:100]
    serializer = ReportGenerationLogSerializer(logs, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def list_templates(request):
    """List pre-built report templates."""
    from .templates_registry import get_prebuilt_templates
    return Response(get_prebuilt_templates())


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def dashboard_metrics(request):
    """Get dynamic role-tailored dashboard metrics and worker performance stats."""
    from .metrics_engine import get_dashboard_metrics
    from_date = request.query_params.get('from_date')
    to_date = request.query_params.get('to_date')
    date_type = request.query_params.get('date_type')
    store_id = request.query_params.get('store')
    department_id = request.query_params.get('department')

    metrics = get_dashboard_metrics(
        user=request.user,
        from_date_str=from_date,
        to_date_str=to_date,
        date_type=date_type,
        store_id=store_id,
        department_id=department_id
    )
    return Response(metrics)


