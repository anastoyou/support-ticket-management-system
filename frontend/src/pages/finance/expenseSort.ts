export type ExpenseSortDirection = 'asc' | 'desc';

export const EXPENSE_SORT_LABELS: Record<string, string> = {
  expense_id: 'Expense ID',
  expense_date: 'Date',
  amount: 'Amount',
  category: 'Category',
  remarks: 'Remarks',
  worker: 'Worker',
  ticket: 'Ticket',
  sub_department: 'Sub-department',
};

function sortValue(exp: any, field: string): string | number {
  switch (field) {
    case 'expense_id':
      return Number(exp.expense_id || 0);
    case 'amount':
      return parseFloat(String(exp.amount || 0));
    case 'expense_date':
      return new Date(exp.expense_date || 0).getTime();
    case 'category':
      return (exp.expense_type_detail?.expense_name || (typeof exp.expense_type === 'object' ? exp.expense_type?.expense_name : '') || '').toLowerCase();
    case 'remarks':
      return (exp.remarks || '').toLowerCase();
    case 'worker': {
      const w = exp.worker_detail || (typeof exp.worker === 'object' ? exp.worker : null);
      return (w?.full_name || w?.username || '').toLowerCase();
    }
    case 'ticket': {
      const t = exp.ticket_details || exp.ticket;
      return (typeof t === 'object' && t ? (t.work_order_no || `${t.ticket_id || ''}`) : `${t || ''}`).toLowerCase();
    }
    case 'sub_department':
      return (exp.ticket_details?.sub_department_name || exp.sub_department_name || (typeof exp.ticket === 'object' && exp.ticket?.nature?.sub_department?.sub_department_name) || '').toLowerCase();
    default:
      return '';
  }
}

// Stable sort, so rows that tie keep the server's order (which breaks ties by newest expense).
export function sortExpenses<T>(list: T[], field: string, direction: ExpenseSortDirection): T[] {
  const copy = [...list];
  if (!field) return copy;
  const dir = direction === 'asc' ? 1 : -1;
  return copy.sort((a, b) => {
    const va = sortValue(a, field);
    const vb = sortValue(b, field);
    if (va < vb) return -dir;
    if (va > vb) return dir;
    return 0;
  });
}

export function describeExpenseSort(field: string, direction: ExpenseSortDirection): string {
  const label = EXPENSE_SORT_LABELS[field] || field;
  const numeric = field === 'expense_date' || field === 'amount' || field === 'expense_id';
  const order = field === 'expense_date'
    ? (direction === 'desc' ? 'newest first' : 'oldest first')
    : numeric
      ? (direction === 'desc' ? 'highest first' : 'lowest first')
      : (direction === 'asc' ? 'A to Z' : 'Z to A');
  return `${label} (${order})`;
}
