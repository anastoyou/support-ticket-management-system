"""
Report Query Engine — Safe QuerySet Builder

Converts a report definition JSON into Django ORM queries.
Uses subquery annotations for aggregations to prevent Cartesian product issues.
Applies row-level security via registry data_filter_fn.
"""

import time
from decimal import Decimal

from django.db.models import (
    Q, F, Value, Count, Sum, Avg, Min, Max,
    Subquery, OuterRef, CharField, DecimalField,
    IntegerField, DateField, DateTimeField,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from .registry import registry


# Maximum rows a report can return
MAX_REPORT_ROWS = 10_000

# Lookup operators mapping
LOOKUP_MAP = {
    'equals': 'exact',
    'not_equals': 'exact',         # negated via ~Q
    'contains': 'icontains',
    'not_contains': 'icontains',   # negated via ~Q
    'starts_with': 'istartswith',
    'ends_with': 'iendswith',
    'gt': 'gt',
    'gte': 'gte',
    'lt': 'lt',
    'lte': 'lte',
    'in': 'in',
    'not_in': 'in',               # negated via ~Q
    'is_null': 'isnull',
    'is_not_null': 'isnull',       # negated via ~Q
    'range': 'range',
    'date_equals': 'date',
    'year': 'year',
    'month': 'month',
}

# Aggregation function mapping
AGG_MAP = {
    'count': Count,
    'sum': Sum,
    'avg': Avg,
    'min': Min,
    'max': Max,
}


class QueryEngineError(Exception):
    """Raised for invalid query configurations."""
    pass


class ReportQueryEngine:
    """
    Build a Django QuerySet from a report definition dict.

    Expected definition schema:
    {
        "columns": [
            {"path": "work_order_no", "label": "WO#", "width": 80},
            {"path": "store__store_name", "label": "Store"},
            {"path": "priority__priority_name", "label": "Priority"},
        ],
        "filters": {
            "logic": "AND",
            "conditions": [
                {"path": "status__status_name", "operator": "equals", "value": "Open"},
                {"path": "created_date", "operator": "gte", "value": "2025-01-01"},
            ]
        },
        "sorting": [
            {"path": "created_date", "direction": "desc"},
        ],
        "grouping": {
            "fields": ["store__store_name"],
            "aggregations": [
                {"path": "ticket_id", "function": "count", "label": "Total Tickets"},
                {"path": "expenses__amount", "function": "sum", "label": "Total Expenses"},
            ]
        },
        "aggregations": [
            {"path": "ticket_id", "function": "count", "label": "Total Count"},
        ]
    }
    """

    def __init__(self, data_source: str, definition: dict, user, runtime_filters: dict | None = None):
        self.data_source = data_source
        self.definition = definition
        self.user = user
        self.runtime_filters = runtime_filters or {}
        self.rm = registry.get(data_source)
        if not self.rm:
            raise QueryEngineError(f"Data source '{data_source}' is not registered.")
        self.model = self.rm.model_class

    def build_queryset(self) -> tuple:
        """
        Build and return (queryset, column_paths, is_grouped).

        Returns:
            queryset: Django QuerySet
            column_paths: list of field paths for data extraction
            is_grouped: whether this is a grouped/aggregated query
        """
        start = time.time()

        qs = self.model.objects.all()

        # 1. Apply row-level security
        qs = self._apply_security(qs)

        # 2. Apply definition filters
        qs = self._apply_filters(qs, self.definition.get('filters'))

        # 3. Apply runtime filters (user-provided at generation time)
        qs = self._apply_runtime_filters(qs)

        # 4. Determine columns
        columns = self.definition.get('columns', [])
        column_paths = [c['path'] for c in columns]

        # 5. Check for grouping
        grouping = self.definition.get('grouping')
        is_grouped = bool(grouping and grouping.get('fields'))

        if is_grouped:
            qs = self._apply_grouping(qs, grouping, column_paths)
        else:
            # Safely apply select_related (FKs only) and prefetch_related (Reverse relations/M2M)
            select_fields, prefetch_fields = self._extract_relation_paths(column_paths)
            if select_fields:
                qs = qs.select_related(*select_fields)
            if prefetch_fields:
                qs = qs.prefetch_related(*prefetch_fields)

            # Apply subquery annotations for reverse-relation aggregations
            aggregations = self.definition.get('aggregations', [])
            qs = self._apply_subquery_aggregations(qs, aggregations)

        # 6. Apply sorting
        qs = self._apply_sorting(qs)

        # 7. Apply distinct to avoid duplicates
        if not is_grouped:
            qs = qs.distinct()

        # 8. Enforce row limit
        qs = qs[:MAX_REPORT_ROWS]

        duration_ms = int((time.time() - start) * 1000)
        return qs, column_paths, is_grouped, duration_ms

    def _apply_security(self, qs):
        """Apply row-level data filters based on user role."""
        if self.rm.data_filter_fn:
            security_filter = self.rm.data_filter_fn(self.user)
            if isinstance(security_filter, Q):
                qs = qs.filter(security_filter)
            elif isinstance(security_filter, dict):
                qs = qs.filter(**security_filter)
        # Expenses and work logs of unapproved emergency tickets are drafts: not reported.
        from apps.finance.models import Expense
        from apps.maintenance.models import WorkLog
        from apps.maintenance.drafts import exclude_drafts
        if issubclass(self.model, (Expense, WorkLog)):
            qs = exclude_drafts(qs)
        return qs

    def _apply_filters(self, qs, filters_config):
        """Build Q objects from the filter definition."""
        if not filters_config:
            return qs

        q = self._build_q(filters_config)
        if q:
            qs = qs.filter(q)
        return qs

    def _build_q(self, filter_config) -> Q | None:
        """Recursively build Q objects from filter config."""
        if not filter_config:
            return None

        logic = filter_config.get('logic', 'AND').upper()
        conditions = filter_config.get('conditions', [])

        if not conditions:
            return None

        q_objects = []
        for condition in conditions:
            # Nested group
            if 'logic' in condition and 'conditions' in condition:
                sub_q = self._build_q(condition)
                if sub_q:
                    q_objects.append(sub_q)
                continue

            path = condition.get('path', '')
            operator = condition.get('operator', 'equals')
            value = condition.get('value')

            if not path:
                continue

            q_obj = self._condition_to_q(path, operator, value)
            if q_obj is not None:
                q_objects.append(q_obj)

        if not q_objects:
            return None

        combined = q_objects[0]
        for q_obj in q_objects[1:]:
            if logic == 'OR':
                combined = combined | q_obj
            else:
                combined = combined & q_obj

        return combined

    def _condition_to_q(self, path: str, operator: str, value) -> Q | None:
        """Convert a single condition to a Q object."""
        negate = operator in ('not_equals', 'not_contains', 'not_in', 'is_not_null')

        if operator in ('is_null', 'is_not_null'):
            value = True
        elif operator in ('this_month', 'last_month', 'this_year', 'last_year'):
            from django.utils import timezone
            import datetime
            today = timezone.now().date()
            django_path = path.replace('.', '__')

            if operator == 'this_month':
                first = today.replace(day=1)
                q = Q(**{f"{django_path}__gte": first, f"{django_path}__lte": today})
            elif operator == 'last_month':
                first_this = today.replace(day=1)
                last_prev = first_this - datetime.timedelta(days=1)
                first_prev = last_prev.replace(day=1)
                q = Q(**{f"{django_path}__gte": first_prev, f"{django_path}__lte": last_prev})
            elif operator == 'this_year':
                first = today.replace(month=1, day=1)
                q = Q(**{f"{django_path}__gte": first, f"{django_path}__lte": today})
            elif operator == 'last_year':
                first_prev = today.replace(year=today.year - 1, month=1, day=1)
                last_prev = today.replace(year=today.year - 1, month=12, day=31)
                q = Q(**{f"{django_path}__gte": first_prev, f"{django_path}__lte": last_prev})

            return ~q if negate else q

        elif value is None or (isinstance(value, str) and value.strip() == ''):
            return None

        if operator == 'in' or operator == 'not_in':
            if isinstance(value, str):
                value = [v.strip() for v in value.split(',')]

        if operator == 'range':
            django_path = path.replace('.', '__')
            if isinstance(value, str) and ',' in value:
                value = [v.strip() for v in value.split(',')]
            if isinstance(value, (list, tuple)) and len(value) >= 2 and value[0] and value[1]:
                q = Q(**{f"{django_path}__gte": value[0], f"{django_path}__lte": value[1]})
                return ~q if negate else q
            elif isinstance(value, (list, tuple)) and len(value) > 0 and value[0]:
                return Q(**{f"{django_path}__gte": value[0]})
            elif isinstance(value, (list, tuple)) and len(value) > 1 and value[1]:
                return Q(**{f"{django_path}__lte": value[1]})
            else:
                return None

        lookup = LOOKUP_MAP.get(operator)
        if not lookup:
            return None

        django_path = path.replace('.', '__')
        lookup_key = f"{django_path}__{lookup}"

        q = Q(**{lookup_key: value})
        if negate:
            q = ~q

        return q

    def _apply_runtime_filters(self, qs):
        """Apply additional filters passed at report generation time."""
        if not self.runtime_filters:
            return qs

        runtime_config = {
            'logic': 'AND',
            'conditions': [],
        }

        for path, value in self.runtime_filters.items():
            if value is not None and value != '':
                runtime_config['conditions'].append({
                    'path': path,
                    'operator': 'equals',
                    'value': value,
                })

        return self._apply_filters(qs, runtime_config)

    def _apply_sorting(self, qs):
        """Apply ORDER BY from sorting config."""
        sorting = self.definition.get('sorting', [])
        if not sorting:
            # Default: sort by PK
            pk_name = self.model._meta.pk.name if self.model._meta.pk else 'pk'
            return qs.order_by(f'-{pk_name}')

        order_fields = []
        for sort_item in sorting:
            path = sort_item.get('path', '').replace('.', '__')
            direction = sort_item.get('direction', 'asc').lower()
            if path:
                order_fields.append(f"-{path}" if direction == 'desc' else path)

        if order_fields:
            qs = qs.order_by(*order_fields)
        return qs

    def _apply_grouping(self, qs, grouping, column_paths):
        """Apply GROUP BY with aggregation annotations."""
        group_fields = [f.replace('.', '__') for f in grouping.get('fields', [])]
        aggregations = grouping.get('aggregations', [])

        if not group_fields:
            return qs

        # Automatically exclude NULL entries for reverse-relation group fields so empty orphan rows are omitted
        for gf in group_fields:
            if '__' in gf:
                part = gf.split('__')[0]
                try:
                    field = self.model._meta.get_field(part)
                    if field.auto_created or getattr(field, 'one_to_many', False) or getattr(field, 'many_to_many', False):
                        qs = qs.filter(**{f"{gf}__isnull": False})
                except Exception:
                    pass

        qs = qs.values(*group_fields)

        # Apply aggregation annotations
        annotations = {}
        for agg in aggregations:
            agg_path = agg.get('path', '').replace('.', '__')
            agg_func_name = agg.get('function', 'count').lower()
            agg_label = agg.get('label', f'{agg_func_name}_{agg_path}')
            agg_alias = self._safe_alias(agg_label)

            agg_class = AGG_MAP.get(agg_func_name)
            if agg_class and agg_path:
                annotations[agg_alias] = agg_class(agg_path)

        if annotations:
            qs = qs.annotate(**annotations)

        return qs

    def _apply_subquery_aggregations(self, qs, aggregations):
        """
        Use Subquery annotations for aggregations on reverse relations.
        This prevents Cartesian products when multiple one-to-many joins exist.
        """
        if not aggregations:
            return qs

        pk_name = self.model._meta.pk.name if self.model._meta.pk else 'pk'

        for agg in aggregations:
            agg_path = agg.get('path', '')
            agg_func_name = agg.get('function', 'count').lower()
            agg_label = agg.get('label', f'{agg_func_name}_{agg_path}')
            agg_alias = self._safe_alias(agg_label)

            if '__' not in agg_path:
                # Direct field — safe to annotate normally
                agg_class = AGG_MAP.get(agg_func_name)
                if agg_class:
                    qs = qs.annotate(**{agg_alias: agg_class(agg_path)})
                continue

            # Reverse relation path: e.g., "expenses__amount"
            # Split into relation name and field
            parts = agg_path.split('__')
            relation_name = parts[0]
            field_path = '__'.join(parts[1:])

            # Find the related model through the relation
            try:
                rel = self.model._meta.get_field(relation_name)
                if hasattr(rel, 'related_model'):
                    related_model = rel.related_model
                elif hasattr(rel, 'field'):
                    related_model = rel.field.model
                else:
                    continue

                # Build subquery
                fk_field = self._find_fk_field(related_model, self.model)
                if not fk_field:
                    continue

                sub_qs = related_model.objects.filter(
                    **{fk_field: OuterRef(pk_name)}
                ).values(fk_field)

                agg_class = AGG_MAP.get(agg_func_name)
                if not agg_class:
                    continue

                sub_qs = sub_qs.annotate(agg_val=agg_class(field_path)).values('agg_val')

                # Use Coalesce to default NULL to 0 for numeric aggregations
                if agg_func_name in ('sum', 'count', 'avg'):
                    qs = qs.annotate(**{
                        agg_alias: Coalesce(Subquery(sub_qs), Value(0))
                    })
                else:
                    qs = qs.annotate(**{agg_alias: Subquery(sub_qs)})

            except Exception:
                continue

        return qs

    def _find_fk_field(self, child_model, parent_model) -> str | None:
        """Find the FK field name on child_model that points to parent_model."""
        for field in child_model._meta.get_fields():
            if isinstance(field, (
                    child_model._meta.get_field.__func__.__class__
                    if hasattr(child_model._meta.get_field, '__func__') else type(None),
            )):
                continue
            if hasattr(field, 'related_model') and field.related_model == parent_model:
                return field.name
        return None

    def _extract_relation_paths(self, column_paths: list[str]) -> tuple[list[str], list[str]]:
        """
        Safely categorize relation paths into select_related (Forward FK/OneToOne only)
        and prefetch_related (Reverse relations / M2M).
        """
        select_fields = set()
        prefetch_fields = set()

        for path in column_paths:
            parts = path.replace('.', '__').split('__')
            if len(parts) <= 1:
                continue

            current_model = self.model
            valid_select_chain = []
            is_prefetch = False

            for part in parts[:-1]:
                try:
                    field = current_model._meta.get_field(part)
                    if isinstance(field, (models.ForeignKey, models.OneToOneField)):
                        valid_select_chain.append(part)
                        current_model = field.related_model
                    elif isinstance(field, (models.ManyToOneRel, models.ManyToManyRel, models.ManyToManyField)):
                        is_prefetch = True
                        prefetch_fields.add('__'.join(valid_select_chain + [part]))
                        break
                    else:
                        break
                except Exception:
                    break

            if not is_prefetch and valid_select_chain:
                select_fields.add('__'.join(valid_select_chain))

        return list(select_fields), list(prefetch_fields)

    @staticmethod
    def _safe_alias(label: str) -> str:
        """Convert a human label to a safe Python/SQL alias."""
        alias = label.lower().replace(' ', '_').replace('-', '_')
        alias = ''.join(c for c in alias if c.isalnum() or c == '_')
        if alias and alias[0].isdigit():
            alias = f'agg_{alias}'
        return alias or 'agg_value'


def execute_report(data_source: str, definition: dict, user, runtime_filters=None, export_format='preview'):
    """
    High-level function to execute a report and return structured data.

    Returns:
        dict with keys: rows, columns, row_count, duration_ms, aggregation_values
    """
    engine = ReportQueryEngine(data_source, definition, user, runtime_filters)
    qs, column_paths, is_grouped, duration_ms = engine.build_queryset()

    columns = definition.get('columns', [])

    if is_grouped:
        raw_rows = list(qs)
        grouping = definition.get('grouping', {})
        group_fields = grouping.get('fields', [])
        aggregations = grouping.get('aggregations', [])

        effective_columns = []

        # 1. Build column definitions for group fields
        for gf in group_fields:
            col_match = next((c for c in columns if c.get('path') == gf or c.get('path') == gf.replace('__', '.')), None)
            label = col_match.get('label') if col_match else gf.replace('__', ' ').replace('.', ' ').title()
            effective_columns.append({
                'path': gf,
                'label': label,
                'type': 'text',
                'alignment': 'left'
            })

        # 2. Build column definitions for group summary aggregations
        for agg in aggregations:
            agg_path = agg.get('path', '').replace('.', '__')
            agg_func = agg.get('function', 'count').lower()
            agg_label = agg.get('label', f"{agg_func.upper()} of {agg_path}")
            agg_alias = ReportQueryEngine._safe_alias(agg_label)

            effective_columns.append({
                'path': agg_alias,
                'label': agg_label,
                'type': 'number',
                'alignment': 'right'
            })

        # 3. Transform row dicts to normalize key accesses (dunder, dot, alias, agg_path)
        rows = []
        for r in raw_rows:
            row_dict = dict(r)
            # Normalize group field keys
            for gf in group_fields:
                dunder_path = gf.replace('.', '__')
                dot_path = gf.replace('__', '.')
                val = r.get(dunder_path) if dunder_path in r else r.get(dot_path)
                row_dict[dunder_path] = val
                row_dict[dot_path] = val

            # Normalize aggregation keys
            for agg in aggregations:
                agg_path = agg.get('path', '')
                agg_dunder = agg_path.replace('.', '__')
                agg_dot = agg_path.replace('__', '.')
                agg_func = agg.get('function', 'count').lower()
                agg_label = agg.get('label', f"{agg_func.upper()} of {agg_path}")
                agg_alias = ReportQueryEngine._safe_alias(agg_label)

                agg_val = r.get(agg_alias)
                if isinstance(agg_val, Decimal):
                    agg_val = float(agg_val)

                row_dict[agg_alias] = agg_val
                row_dict[agg_label] = agg_val
                row_dict[agg_dunder] = agg_val
                row_dict[agg_dot] = agg_val

            rows.append(row_dict)

        columns = effective_columns
    else:
        rows = _extract_rows(qs, columns)

    # Compute grand total aggregations
    aggregation_values = {}
    aggregations = definition.get('aggregations', [])
    if aggregations and not is_grouped:
        for agg in aggregations:
            alias = ReportQueryEngine._safe_alias(agg.get('label', ''))
            agg_func = agg.get('function', 'count')
            agg_path = agg.get('path', '').replace('.', '__')
            try:
                agg_class = AGG_MAP.get(agg_func)
                if agg_class:
                    security_qs = engine.model.objects.all()
                    security_qs = engine._apply_security(security_qs)
                    security_qs = engine._apply_filters(security_qs, definition.get('filters'))
                    result = security_qs.aggregate(**{alias: agg_class(agg_path)})
                    aggregation_values[alias] = result.get(alias)
            except Exception:
                aggregation_values[alias] = None

    # Check for Period Comparison mode
    comp_config = definition.get('comparison') or (runtime_filters.get('comparison') if runtime_filters else None)
    is_comp_enabled = bool(comp_config and comp_config.get('enabled'))

    cond_a, cond_b, label_a, label_b = [], [], "Period A", "Period B"
    if is_comp_enabled:
        cond_a, cond_b, label_a, label_b = _get_comparison_filter_bounds(comp_config)

        # Build dynamic comparative data table
        grouping = definition.get('grouping', {})
        group_fields = grouping.get('fields', [])
        if not group_fields:
            for col in columns:
                p = col.get('path', '')
                if any(kw in p.lower() for kw in ('store', 'location', 'department', 'nature', 'worker', 'user', 'role', 'type')):
                    group_fields = [p]
                    break
            if not group_fields and columns:
                group_fields = [columns[0].get('path', '')]

        if group_fields:
            group_field = group_fields[0]
            group_field_dunder = group_field.replace('.', '__')

            aggregations_cfg = grouping.get('aggregations', [])
            if aggregations_cfg:
                agg_target = aggregations_cfg[0]
                agg_path = agg_target.get('path', '').replace('.', '__')
                agg_func = agg_target.get('function', 'count').lower()
                agg_label = agg_target.get('label', f"{agg_func.upper()} of {agg_path}")
            else:
                col_paths = [c.get('path', '') for c in columns]
                amount_col = next((cp for cp in col_paths if any(kw in cp.lower() for kw in ('amount', 'cost', 'total', 'hours', 'labour'))), None)
                if amount_col:
                    agg_path = amount_col.replace('.', '__')
                    agg_func = 'sum'
                    agg_label = f"Total {amount_col.replace('__', ' ').replace('.', ' ').title()}"
                else:
                    agg_path = ''
                    agg_func = 'count'
                    agg_label = "Total Count"

            agg_class = AGG_MAP.get(agg_func, Count)

            sec_qs = engine.model.objects.all()
            sec_qs = engine._apply_security(sec_qs)
            sec_qs = engine._apply_filters(sec_qs, definition.get('filters'))

            qs_a = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_a})
            qs_b = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_b})

            if not agg_path or agg_path == 'pk':
                dict_a = {str(item[group_field_dunder] or 'Unknown'): float(item['val']) if isinstance(item['val'], Decimal) else (item['val'] or 0)
                          for item in qs_a.values(group_field_dunder).annotate(val=agg_class()).order_by()}
                dict_b = {str(item[group_field_dunder] or 'Unknown'): float(item['val']) if isinstance(item['val'], Decimal) else (item['val'] or 0)
                          for item in qs_b.values(group_field_dunder).annotate(val=agg_class()).order_by()}
            else:
                dict_a = {str(item[group_field_dunder] or 'Unknown'): float(item['val']) if isinstance(item['val'], Decimal) else (item['val'] or 0)
                          for item in qs_a.values(group_field_dunder).annotate(val=agg_class(agg_path)).order_by()}
                dict_b = {str(item[group_field_dunder] or 'Unknown'): float(item['val']) if isinstance(item['val'], Decimal) else (item['val'] or 0)
                          for item in qs_b.values(group_field_dunder).annotate(val=agg_class(agg_path)).order_by()}

            all_keys = list(dict.fromkeys(list(dict_a.keys()) + list(dict_b.keys())))

            col_group_label = next((c.get('label') for c in columns if c.get('path') == group_field), group_field.replace('__', ' ').replace('.', ' ').title())

            comp_columns = [
                {'path': group_field_dunder, 'label': col_group_label, 'type': 'text', 'alignment': 'left'},
                {'path': 'val_b', 'label': f"{label_b} ({agg_label})", 'type': 'number', 'alignment': 'right', 'format': '.2f' if agg_func == 'sum' else None},
                {'path': 'val_a', 'label': f"{label_a} ({agg_label})", 'type': 'number', 'alignment': 'right', 'format': '.2f' if agg_func == 'sum' else None},
                {'path': 'diff', 'label': 'Difference (Variance)', 'type': 'number', 'alignment': 'right', 'format': '.2f' if agg_func == 'sum' else None},
                {'path': 'growth', 'label': 'Growth (%)', 'type': 'text', 'alignment': 'right'},
            ]

            comp_rows = []
            for key in all_keys:
                vb = dict_b.get(key, 0)
                va = dict_a.get(key, 0)
                diff = round(va - vb, 2)
                growth_pct = round(((va - vb) / vb * 100), 1) if vb != 0 else (100.0 if va > 0 else 0.0)
                growth_str = f"{growth_pct:+.1f}%" if growth_pct != 0 else "0.0%"

                comp_rows.append({
                    group_field_dunder: str(key),
                    'val_b': vb,
                    'val_a': va,
                    'diff': diff,
                    'growth': growth_str,
                })

            rows = comp_rows
            columns = comp_columns
            is_grouped = True

    # Compute KPI Cards
    kpi_cards = []
    for kpi in definition.get('kpi_cards', []):
        func_name = kpi.get('function', 'count').lower()
        path = kpi.get('path', '').replace('.', '__')
        label = kpi.get('label', f"{func_name.upper()} of {path}")
        color = kpi.get('color', 'blue')

        try:
            agg_class = AGG_MAP.get(func_name)
            if agg_class and path:
                sec_qs = engine.model.objects.all()
                sec_qs = engine._apply_security(sec_qs)
                sec_qs = engine._apply_filters(sec_qs, definition.get('filters'))

                if is_comp_enabled:
                    # Period A
                    qs_a = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_a})
                    val_a_raw = qs_a.aggregate(kpi_val=agg_class(path))['kpi_val']
                    val_a = float(val_a_raw) if isinstance(val_a_raw, Decimal) else (val_a_raw or 0)

                    # Period B
                    qs_b = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_b})
                    val_b_raw = qs_b.aggregate(kpi_val=agg_class(path))['kpi_val']
                    val_b = float(val_b_raw) if isinstance(val_b_raw, Decimal) else (val_b_raw or 0)

                    delta = round(val_a - val_b, 2)
                    delta_pct = round(((val_a - val_b) / (val_b if val_b != 0 else 1)) * 100, 1) if val_b != 0 else (100.0 if val_a > 0 else 0.0)

                    kpi_cards.append({
                        'label': label,
                        'value': val_a,
                        'previous_value': val_b,
                        'delta': delta,
                        'delta_pct': delta_pct,
                        'is_positive': delta >= 0,
                        'label_a': label_a,
                        'label_b': label_b,
                        'color': color,
                        'is_comparison': True,
                    })
                else:
                    val = sec_qs.aggregate(kpi_val=agg_class(path))['kpi_val']
                    val_formatted = float(val) if isinstance(val, Decimal) else (val or 0)
                    kpi_cards.append({
                        'label': label,
                        'value': val_formatted,
                        'color': color,
                    })
            else:
                val_formatted = len(rows)
                kpi_cards.append({
                    'label': label,
                    'value': val_formatted,
                    'color': color,
                })
        except Exception:
            val_formatted = len(rows)
            kpi_cards.append({
                'label': label,
                'value': val_formatted,
                'color': color,
            })

    # Generate Charts
    generated_charts = []
    theme_key = definition.get('theme', 'corporate_blue')
    for chart_cfg in definition.get('charts', []):
        c_type = chart_cfg.get('type', 'bar')
        c_title = chart_cfg.get('title', 'Chart')
        group_by = chart_cfg.get('group_by', '').replace('.', '__')
        agg_func = chart_cfg.get('aggregate_func', 'count').lower()
        agg_field = chart_cfg.get('aggregate_field', '').replace('.', '__') or group_by

        if not group_by:
            continue

        try:
            sec_qs = engine.model.objects.all()
            sec_qs = engine._apply_security(sec_qs)
            sec_qs = engine._apply_filters(sec_qs, definition.get('filters'))

            agg_class = AGG_MAP.get(agg_func, Count)

            if is_comp_enabled:
                qs_a = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_a})
                qs_b = engine._apply_filters(sec_qs, {'logic': 'AND', 'conditions': cond_b})

                chart_qs_a = {item[group_by] or 'Unknown': (float(item['chart_val']) if isinstance(item['chart_val'], Decimal) else (item['chart_val'] or 0))
                              for item in qs_a.values(group_by).annotate(chart_val=agg_class(agg_field))}
                chart_qs_b = {item[group_by] or 'Unknown': (float(item['chart_val']) if isinstance(item['chart_val'], Decimal) else (item['chart_val'] or 0))
                              for item in qs_b.values(group_by).annotate(chart_val=agg_class(agg_field))}

                all_keys = list(dict.fromkeys(list(chart_qs_a.keys()) + list(chart_qs_b.keys())))[:10]
                values_a = [chart_qs_a.get(k, 0) for k in all_keys]
                values_b = [chart_qs_b.get(k, 0) for k in all_keys]

                from .chart_engine import generate_comparison_chart_image
                img_data = generate_comparison_chart_image(
                    c_type, f"{c_title} ({label_a} vs {label_b})",
                    all_keys, values_a, values_b,
                    label_a=label_a, label_b=label_b, theme=theme_key
                )

                if img_data:
                    generated_charts.append({
                        'title': f"{c_title} ({label_a} vs {label_b})",
                        'type': c_type,
                        'image': img_data,
                        'is_comparison': True,
                    })
            else:
                chart_qs = sec_qs.values(group_by).annotate(chart_val=agg_class(agg_field)).order_by('-chart_val')[:10]

                labels = [str(item[group_by] or 'Unknown') for item in chart_qs]
                values = [
                    float(item['chart_val']) if isinstance(item['chart_val'], Decimal)
                    else (item['chart_val'] if item['chart_val'] is not None else 0)
                    for item in chart_qs
                ]

                from .chart_engine import generate_chart_image
                img_data = generate_chart_image(c_type, c_title, labels, values, theme=theme_key)

                if img_data:
                    generated_charts.append({
                        'title': c_title,
                        'type': c_type,
                        'image': img_data,
                        'data': [{'label': l, 'value': v} for l, v in zip(labels, values)],
                    })
        except Exception:
            pass

    return {
        'rows': rows,
        'columns': [
            {
                'path': c.get('path', ''),
                'label': c.get('label', c.get('path', '')),
                'type': c.get('type', 'text'),
                'width': c.get('width'),
                'alignment': c.get('alignment', 'left'),
                'format': c.get('format'),
            }
            for c in columns
        ],
        'row_count': len(rows),
        'duration_ms': duration_ms,
        'aggregation_values': aggregation_values,
        'kpi_cards': kpi_cards,
        'charts': generated_charts,
        'is_grouped': is_grouped,
    }


