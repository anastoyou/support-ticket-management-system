import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ERP_TEMPLATE_HEADERS = [
    'Location',
    'Bundle ID',
    'Supplier',
    'Date',
    'Due Date',
    'Cost Center',
    'Currency',
    'items.item_code',
    'items.item_name',
    'items.qty',
    'items.uom',
    'items.expense_account',
    'items.rate',
    'Company',
    'Series',
    'Remarks',
    'Segment',
    'Pattern',
    'Country',
    'Vertical',
    'Brand',
    'Territory',
    'Disable Rounded Total',
    'Supplier Invoice No',
]

ERP_DEFAULTS = {
    'supplier': 'OC001',
    'cost_center': 'Main - KGPAM',
    'currency': 'KWD',
    'qty': 1,
    'uom': 'Unit',
    'company': 'KUWAIT GRAND PROJECT AND MAINTENANCE',
    'series': 'INV/.YY./.abbr./.######',
    'segment': 'Hypermarket',
    'pattern': 'KUW - 2',
    'country': 'Kuwait',
    'vertical': 'Retail',
    'brand': 'GRAND',
    'territory': 'MENA',
    'disable_rounded_total': 1,
    'supplier_invoice_no': '',
}

MATERIAL_ELECTRICAL_MAPPING = (
    'MAINTENANCE  ELECTRICAL FITTINGS',
    'MAINTENANCE  ELECTRICAL FITTINGS',
    '4306006 - Repairs And Maintenance - Electrical Fittings - KGPAM',
)
MATERIAL_AC_MAPPING = (
    'MAINTENANCE  AIR CONDITIONERS',
    'MAINTENANCE  AIR CONDITIONERS',
    '4306007 - Repairs And Maintenance - Air Conditioners - KGPAM',
)
MATERIAL_SHELVING_MAPPING = (
    'MAINTENANCE  SHELVING & EQUIPMENTS',
    'MAINTENANCE  SHELVING & EQUIPMENTS',
    '4306003 - Repairs And Maintenance - Shelving & Equipments - KGPAM',
)
MATERIAL_FURNITURE_MAPPING = (
    'MAINTENANCE  FURNITURE & FIXTURES',
    'MAINTENANCE  FURNITURE & FIXTURES',
    '4306004 - Repairs And Maintenance - Furniture & Fixtures - KGPAM',
)
MATERIAL_BUILDING_MAPPING = (
    'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
    'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
    '4306002 - Repairs And Maintenance - Leasehold Building/ Improvements - KGPAM',
)

TRAVELLING_MAPPING = (
    'TRAVELLING EXPENSES',
    'TRAVELLING EXPENSES',
    '4313001 - Travelling Expenses - KGPAM',
)
TRANSPORTATION_MAPPING = (
    'TRANSPORTATION',
    'TRANSPORTATION',
    '4313002 - Transportation Charges - KGPAM',
)
REFRESHMENT_MAPPING = (
    'STAFF FOOD & REFRESHMENT',
    'STAFF FOOD & REFRESHMENT',
    '4301008 - Staff Food & Refreshments - KGPAM',
)
OTHER_MAPPING = (
    'OTHER MISCELLANEOUS EXPENSES',
    'OTHER MISCELLANEOUS EXPENSES',
    '4317004 - Other Miscellaneous Expenses - KGPAM',
)


# Location / Bundle ID colours. The Worker Statement export in the frontend
# (frontend/src/pages/finance/BundleReportModal.tsx, EXCEL_BUNDLE_PALETTE) uses the
# same values, so a bundle has the same colour in both files: keep them in step.
LOCATION_HEADER_COLOR = 'C00000'
LOCATION_CELL_COLOR = 'FFC000'
BUNDLE_HEADER_COLOR = '7030A0'
BUNDLE_PALETTE = [
    '9BC2E6',  # blue
    'A9D08E',  # green
    'F4B084',  # orange
    'C9A0DC',  # purple
    'FFE699',  # yellow
    '8DD3C7',  # teal
    'F8A5A5',  # red
    'BDD7EE',  # light blue
    'D9D9D9',  # grey
    'FFCCE5',  # pink
]


