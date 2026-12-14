from django.db import migrations


DEFAULT_EXPENSE_TYPE_ERP_MAPPINGS = {
    'travel fair': (
        'TRAVELLING EXPENSES',
        'TRAVELLING EXPENSES',
        '4313001 - Travelling Expenses - KGPAM',
    ),
    'bus fare': (
        'TRAVELLING EXPENSES',
        'TRAVELLING EXPENSES',
        '4313001 - Travelling Expenses - KGPAM',
    ),
    'taxi fare': (
        'TRAVELLING EXPENSES',
        'TRAVELLING EXPENSES',
        '4313001 - Travelling Expenses - KGPAM',
    ),
    'material transportation': (
        'TRANSPORTATION',
        'TRANSPORTATION',
        '4313002 - Transportation Charges - KGPAM',
    ),
    'refreshment': (
        'STAFF FOOD & REFRESHMENT',
        'STAFF FOOD & REFRESHMENT',
        '4301008 - Staff Food & Refreshments - KGPAM',
    ),
    'refreshment.': (
        'STAFF FOOD & REFRESHMENT',
        'STAFF FOOD & REFRESHMENT',
        '4301008 - Staff Food & Refreshments - KGPAM',
    ),
    'material': (
        'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
        'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
        '4306002 - Repairs And Maintenance - Leasehold Building/ Improvements - KGPAM',
    ),
    'material price': (
        'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
        'MAINTENANCE  LEASEHOLD BUILDING/ IMPROVEMENTS',
        '4306002 - Repairs And Maintenance - Leasehold Building/ Improvements - KGPAM',
    ),
    'outside labour cost': (
        'OUTSIDE STAFF WAGES',
        'OUTSIDE STAFF WAGES',
        '',
    ),
    'other': (
        'OTHER MISCELLANEOUS EXPENSES',
        'OTHER MISCELLANEOUS EXPENSES',
        '4317004 - Other Miscellaneous Expenses - KGPAM',
    ),
}


def populate_erp_mappings(apps, schema_editor):
    ExpenseType = apps.get_model('finance', 'ExpenseType')
    for et in ExpenseType.objects.all():
        key = (et.expense_name or '').strip().lower()
        mapping = DEFAULT_EXPENSE_TYPE_ERP_MAPPINGS.get(key)
        if not mapping:
            continue
        item_code, item_name, expense_account = mapping
        updated = False
        if not et.erp_item_code:
            et.erp_item_code = item_code
            updated = True
        if not et.erp_item_name:
            et.erp_item_name = item_name
            updated = True
        if not et.erp_expense_account and expense_account:
            et.erp_expense_account = expense_account
            updated = True
        if updated:
            et.save(update_fields=['erp_item_code', 'erp_item_name', 'erp_expense_account'])


def reverse_erp_mappings(apps, schema_editor):
    ExpenseType = apps.get_model('finance', 'ExpenseType')
    ExpenseType.objects.update(erp_item_code='', erp_item_name='', erp_expense_account='')


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0048_expensetype_erp_expense_account_and_more'),
    ]

    operations = [
        migrations.RunPython(populate_erp_mappings, reverse_erp_mappings),
    ]