def _extract_rows(qs, columns: list[dict]) -> list[dict]:
    """Extract row dicts from a queryset based on column paths."""
    column_paths = [c['path'] for c in columns]
    rows = []

    for obj in qs:
        row = {}
        for col in columns:
            path = col['path']
            value = _resolve_path(obj, path)
            # Serialize special types
            if isinstance(value, Decimal):
                value = float(value)
            elif hasattr(value, 'isoformat'):
                value = value.isoformat()
            elif value is not None and not isinstance(value, (str, int, float, bool)):
                value = str(value)
            row[path] = value
        rows.append(row)

    return rows


def _resolve_path(obj, path: str):
    """
    Navigate dotted/dunder path on a model instance.
    Handles forward FKs, OneToOne, and reverse One-to-Many relations cleanly.
    """
    parts = path.replace('.', '__').split('__')
    return _resolve_parts(obj, parts)


def _resolve_parts(current, parts: list[str]):
    if not parts:
        return current

    if current is None:
        return None

    # If current is a Manager / QuerySet / List (reverse relation)
    if hasattr(current, 'all') and callable(getattr(current, 'all')):
        items = list(current.all())
        resolved = [_resolve_parts(item, parts) for item in items]
        flattened = [str(x) for x in resolved if x is not None and str(x).strip()]
        return ', '.join(dict.fromkeys(flattened))

    if isinstance(current, (list, tuple)):
        resolved = [_resolve_parts(item, parts) for item in current]
        flattened = [str(x) for x in resolved if x is not None and str(x).strip()]
        return ', '.join(dict.fromkeys(flattened))

    part = parts[0]
    remaining = parts[1:]

    try:
        val = getattr(current, part, None)
    except Exception:
        return None

    if callable(val) and not isinstance(val, type) and not hasattr(val, 'all'):
        try:
            val = val()
        except Exception:
            return None

    return _resolve_parts(val, remaining)