def bundle_color(bundle_id):
    """Colour of a bundle, fixed by its id (not by its position in the file)."""
    try:
        return BUNDLE_PALETTE[int(bundle_id) % len(BUNDLE_PALETTE)]
    except (TypeError, ValueError):
        return 'FFFFFF'


def _infer_material_mapping(expense):
    """Refine generic Material / Material Price expenses using ticket work nature & remarks."""
    ticket = getattr(expense, 'ticket', None)
    nature_name = ''
    if ticket and getattr(ticket, 'nature', None):
        nature_name = (getattr(ticket.nature, 'nature_name', '') or str(ticket.nature)).lower()
    remarks_text = (expense.remarks or '').lower()
    combined = f'{nature_name} {remarks_text}'

    if any(k in combined for k in (
        'electrical', 'cctv', 'network', 'printer', 'pos ', 'weighing scale',
        'pdt', 'price checker', 'tube light', 'insect killer', 'cable', 'breaker',
        'switch', 'socket', 'wiring', 'light'
    )):
        return MATERIAL_ELECTRICAL_MAPPING

    if any(k in combined for k in ('ac maintenance', 'air conditioner', 'hvac', 'ac work')):
        return MATERIAL_AC_MAPPING

    if any(k in combined for k in (
        'chiller', 'freeze', 'ice machine', 'coldroom', 'cold room',
        'central kitchen', 'water heater', 'shelving', 'equipment',
        'price board', 'escalator', 'travelator'
    )):
        return MATERIAL_SHELVING_MAPPING

    if any(k in combined for k in ('furniture', 'fixture')):
        return MATERIAL_FURNITURE_MAPPING

    return MATERIAL_BUILDING_MAPPING


def resolve_erp_mapping(expense):
    """Return (item_code, item_name, expense_account) for an Expense instance."""
    et = getattr(expense, 'expense_type', None)
    et_name = (et.expense_name or '').strip() if et else ''
    et_lower = et_name.lower()

    configured_code = (getattr(et, 'erp_item_code', '') or '').strip()
    configured_name = (getattr(et, 'erp_item_name', '') or '').strip() or configured_code
    configured_account = (getattr(et, 'erp_expense_account', '') or '').strip()

    if et_lower in ('material', 'material price') and (
        not configured_code or configured_code == MATERIAL_BUILDING_MAPPING[0]
    ):
        return _infer_material_mapping(expense)

    if configured_code:
        return configured_code, configured_name, configured_account

    if any(k in et_lower for k in ('travel', 'bus', 'taxi', 'parking')):
        return TRAVELLING_MAPPING
    if 'transport' in et_lower:
        return TRANSPORTATION_MAPPING
    if 'refreshment' in et_lower or 'food' in et_lower:
        return REFRESHMENT_MAPPING
    if 'labour' in et_lower or 'labor' in et_lower or 'wage' in et_lower:
        return ('OUTSIDE STAFF WAGES', 'OUTSIDE STAFF WAGES', '')
    if 'material' in et_lower:
        return _infer_material_mapping(expense)

    return OTHER_MAPPING


def _get_expense_location(expense):
    store = expense.responsible_store or (expense.ticket.store if expense.ticket else None)
    return (store.store_name or '').strip() if store else ''


def _build_expense_remarks(expense):
    store_name = _get_expense_location(expense)

    base = (expense.remarks or '').strip()
    if not base:
        et_name = expense.expense_type.expense_name if expense.expense_type else 'Expense'
        nature_name = ''
        if expense.ticket and getattr(expense.ticket, 'nature', None):
            nature_name = (getattr(expense.ticket.nature, 'nature_name', '') or str(expense.ticket.nature)).strip()
        base = f'{et_name} - {nature_name}' if nature_name else et_name

    if store_name and store_name.lower() not in base.lower():
        return f'{base} - {store_name}'
    return base


