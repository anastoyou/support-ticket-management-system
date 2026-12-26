import type { ExpenseItem } from './types';

export interface ExpensePrintFilter {
  label: string;
  value: string;
}

function esc(str: unknown): string {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function fmtDate(dateStr?: string | null): string {
  if (!dateStr) return '';
  const [y, m, d] = String(dateStr).split('T')[0].split('-');
  return y && m && d ? `${d}-${m}-${y}` : String(dateStr);
}

function fmtKd(n: number): string {
  return n.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

function statusOf(exp: ExpenseItem): string {
  if (exp.is_draft) return 'Awaiting EMR approval';
  if (exp.is_paid) return 'Paid';
  return exp.status_display || (exp.approved ? 'Approved' : 'Pending Approval');
}

function personOf(exp: ExpenseItem): { name: string; empNo: string } {
  const w = exp.worker_detail;
  return { name: w?.full_name || w?.username || '', empNo: w?.employee_no || '' };
}

export function buildExpensesPrintHtml(expenses: ExpenseItem[], filters: ExpensePrintFilter[]): string {
  const total = expenses.reduce((sum, e) => sum + (parseFloat(e.amount) || 0), 0);
  const creditCount = expenses.filter(e => e.is_credit).length;
  const now = new Date();
  const printedOn = now.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
  const printedAt = now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

  const billType = filters.find(f => f.label === 'Bill Type')?.value;
  const period = filters.find(f => f.label === 'Date' || f.label.startsWith('Ticket '))?.value;
  const title = billType === 'Credit Bills (Office)' ? 'Credit Bills Report'
    : billType === 'Worker Expenses' ? 'Worker Expenses Report'
      : 'Expenses Report';
  const subtitle = period ? `Period: ${period}` : 'All dates';
  const logoSrc = `${window.location.origin}/document_logo.png`;

  const filterRows = filters.length
    ? filters.map(f => `<span class="chip"><b>${esc(f.label)}:</b> ${esc(f.value)}</span>`).join('')
    : '<span class="chip">No filters applied</span>';

  const rows = expenses.map((exp, i) => {
    const t = exp.ticket_details;
    const location = exp.responsible_store?.store_name || t?.store_name || '';
    const category = exp.expense_type_detail?.expense_name || exp.expense_type?.expense_name || '';
    const person = personOf(exp);
    const bill = exp.is_credit
      ? `Credit${exp.vendor_detail?.vendor_name ? `<div class="sub">${esc(exp.vendor_detail.vendor_name)}</div>` : ''}`
      : 'Worker';
    return `<tr>
      <td class="c">${i + 1}</td>
      <td class="nowrap">${esc(fmtDate(exp.expense_date))}</td>
      <td>${esc(person.name)}${person.empNo ? `<div class="sub">${esc(person.empNo)}</div>` : ''}</td>
      <td>${t ? esc(t.work_order_no) : ''}<div class="sub">${esc(location)}</div></td>
      <td>${esc(category)}</td>
      <td>${bill}</td>
      <td class="remarks">${esc(exp.remarks)}</td>
      <td>${esc(statusOf(exp))}</td>
      <td class="num nowrap">${fmtKd(parseFloat(exp.amount) || 0)}</td>
    </tr>`;
  }).join('');

  return `<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>
  @page { size: A4 portrait; margin: 10mm 8mm; }
  * { box-sizing: border-box; }
  body { font-family: 'Segoe UI', Arial, sans-serif; color: #111827; font-size: 8.5px; margin: 0; }
  .report-header { position: relative; display: flex; justify-content: space-between; align-items: flex-end;
    min-height: 58px; border-bottom: 1.5px solid #111827; padding-bottom: 6px; margin-bottom: 8px; }
  .report-header-logo { position: absolute; left: 50%; bottom: 4px; transform: translateX(-50%); }
  .report-header-logo img { max-height: 48px; max-width: 150px; object-fit: contain; }
  .org { font-size: 9px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: #b41f24; }
  .report-title { font-size: 16px; font-weight: 800; margin: 2px 0 1px; }
  .report-subtitle { font-size: 9.5px; color: #4b5563; margin: 0; }
  .meta { text-align: right; font-size: 9px; color: #4b5563; line-height: 1.5; }
  .meta b { color: #111827; }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 6px; }
  .chip { border: 1px solid #d1d5db; border-radius: 3px; padding: 1px 5px; background: #f9fafb; font-size: 8px; }
  .summary { display: flex; border: 1px solid #d1d5db; border-radius: 3px; margin-bottom: 8px; }
  .summary div { flex: 1; padding: 4px 8px; border-right: 1px solid #d1d5db; }
  .summary div:last-child { border-right: none; text-align: right; }
  .summary span { display: block; font-size: 7.5px; color: #6b7280; text-transform: uppercase; letter-spacing: .05em; }
  .summary b { font-size: 11px; }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  thead { display: table-header-group; }
  th { background: #f3f4f6; text-align: left; font-weight: 700; border: 1px solid #d1d5db; }
  th, td { padding: 3px 4px; vertical-align: top; overflow-wrap: anywhere; }
  td { border: 1px solid #e5e7eb; }
  tr { page-break-inside: avoid; }
  .c { text-align: center; }
  .num { text-align: right; }
  .nowrap { white-space: nowrap; }
  .sub { color: #6b7280; font-size: 7.5px; }
  .remarks { white-space: pre-wrap; }
  tfoot td { font-weight: 800; font-size: 9.5px; background: #f3f4f6; border: 1px solid #d1d5db; }
  .empty { text-align: center; padding: 24px; color: #6b7280; }
</style></head>
<body>
  <div class="report-header">
    <div>
      <div class="org">Grand Hyper &middot; Finance</div>
      <h1 class="report-title">${esc(title)}</h1>
      <p class="report-subtitle">${esc(subtitle)}</p>
    </div>
    <div class="report-header-logo"><img src="${logoSrc}" onerror="this.style.display='none'" alt="Grand Hyper" /></div>
    <div class="meta">
      <div>Printed on <b>${esc(printedOn)}</b> at <b>${esc(printedAt)}</b></div>
      <div>Records: <b>${expenses.length}</b></div>
    </div>
  </div>
  <div class="chips">${filterRows}</div>
  <div class="summary">
    <div><span>Records</span><b>${expenses.length}</b></div>
    <div><span>Worker expenses</span><b>${expenses.length - creditCount}</b></div>
    <div><span>Credit bills</span><b>${creditCount}</b></div>
    <div><span>Total amount</span><b>KD ${fmtKd(total)}</b></div>
  </div>
  <table>
    <colgroup>
      <col style="width:4%"><col style="width:9%"><col style="width:14%"><col style="width:14%"><col style="width:11%">
      <col style="width:10%"><col style="width:17%"><col style="width:10%"><col style="width:11%">
    </colgroup>
    <thead><tr>
      <th class="c">#</th><th>Date</th><th>Worker</th><th>Ticket / Location</th><th>Category</th>
      <th>Bill Type</th><th>Remarks</th><th>Status</th><th class="num">Amount (KD)</th>
    </tr></thead>
    <tbody>${rows || '<tr><td colspan="9" class="empty">No expenses match these filters.</td></tr>'}</tbody>
    <tfoot><tr><td colspan="8" class="num">Grand Total</td><td class="num nowrap">${fmtKd(total)}</td></tr></tfoot>
  </table>
</body></html>`;
}

export function printHtmlDocument(html: string): void {
  const iframe = document.createElement('iframe');
  Object.assign(iframe.style, { position: 'fixed', left: '-10000px', top: '0', width: '794px', height: '1123px', border: 'none' });
  document.body.appendChild(iframe);
  const win = iframe.contentWindow;
  if (!win) {
    iframe.remove();
    return;
  }
  win.document.open();
  win.document.write(html);
  win.document.close();

  const images = Array.from(win.document.images).filter(img => !img.complete);
  const imagesReady = Promise.all(images.map(img => new Promise(res => { img.onload = img.onerror = res; })));
  const timeout = new Promise(res => setTimeout(res, 2000));
  Promise.race([imagesReady, timeout]).then(() => {
    win.focus();
    win.print();
    setTimeout(() => iframe.remove(), 1000);
  });
}