def _get_comparison_filter_bounds(comp_config: dict):
    """
    Compute date filter conditions for Period A and Period B based on comparison config.
    Returns (cond_a, cond_b, label_a, label_b)
    """
    comp_type = comp_config.get('type', 'previous_month')
    date_field = comp_config.get('date_field', 'created_date').replace('.', '__')
    if date_field and not any(kw in date_field.lower() for kw in ('date', 'time', 'created', 'updated', 'at', 'on')):
        date_field = 'work_date' if 'worklog' in date_field or 'work' in date_field else 'created_date'

    from django.utils import timezone
    import datetime

    today = timezone.now().date()

    if comp_type == 'previous_month':
        # Period A: Current Month
        first_a = today.replace(day=1)
        # Period B: Previous Month
        last_month = first_a - datetime.timedelta(days=1)
        first_b = last_month.replace(day=1)

        cond_a = [
            {'path': date_field, 'operator': 'gte', 'value': first_a.isoformat()},
            {'path': date_field, 'operator': 'lte', 'value': today.isoformat()}
        ]
        cond_b = [
            {'path': date_field, 'operator': 'gte', 'value': first_b.isoformat()},
            {'path': date_field, 'operator': 'lte', 'value': last_month.isoformat()}
        ]
        label_a = f"Current Month ({first_a.strftime('%b %Y')})"
        label_b = f"Previous Month ({first_b.strftime('%b %Y')})"

    elif comp_type == 'previous_year':
        first_a = today.replace(month=1, day=1)
        first_b = first_a.replace(year=first_a.year - 1)
        last_b = today.replace(year=today.year - 1)

        cond_a = [
            {'path': date_field, 'operator': 'gte', 'value': first_a.isoformat()},
            {'path': date_field, 'operator': 'lte', 'value': today.isoformat()}
        ]
        cond_b = [
            {'path': date_field, 'operator': 'gte', 'value': first_b.isoformat()},
            {'path': date_field, 'operator': 'lte', 'value': last_b.isoformat()}
        ]
        label_a = f"Current Year ({today.year})"
        label_b = f"Previous Year ({today.year - 1})"

    else:
        # Custom Period A & B
        range_a = comp_config.get('custom_period_a', [])
        range_b = comp_config.get('custom_period_b', [])

        if isinstance(range_a, str) and ',' in range_a:
            range_a = [v.strip() for v in range_a.split(',')]
        if isinstance(range_b, str) and ',' in range_b:
            range_b = [v.strip() for v in range_b.split(',')]

        cond_a = []
        cond_b = []
        if range_a:
            if isinstance(range_a, (list, tuple)):
                if len(range_a) > 0 and range_a[0]:
                    cond_a.append({'path': date_field, 'operator': 'gte', 'value': str(range_a[0])})
                if len(range_a) > 1 and range_a[1]:
                    cond_a.append({'path': date_field, 'operator': 'lte', 'value': str(range_a[1])})

        if range_b:
            if isinstance(range_b, (list, tuple)):
                if len(range_b) > 0 and range_b[0]:
                    cond_b.append({'path': date_field, 'operator': 'gte', 'value': str(range_b[0])})
                if len(range_b) > 1 and range_b[1]:
                    cond_b.append({'path': date_field, 'operator': 'lte', 'value': str(range_b[1])})

        str_a = f"{range_a[0]} to {range_a[1]}" if (range_a and len(range_a) > 1 and range_a[0] and range_a[1]) else (range_a[0] if (range_a and range_a[0]) else 'Custom Period A')
        str_b = f"{range_b[0]} to {range_b[1]}" if (range_b and len(range_b) > 1 and range_b[0] and range_b[1]) else (range_b[0] if (range_b and range_b[0]) else 'Custom Period B')

        label_a = f"Period A ({str_a})"
        label_b = f"Period B ({str_b})"

    return cond_a, cond_b, label_a, label_b