def get_ledger_expenses_queryset(ledger):
    """Return the exact Expense queryset belonging to a Ledger, ordered by Bundle ID asc then Expense ID asc."""
    from .models import Expense
    qs = ledger.expenses.all()
    if not qs.exists() and ledger.bundles.exists():
        qs = Expense.objects.filter(claim__ledgers=ledger).distinct()
    return qs.select_related(
        'expense_type',
        'expense_type__parent',
        'responsible_store',
        'claim',
        'ticket',
        'ticket__store',
        'ticket__nature',
    ).order_by(F('claim_id').asc(nulls_last=True), 'expense_id')


def get_ledger_group_expenses_queryset(ledger_group):
    """Return the exact Expense queryset belonging to a LedgerGroup, ordered by Bundle ID asc then Expense ID asc."""
    from .models import Expense
    qs = Expense.objects.filter(ledgers__ledger_group=ledger_group).distinct()
    if not qs.exists():
        qs = Expense.objects.filter(claim__ledgers__ledger_group=ledger_group).distinct()
    return qs.select_related(
        'expense_type',
        'expense_type__parent',
        'responsible_store',
        'claim',
        'ticket',
        'ticket__store',
        'ticket__nature',
    ).order_by(F('claim_id').asc(nulls_last=True), 'expense_id')


def _build_erp_workbook_from_expenses(expenses):
    """Build an openpyxl Workbook matching IT FILE.xlsx (KGPAM sheet) for an expense iterable."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'KGPAM'

    ws.append(ERP_TEMPLATE_HEADERS)
    header_fill = PatternFill(start_color='1F4E78', end_color='1F4E78', fill_type='solid')
    header_font = Font(bold=True, color='FFFFFF', size=10)
    for col_idx in range(1, len(ERP_TEMPLATE_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')

    # Location column: strong fill + bold text so it stands out
    location_header_fill = PatternFill(start_color=LOCATION_HEADER_COLOR, end_color=LOCATION_HEADER_COLOR, fill_type='solid')
    location_fill = PatternFill(start_color=LOCATION_CELL_COLOR, end_color=LOCATION_CELL_COLOR, fill_type='solid')
    location_font = Font(bold=True, color='000000', size=11)
    ws.cell(row=1, column=1).fill = location_header_fill

    # Bundle ID column: its own header colour, and each bundle gets its own
    # colour so all rows of the same bundle share one shade.
    bundle_header_fill = PatternFill(start_color=BUNDLE_HEADER_COLOR, end_color=BUNDLE_HEADER_COLOR, fill_type='solid')
    ws.cell(row=1, column=2).fill = bundle_header_fill
    bundle_font = Font(bold=True, color='000000', size=11)
    bundle_fills = {}

    for exp in expenses:
        item_code, item_name, expense_account = resolve_erp_mapping(exp)
        exp_date = exp.expense_date
        remarks = _build_expense_remarks(exp)
        amount = float(exp.amount or 0)
        bundle_id = exp.claim_id if exp.claim_id else ''

        row_values = [
            _get_expense_location(exp),
            bundle_id,
            ERP_DEFAULTS['supplier'],
            exp_date,
            exp_date,
            ERP_DEFAULTS['cost_center'],
            ERP_DEFAULTS['currency'],
            item_code,
            item_name,
            ERP_DEFAULTS['qty'],
            ERP_DEFAULTS['uom'],
            expense_account,
            amount,
            ERP_DEFAULTS['company'],
            ERP_DEFAULTS['series'],
            remarks,
            ERP_DEFAULTS['segment'],
            ERP_DEFAULTS['pattern'],
            ERP_DEFAULTS['country'],
            ERP_DEFAULTS['vertical'],
            ERP_DEFAULTS['brand'],
            ERP_DEFAULTS['territory'],
            ERP_DEFAULTS['disable_rounded_total'],
            ERP_DEFAULTS['supplier_invoice_no'],
        ]
        ws.append(row_values)

        row_num = ws.max_row
        loc_cell = ws.cell(row=row_num, column=1)
        loc_cell.fill = location_fill
        loc_cell.font = location_font

        if bundle_id not in bundle_fills:
            color = bundle_color(bundle_id)
            bundle_fills[bundle_id] = PatternFill(start_color=color, end_color=color, fill_type='solid')
        bundle_cell = ws.cell(row=row_num, column=2)
        bundle_cell.fill = bundle_fills[bundle_id]
        bundle_cell.font = bundle_font
        bundle_cell.alignment = Alignment(horizontal='center')

        ws.cell(row=row_num, column=4).number_format = 'dd-mm-yyyy'
        ws.cell(row=row_num, column=5).number_format = 'dd-mm-yyyy'
        ws.cell(row=row_num, column=13).number_format = '0.000'

    ws.freeze_panes = 'A2'

    for col in ws.columns:
        col_letter = col[0].column_letter
        max_len = max((len(str(cell.value or '')) for cell in col), default=10)
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 55)

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def build_ledger_erp_workbook(ledger):
    """Build ERP Excel workbook for a Paid Ledger."""
    return _build_erp_workbook_from_expenses(get_ledger_expenses_queryset(ledger))


def build_ledger_group_erp_workbook(ledger_group):
    """Build ERP Excel workbook for a Paid LedgerGroup."""
    return _build_erp_workbook_from_expenses(get_ledger_group_expenses_queryset(ledger_group))


def build_bundle_erp_workbook(claim):
    """Build ERP Excel workbook for a WorkerClaim bundle."""
    expenses = (
        claim.expenses
        .select_related(
            'expense_type',
            'expense_type__parent',
            'responsible_store',
            'claim',
            'ticket',
            'ticket__store',
            'ticket__nature',
        )
        .order_by('expense_id')
    )
    return _build_erp_workbook_from_expenses(expenses)


def _parse_csv_date(raw_val):
    text = (raw_val or '').strip()
    if not text:
        return None
    for fmt in ('%d-%m-%y', '%d-%m-%Y', '%Y-%m-%d', '%d/%m/%y', '%d/%m/%Y'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _get_col(row, *candidates):
    lowered = {k.strip().lower(): v for k, v in row.items() if k}
    for cand in candidates:
        val = lowered.get(cand.lower())
        if val is not None:
            return val
    return ''


def _remark_similarity(a, b):
    tokens_a = {t for t in (a or '').lower().replace('-', ' ').split() if len(t) > 1}
    tokens_b = {t for t in (b or '').lower().replace('-', ' ').split() if len(t) > 1}
    if not tokens_a or not tokens_b:
        return 0
    return len(tokens_a & tokens_b)


def import_erp_references_csv(uploaded_file, expenses_qs, extra_period_dates=None):
    """
    Validate and import ERP References CSV (ID, Purchase Invoice) against expenses.

    Validations:
    1. Strict row count match against expenses_qs.
    2. Row dates within the ledger/bundle period.
    3. Total CSV amount within 90%-110% of total expense amount.
    """
    raw_bytes = uploaded_file.read()
    try:
        text = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw_bytes.decode('latin-1')

    reader = csv.DictReader(StringIO(text))
    if not reader.fieldnames:
        raise ValidationError('The uploaded CSV file is empty or missing headers.')

    csv_rows = []
    for idx, row in enumerate(reader, start=2):
        if not any((v or '').strip() for v in row.values()):
            continue
        ref_id = (_get_col(row, 'ID', 'id') or '').strip()
        purchase_inv = (_get_col(
            row,
            'Purchase Invoice (purchase_invoice)',
            'Purchase Invoice',
            'purchase_invoice',
        ) or '').strip()
        if not ref_id or not purchase_inv:
            raise ValidationError(
                f'Row {idx}: Missing required "ID" or "Purchase Invoice (purchase_invoice)" value.'
            )

        raw_amt = (_get_col(
            row,
            'Total Amount (total_amount)',
            'Allocated Amount (allocated_amount)',
            'Total Amount',
            'total_amount',
        ) or '').strip()
        try:
            amt = Decimal(raw_amt)
        except (InvalidOperation, ValueError):
            raise ValidationError(f'Row {idx}: Invalid amount "{raw_amt}".')

        raw_date = (_get_col(
            row,
            'Posting Date (posting_date)',
            'Due Date (due_date)',
            'Cheque Date (cheque_date)',
            'Posting Date',
            'Due Date',
        ) or '').strip()
        parsed_date = _parse_csv_date(raw_date)
        if not parsed_date:
            raise ValidationError(
                f'Row {idx}: Invalid or missing date "{raw_date}". Expected dd-mm-yy or dd-mm-yyyy.'
            )

        remarks = (_get_col(row, 'Remarks (remarks)', 'Remarks', 'remarks') or '').strip()
        csv_rows.append({
            'row_num': idx,
            'id': ref_id,
            'purchase_invoice': purchase_inv,
            'amount': amt,
            'date': parsed_date,
            'remarks': remarks,
        })

    expenses = list(expenses_qs)
    if not expenses:
        raise ValidationError('No expenses found for this ledger to match against.')

    # 1. Strict row count match
    if len(csv_rows) != len(expenses):
        raise ValidationError(
            f'Row count mismatch: CSV has {len(csv_rows)} rows, but ledger has {len(expenses)} expenses.'
        )

    # 2. Date within bundle/ledger period
    period_dates = [e.expense_date for e in expenses if e.expense_date]
    for e in expenses:
        if e.claim:
            if e.claim.period_from:
                period_dates.append(e.claim.period_from)
            if e.claim.period_to:
                period_dates.append(e.claim.period_to)
    if extra_period_dates:
        period_dates.extend(d for d in extra_period_dates if d)

    if period_dates:
        min_date = min(period_dates)
        max_date = max(period_dates)
        out_of_range = [
            f'Row {r["row_num"]} ({r["date"].strftime("%d-%m-%Y")})'
            for r in csv_rows
            if r['date'] < min_date or r['date'] > max_date
        ]
        if out_of_range:
            sample = ', '.join(out_of_range[:5])
            raise ValidationError(
                f'Date validation failed: {len(out_of_range)} row(s) fall outside the ledger/bundle period '
                f'({min_date.strftime("%d-%m-%Y")} to {max_date.strftime("%d-%m-%Y")}): {sample}.'
            )

    # 3. Total CSV amount within 90% of total expense amount (90% - 110%)
    csv_total = sum((r['amount'] for r in csv_rows), Decimal('0'))
    expense_total = sum((Decimal(str(e.amount or 0)) for e in expenses), Decimal('0'))
    if expense_total > 0:
        ratio = csv_total / expense_total
        if ratio < Decimal('0.90') or ratio > Decimal('1.10'):
            raise ValidationError(
                f'Amount validation failed: CSV total ({csv_total:.3f}) is not within 90% match of '
                f'ledger total ({expense_total:.3f}) — ratio is {ratio * 100:.1f}%.'
            )

    # Match each CSV row 1-to-1 to an Expense (exact/closest amount + remarks overlap)
    unmatched_expenses = list(expenses)
    for row in csv_rows:
        best_idx = 0
        best_score = None
        for i, exp in enumerate(unmatched_expenses):
            exp_amt = Decimal(str(exp.amount or 0))
            amt_diff = abs(row['amount'] - exp_amt)
            exp_remark = _build_expense_remarks(exp)
            sim = _remark_similarity(row['remarks'], exp_remark)
            score = (amt_diff, -sim)
            if best_score is None or score < best_score:
                best_score = score
                best_idx = i
        matched_exp = unmatched_expenses.pop(best_idx)
        matched_exp.erp_reference_id = row['id']
        matched_exp.erp_purchase_invoice = row['purchase_invoice']

    from .models import Expense
    with transaction.atomic():
        Expense.objects.bulk_update(expenses, ['erp_reference_id', 'erp_purchase_invoice'])

    return {
        'matched_count': len(expenses),
        'csv_total': str(csv_total),
        'expense_total': str(expense_total),
    }
