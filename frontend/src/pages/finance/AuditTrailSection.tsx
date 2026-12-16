import React, { useEffect, useMemo, useState } from 'react';
import {
  ShieldCheck, ShieldAlert, Search, Download, ChevronDown, ChevronRight,
  X, Activity, CheckCircle2, Wallet, RotateCcw, Users, ArrowUpDown, Filter,
} from 'lucide-react';
import type { AuditEventItem } from './types';
import { Pagination } from './Pagination';

/* ------------------------------------------------------------------ */
/* Action metadata                                                     */
/* ------------------------------------------------------------------ */

type Category =
  | 'Creation'
  | 'Submission'
  | 'Approval'
  | 'Rework / Rejection'
  | 'Payment'
  | 'Modification'
  | 'Credit'
  | 'Deletion / Reversal';

type Risk = 'high' | 'medium' | 'normal';

interface ActionMeta {
  label: string;
  category: Category;
  risk: Risk;
}

const ACTION_META: Record<string, ActionMeta> = {
  // Creation / submission
  BUNDLE_CREATED: { label: 'Bundle Created', category: 'Creation', risk: 'normal' },
  LEDGER_CREATED: { label: 'Ledger Created', category: 'Creation', risk: 'normal' },
  BUNDLE_SUBMITTED: { label: 'Bundle Submitted', category: 'Submission', risk: 'normal' },
  LEDGER_SUBMITTED: { label: 'Ledger Submitted', category: 'Submission', risk: 'normal' },
  EXPENSE_SUBMITTED_FOR_APPROVAL: { label: 'Expense Submitted', category: 'Submission', risk: 'normal' },
  EXPENSE_RESUBMITTED_AFTER_EDIT: { label: 'Resubmitted After Edit', category: 'Submission', risk: 'normal' },
  WORKFLOW_STARTED: { label: 'Workflow Started', category: 'Submission', risk: 'normal' },

  // Approval
  APPROVED_STEP: { label: 'Step Approved', category: 'Approval', risk: 'normal' },
  APPROVED_FINAL: { label: 'Final Approval', category: 'Approval', risk: 'normal' },
  AUTO_APPROVED: { label: 'Auto-Approved', category: 'Approval', risk: 'medium' },
  MANUALLY_APPROVED: { label: 'Manual Approval (Override)', category: 'Approval', risk: 'medium' },

  // Rework / rejection
  REWORK_REQUESTED: { label: 'Rework Requested', category: 'Rework / Rejection', risk: 'normal' },
  EXPENSE_REWORK_EDIT: { label: 'Moved to Rework on Edit', category: 'Rework / Rejection', risk: 'medium' },
  MANUALLY_REWORK: { label: 'Manual Rework (Override)', category: 'Rework / Rejection', risk: 'high' },
  MANUALLY_REJECTED: { label: 'Manual Rejection (Override)', category: 'Rework / Rejection', risk: 'high' },
  REJECTED: { label: 'Rejected', category: 'Rework / Rejection', risk: 'medium' },

  // Payment
  PAYMENT_PROCESSED: { label: 'Payment Processed', category: 'Payment', risk: 'normal' },
  GROUP_PAID: { label: 'Ledger Group Paid', category: 'Payment', risk: 'normal' },
  PAYMENT_OTP_CREATED: { label: 'Payment OTP Issued', category: 'Payment', risk: 'normal' },

  // Modification
  BUNDLE_UPDATED: { label: 'Bundle Updated', category: 'Modification', risk: 'normal' },
  EXPENSE_REMOVED_FROM_BUNDLE: { label: 'Expense Removed from Bundle', category: 'Modification', risk: 'medium' },
  BUNDLE_REMOVED_FROM_GROUP: { label: 'Bundle Removed from Group', category: 'Modification', risk: 'medium' },

  // Credit
  EXPENSE_MARKED_CREDIT: { label: 'Marked as Credit', category: 'Credit', risk: 'medium' },
  EXPENSE_UNMARKED_CREDIT: { label: 'Credit Removed', category: 'Credit', risk: 'medium' },

  // Deletion / reversal
  BUNDLE_DELETED: { label: 'Bundle Deleted', category: 'Deletion / Reversal', risk: 'high' },
  GROUP_DELETED: { label: 'Ledger Group Deleted', category: 'Deletion / Reversal', risk: 'high' },
  PAYMENT_REVERTED: { label: 'Payment Reverted', category: 'Deletion / Reversal', risk: 'high' },
};

const CATEGORIES: Category[] = [
  'Creation', 'Submission', 'Approval', 'Rework / Rejection',
  'Payment', 'Modification', 'Credit', 'Deletion / Reversal',
];

const CATEGORY_STYLE: Record<Category, string> = {
  'Creation': 'bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/30',
  'Submission': 'bg-indigo-500/10 text-indigo-700 dark:text-indigo-300 border-indigo-500/30',
  'Approval': 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/30',
  'Rework / Rejection': 'bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/30',
  'Payment': 'bg-teal-500/10 text-teal-700 dark:text-teal-300 border-teal-500/30',
  'Modification': 'bg-slate-500/10 text-slate-700 dark:text-slate-300 border-slate-500/30',
  'Credit': 'bg-violet-500/10 text-violet-700 dark:text-violet-300 border-violet-500/30',
  'Deletion / Reversal': 'bg-red-500/10 text-red-700 dark:text-red-300 border-red-500/30',
};

const ENTITY_LABEL: Record<string, string> = {
  Expense: 'Expense',
  WorkerClaim: 'Bundle',
  Ledger: 'Ledger',
  LedgerGroup: 'Ledger Group',
};

const humanize = (s: string) =>
  s.toLowerCase().replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

const getActionMeta = (action: string): ActionMeta =>
  ACTION_META[action] || { label: humanize(action), category: 'Modification', risk: 'normal' };

const entityRef = (evt: AuditEventItem) =>
  `${ENTITY_LABEL[evt.entity_name] || evt.entity_name} #${evt.entity_id}`;

/* ------------------------------------------------------------------ */
/* Risk evaluation                                                     */
/* ------------------------------------------------------------------ */

interface RiskInfo {
  level: Risk;
  reasons: string[];
}

const evaluateRisk = (evt: AuditEventItem): RiskInfo => {
  const meta = getActionMeta(evt.action);
  const p = (evt.payload && typeof evt.payload === 'object') ? evt.payload : {};
  const reasons: string[] = [];
  let level: Risk = meta.risk;

  if (meta.risk === 'high') reasons.push(`${meta.label} is a sensitive action`);
  if (meta.risk === 'medium') reasons.push(`${meta.label} bypasses or alters the normal flow`);

  const source = String(p.source || '');
  if (/shell|script|admin|manual/i.test(source)) {
    level = 'high';
    reasons.push(`Performed outside the app (source: ${source})`);
  }
  if (!evt.actor_username) {
    if (level === 'normal') level = 'medium';
    reasons.push('No user recorded (system / unknown actor)');
  }
  if (!evt.ip_address && evt.actor_username) {
    if (level === 'normal') level = 'medium';
    reasons.push('No IP address captured');
  }
  if (p.previous_status === 'Paid') {
    level = 'high';
    reasons.push('Status changed after record was Paid');
  }
  if (p.is_alternate_collector === true) {
    if (level === 'normal') level = 'medium';
    reasons.push('Cash collected by an alternate person (not the worker)');
  }
  if (p.has_receipt === false) {
    if (level === 'normal') level = 'medium';
    reasons.push('Payment recorded without a receipt');
  }
  return { level, reasons };
};

/* ------------------------------------------------------------------ */
/* Payload formatting                                                  */
/* ------------------------------------------------------------------ */

const FIELD_LABELS: Record<string, string> = {
  total_amount: 'Total Amount',
  amount: 'Amount',
  amount_paid: 'Amount Paid',
  has_receipt: 'Receipt Attached',
  collected_by_name: 'Collected By',
  collected_by_id: 'Collected By (ID)',
  reverted_amount: 'Reverted Amount',
  step_id: 'Approval Step',
  next_step_id: 'Next Step',
  step_name: 'Step Name',
  workflow_id: 'Workflow ID',
  comments: 'Comments',
  reason: 'Reason',
  remarks: 'Remarks',
  payment_id: 'Payment ID',
  payment_method: 'Payment Method',
  reference: 'Reference',
  recipient_name: 'Recipient',
  previous_status: 'Previous Status',
  new_status: 'New Status',
  new_bundle_status: 'New Bundle Status',
  status: 'Status',
  expense_ids: 'Expenses',
  bundle_ids: 'Bundles',
  expense_id: 'Expense ID',
  bundle_id: 'Bundle ID',
  batch_id: 'Batch ID',
  batch_name: 'Batch',
  ledger_group_id: 'Ledger Group ID',
  group_name: 'Group Name',
  trigger: 'Trigger',
  collector_name: 'Collector',
  collector_id: 'Collector ID',
  cash_office_name: 'Cash Office',
  cash_office_id: 'Cash Office ID',
  otp_id: 'OTP ID',
  expires_at: 'OTP Expires At',
  expiry_minutes: 'OTP Validity (min)',
  is_alternate_collector: 'Alternate Collector',
  is_credit: 'Credit Expense',
  is_credit_bundle: 'Credit Bundle',
  credit_assigned_to_name: 'Credit Assigned To',
  credit_assigned_to_id: 'Credit Assigned To ID',
  previous_credit_assigned_to_id: 'Previous Credit Holder ID',
  original_worker_id: 'Original Worker ID',
  ledgers_count: 'Ledgers',
  bundles_count: 'Bundles',
  expenses_count: 'Expenses',
  reverted_expenses_count: 'Expenses Reverted',
  reverted_payment_ids: 'Reverted Payments',
  reverted_ledger_ids: 'Reverted Ledgers',
  reverted_group_ids: 'Reverted Groups',
  affected_batches: 'Affected Batches',
  last_bundle_id: 'Last Bundle ID',
  previous_approved_by_id: 'Previously Approved By (ID)',
  updated_pending_instance_ids: 'Updated Pending Instances',
  source: 'Source',
};

const AMOUNT_KEYS = new Set(['total_amount', 'amount', 'amount_paid', 'reverted_amount']);
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

const formatKD = (v: unknown) => {
  const n = parseFloat(String(v));
  return Number.isFinite(n) ? `KD ${n.toFixed(3)}` : String(v);
};

const formatValue = (key: string, value: unknown, evt: AuditEventItem): string => {
  if (value === null || value === undefined || value === '') return '—';
  if (key === 'step_id' && evt.step_names?.step_id) return `${evt.step_names.step_id} (#${value})`;
  if (key === 'next_step_id' && evt.step_names?.next_step_id) return `${evt.step_names.next_step_id} (#${value})`;
  if (AMOUNT_KEYS.has(key)) return formatKD(value);
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) return value.length ? value.join(', ') : 'None';
  if (typeof value === 'string' && ISO_DATE_RE.test(value)) {
    const d = new Date(value);
    if (!isNaN(d.getTime())) return d.toLocaleString();
  }
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

/** One-line, human-readable description of what happened. */
const buildSummary = (evt: AuditEventItem): string => {
  const p = (evt.payload && typeof evt.payload === 'object') ? evt.payload : {};
  const parts: string[] = [];

  const amount = p.amount_paid ?? p.total_amount ?? p.amount ?? p.reverted_amount;
  if (amount !== undefined && amount !== null) parts.push(formatKD(amount));

  if (p.previous_status && p.new_status) parts.push(`${p.previous_status} → ${p.new_status}`);
  else if (p.new_bundle_status) parts.push(`Bundle now ${p.new_bundle_status}`);

  const stepName = p.step_name || evt.step_names?.step_id;
  if (stepName) {
    const next = evt.step_names?.next_step_id;
    parts.push(next ? `${stepName} → ${next}` : `Step: ${stepName}`);
  }

  if (p.payment_method) parts.push(p.payment_method);
  if (p.recipient_name) parts.push(`to ${p.recipient_name}`);
  if (p.collector_name) parts.push(`collector ${p.collector_name}${p.cash_office_name ? ` @ ${p.cash_office_name}` : ''}`);
  if (p.collected_by_name && p.collected_by_name !== p.recipient_name) parts.push(`collected by ${p.collected_by_name}`);
  if (p.has_receipt === true) parts.push('receipt ✓');
  if (p.credit_assigned_to_name) parts.push(`credit → ${p.credit_assigned_to_name}`);
  if (p.group_name) parts.push(`group "${p.group_name}"`);
  if (p.batch_name) parts.push(p.batch_name);
  if (Array.isArray(p.expense_ids) && p.expense_ids.length) parts.push(`${p.expense_ids.length} expense(s)`);
  if (Array.isArray(p.bundle_ids) && p.bundle_ids.length) parts.push(`${p.bundle_ids.length} bundle(s)`);
  if (p.expense_id) parts.push(`Expense #${p.expense_id}`);
  if (p.bundle_id) parts.push(`Bundle #${p.bundle_id}`);
  if (p.payment_id) parts.push(`Payment #${p.payment_id}`);
  if (p.trigger) parts.push(humanize(String(p.trigger)));

  const note = p.reason || p.comments || p.remarks;
  if (note) parts.push(`“${note}”`);

  return parts.join(' · ');
};

/* ------------------------------------------------------------------ */
/* CSV export                                                          */
/* ------------------------------------------------------------------ */

const csvCell = (v: unknown) => {
  const s = v === null || v === undefined ? '' : String(v);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export const downloadCsv = (filename: string, header: string[], rows: unknown[][]) => {
  const body = [header, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n');
  const blob = new Blob(['﻿' + body], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
};

/* ------------------------------------------------------------------ */
/* Component                                                           */
/* ------------------------------------------------------------------ */

interface EnrichedEvent {
  evt: AuditEventItem;
  meta: ActionMeta;
  risk: RiskInfo;
  summary: string;
  ref: string;
  actorName: string;
  searchText: string;
}

const RiskBadge: React.FC<{ risk: RiskInfo }> = ({ risk }) => {
  if (risk.level === 'normal') return null;
  const high = risk.level === 'high';
  return (
    <span
      title={risk.reasons.join('\n')}
      className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-bold uppercase tracking-wide ${
        high
          ? 'bg-red-500/10 text-red-700 dark:text-red-300 border-red-500/40'
          : 'bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/40'
      }`}
    >
      <ShieldAlert className="w-3 h-3" />
      {high ? 'High' : 'Review'}
    </span>
  );
};

const StatTile: React.FC<{
  icon: React.ElementType; label: string; value: React.ReactNode; sub?: string; tone: string; onClick?: () => void; active?: boolean;
}> = ({ icon: Icon, label, value, sub, tone, onClick, active }) => (
  <button
    type="button"
    onClick={onClick}
    disabled={!onClick}
    className={`text-left p-3 rounded border bg-surface-container transition-colors ${
      active ? 'border-primary ring-1 ring-primary' : 'border-outline-variant'
    } ${onClick ? 'hover:bg-surface-container-high cursor-pointer' : 'cursor-default'}`}
  >
    <div className="flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-on-surface-variant font-semibold">
      <Icon className={`w-3.5 h-3.5 ${tone}`} />
      {label}
    </div>
    <div className="mt-1 text-lg font-extrabold text-on-surface leading-tight">{value}</div>
    {sub && <div className="text-[10px] text-on-surface-variant mt-0.5 truncate">{sub}</div>}
  </button>
);

interface AuditTrailSectionProps {
  auditEvents: AuditEventItem[];
}

export const AuditTrailSection: React.FC<AuditTrailSectionProps> = ({ auditEvents }) => {
  const [search, setSearch] = useState('');
  const [entityFilter, setEntityFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<Category | ''>('');
  const [actionFilter, setActionFilter] = useState('');
  const [actorFilter, setActorFilter] = useState('');
  const [riskOnly, setRiskOnly] = useState<'' | 'flagged' | 'high'>('');
  const [trace, setTrace] = useState<{ entity: string; id: string } | null>(null);
  const [sortAsc, setSortAsc] = useState(false);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [page, setPage] = useState(1);
  const [perPage, setPerPage] = useState(25);

  const enriched = useMemo<EnrichedEvent[]>(() => auditEvents.map((evt) => {
    const meta = getActionMeta(evt.action);
    const summary = buildSummary(evt);
    const actorName = evt.actor_full_name || evt.actor_username || 'System';
    return {
      evt,
      meta,
      risk: evaluateRisk(evt),
      summary,
      ref: entityRef(evt),
      actorName,
      searchText: [
        evt.event_id, evt.entity_name, ENTITY_LABEL[evt.entity_name], evt.entity_id, evt.action, meta.label,
        evt.actor_username, evt.actor_full_name, evt.actor_role, evt.ip_address, summary,
        JSON.stringify(evt.payload ?? {}),
      ].filter(Boolean).join(' ').toLowerCase(),
    };
  }), [auditEvents]);

  const entityOptions = useMemo(() => Array.from(new Set(auditEvents.map((e) => e.entity_name))).sort(), [auditEvents]);
  const actionOptions = useMemo(() => Array.from(new Set(auditEvents.map((e) => e.action))).sort(), [auditEvents]);
  const actorOptions = useMemo(() => {
    const m = new Map<string, string>();
    enriched.forEach((e) => m.set(e.evt.actor_username || '__system__', e.actorName));
    return Array.from(m.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [enriched]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = enriched.filter((e) => {
      if (trace && (e.evt.entity_name !== trace.entity || String(e.evt.entity_id) !== trace.id)) return false;
      if (entityFilter && e.evt.entity_name !== entityFilter) return false;
      if (categoryFilter && e.meta.category !== categoryFilter) return false;
      if (actionFilter && e.evt.action !== actionFilter) return false;
      if (actorFilter && (e.evt.actor_username || '__system__') !== actorFilter) return false;
      if (riskOnly === 'flagged' && e.risk.level === 'normal') return false;
      if (riskOnly === 'high' && e.risk.level !== 'high') return false;
      if (q && !q.split(/\s+/).every((tok) => e.searchText.includes(tok))) return false;
      return true;
    });
    list.sort((a, b) => {
      const d = new Date(a.evt.timestamp).getTime() - new Date(b.evt.timestamp).getTime();
      return sortAsc ? d : -d;
    });
    return list;
  }, [enriched, search, entityFilter, categoryFilter, actionFilter, actorFilter, riskOnly, trace, sortAsc]);

  useEffect(() => { setPage(1); }, [search, entityFilter, categoryFilter, actionFilter, actorFilter, riskOnly, trace, auditEvents.length]);

  const stats = useMemo(() => {
    const s = {
      total: filtered.length,
      approvals: 0,
      payments: 0,
      paidAmount: 0,
      reworks: 0,
      high: 0,
      flagged: 0,
      actors: new Set<string>(),
      entities: new Set<string>(),
    };
    filtered.forEach(({ evt, meta, risk }) => {
      if (meta.category === 'Approval') s.approvals += 1;
      if (meta.category === 'Rework / Rejection') s.reworks += 1;
      // Count each real disbursement once: direct bundle payments + ledger-group payments.
      // (Per-bundle events triggered by a group payment and ledger roll-ups are not double counted.)
      if (evt.action === 'GROUP_PAID' || (evt.action === 'PAYMENT_PROCESSED' && evt.entity_name === 'WorkerClaim' && !evt.payload?.trigger)) {
        s.payments += 1;
        const amt = parseFloat(evt.payload?.amount_paid ?? evt.payload?.total_amount ?? '');
        if (Number.isFinite(amt)) s.paidAmount += amt;
      }
      if (risk.level === 'high') s.high += 1;
      if (risk.level !== 'normal') s.flagged += 1;
      s.actors.add(evt.actor_username || 'System');
      s.entities.add(`${evt.entity_name}:${evt.entity_id}`);
    });
    return s;
  }, [filtered]);

  const paginated = useMemo(() => filtered.slice((page - 1) * perPage, page * perPage), [filtered, page, perPage]);

  const toggleExpand = (id: number) => setExpanded((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const activeFilterCount = [search, entityFilter, categoryFilter, actionFilter, actorFilter, riskOnly, trace].filter(Boolean).length;
  const clearFilters = () => {
    setSearch(''); setEntityFilter(''); setCategoryFilter(''); setActionFilter('');
    setActorFilter(''); setRiskOnly(''); setTrace(null);
  };

  const exportCsv = () => {
    const header = [
      'Event ID', 'Timestamp', 'Entity Type', 'Entity ID', 'Reference', 'Action Code', 'Action', 'Category',
      'Risk Level', 'Risk Reasons', 'Actor Username', 'Actor Name', 'Actor Role', 'IP Address', 'Summary', 'Full Payload (JSON)',
    ];
    const rows = filtered.map(({ evt, meta, risk, summary, ref }) => [
      evt.event_id, new Date(evt.timestamp).toISOString(), evt.entity_name, evt.entity_id, ref, evt.action, meta.label,
      meta.category, risk.level, risk.reasons.join('; '), evt.actor_username || 'System', evt.actor_full_name || '',
      evt.actor_role || '', evt.ip_address || 'Not captured', summary, JSON.stringify(evt.payload ?? {}),
    ]);
    const stamp = new Date().toISOString().slice(0, 10);
    downloadCsv(`finance-audit-trail-${stamp}.csv`, header, rows);
  };

  const selectCls = 'h-8 px-2 rounded border border-outline-variant bg-surface-container text-xs text-on-surface focus:outline-none focus:ring-1 focus:ring-primary';

  const renderDetails = (e: EnrichedEvent) => {
    const p = (e.evt.payload && typeof e.evt.payload === 'object') ? e.evt.payload : {};
    const keys = Object.keys(p);
    return (
      <div className="grid gap-3 md:grid-cols-[1fr_1fr] p-3 bg-surface-container-low border-t border-outline-variant text-[11px]">
        <div className="space-y-2">
          <div className="font-semibold text-on-surface uppercase tracking-wider text-[10px]">Event Record</div>
          <dl className="grid grid-cols-[130px_1fr] gap-x-3 gap-y-1">
            <dt className="text-on-surface-variant">Event ID</dt><dd className="font-mono">#{e.evt.event_id}</dd>
            <dt className="text-on-surface-variant">Recorded At</dt><dd>{new Date(e.evt.timestamp).toLocaleString(undefined, { dateStyle: 'full', timeStyle: 'medium' })}</dd>
            <dt className="text-on-surface-variant">Record</dt><dd>{e.ref} <span className="text-on-surface-variant">({e.evt.entity_name})</span></dd>
            <dt className="text-on-surface-variant">Action Code</dt><dd className="font-mono">{e.evt.action}</dd>
            <dt className="text-on-surface-variant">Performed By</dt>
            <dd>{e.actorName}{e.evt.actor_username && e.evt.actor_full_name ? ` (@${e.evt.actor_username})` : ''}{e.evt.actor_role ? ` · ${e.evt.actor_role}` : ''}</dd>
            <dt className="text-on-surface-variant">IP Address</dt>
            <dd className={e.evt.ip_address ? 'font-mono' : 'italic text-amber-700 dark:text-amber-300'}>{e.evt.ip_address || 'Not captured'}</dd>
          </dl>
          {e.risk.reasons.length > 0 && (
            <div className={`mt-2 p-2 rounded border ${e.risk.level === 'high' ? 'border-red-500/40 bg-red-500/5' : 'border-amber-500/40 bg-amber-500/5'}`}>
              <div className="font-semibold mb-1 flex items-center gap-1"><ShieldAlert className="w-3.5 h-3.5" /> Audit Flags</div>
              <ul className="list-disc pl-4 space-y-0.5">
                {e.risk.reasons.map((r) => <li key={r}>{r}</li>)}
              </ul>
            </div>
          )}
          <button
            type="button"
            onClick={() => setTrace({ entity: e.evt.entity_name, id: String(e.evt.entity_id) })}
            className="mt-1 inline-flex items-center gap-1 px-2 py-1 rounded border border-primary/40 text-primary hover:bg-primary/10 font-semibold cursor-pointer"
          >
            <Activity className="w-3.5 h-3.5" /> View full history of {e.ref}
          </button>
        </div>
        <div className="space-y-2 min-w-0">
          <div className="font-semibold text-on-surface uppercase tracking-wider text-[10px]">Recorded Details</div>
          {keys.length === 0 ? (
            <div className="text-on-surface-variant italic">No additional details recorded.</div>
          ) : (
            <dl className="grid grid-cols-[150px_1fr] gap-x-3 gap-y-1">
              {keys.map((k) => (
                <React.Fragment key={k}>
                  <dt className="text-on-surface-variant">{FIELD_LABELS[k] || humanize(k)}</dt>
                  <dd className={`wrap-break-word ${AMOUNT_KEYS.has(k) ? 'font-semibold' : ''}`}>{formatValue(k, p[k], e.evt)}</dd>
                </React.Fragment>
              ))}
            </dl>
          )}
          <details className="mt-1">
            <summary className="cursor-pointer text-on-surface-variant hover:text-on-surface">Raw payload (JSON)</summary>
            <pre className="mt-1 p-2 rounded bg-surface-container border border-outline-variant overflow-x-auto text-[10px] font-mono">{JSON.stringify(e.evt.payload ?? {}, null, 2)}</pre>
          </details>
        </div>
      </div>
    );
  };

  return (
    <div className="border border-outline-variant rounded overflow-hidden bg-surface-container flex flex-col">
      {/* Header */}
      <div className="p-3 bg-surface-container-low border-b border-outline-variant flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-primary" />
          <span className="text-xs font-semibold text-on-surface">Immutable System Audit Trail</span>
          <span className="text-[10px] text-on-surface-variant">Read-only · {auditEvents.length} events in period</span>
        </div>
        <button
          type="button"
          onClick={exportCsv}
          disabled={filtered.length === 0}
          className="inline-flex items-center gap-1.5 h-8 px-3 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-xs font-semibold text-on-surface disabled:opacity-50 cursor-pointer"
        >
          <Download className="w-3.5 h-3.5" /> Export CSV ({filtered.length})
        </button>
      </div>

      {auditEvents.length === 0 ? (
        <div className="p-8 text-center text-xs text-on-surface-variant">No audit events logged for the selected period.</div>
      ) : (
        <>
          {/* KPI tiles */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 p-3 border-b border-outline-variant">
            <StatTile icon={Activity} label="Events" value={stats.total.toLocaleString()} sub={`${stats.entities.size} records touched`} tone="text-primary" />
            <StatTile icon={CheckCircle2} label="Approvals" value={stats.approvals.toLocaleString()} tone="text-emerald-600"
              onClick={() => setCategoryFilter(categoryFilter === 'Approval' ? '' : 'Approval')} active={categoryFilter === 'Approval'} />
            <StatTile icon={Wallet} label="Settlements" value={stats.payments.toLocaleString()} sub={stats.paidAmount ? formatKD(stats.paidAmount) : undefined} tone="text-teal-600"
              onClick={() => setCategoryFilter(categoryFilter === 'Payment' ? '' : 'Payment')} active={categoryFilter === 'Payment'} />
            <StatTile icon={RotateCcw} label="Rework / Rejected" value={stats.reworks.toLocaleString()} tone="text-amber-600"
              onClick={() => setCategoryFilter(categoryFilter === 'Rework / Rejection' ? '' : 'Rework / Rejection')} active={categoryFilter === 'Rework / Rejection'} />
            <StatTile icon={ShieldAlert} label="Flagged for Review" value={stats.flagged.toLocaleString()} sub={`${stats.high} high risk`} tone="text-red-600"
              onClick={() => setRiskOnly(riskOnly === 'flagged' ? '' : 'flagged')} active={riskOnly === 'flagged'} />
            <StatTile icon={Users} label="Users Involved" value={stats.actors.size.toLocaleString()} tone="text-indigo-600" />
          </div>

          {/* Filters */}
          <div className="p-3 border-b border-outline-variant flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-50">
              <Search className="w-3.5 h-3.5 absolute left-2 top-1/2 -translate-y-1/2 text-on-surface-variant" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search ID, user, amount, comment, step…"
                className="w-full h-8 pl-7 pr-2 rounded border border-outline-variant bg-surface-container text-xs text-on-surface focus:outline-none focus:ring-1 focus:ring-primary"
              />
            </div>
            <select value={entityFilter} onChange={(e) => setEntityFilter(e.target.value)} className={selectCls}>
              <option value="">All records</option>
              {entityOptions.map((en) => <option key={en} value={en}>{ENTITY_LABEL[en] || en}</option>)}
            </select>
            <select value={categoryFilter} onChange={(e) => setCategoryFilter(e.target.value as Category | '')} className={selectCls}>
              <option value="">All categories</option>
              {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select value={actionFilter} onChange={(e) => setActionFilter(e.target.value)} className={selectCls}>
              <option value="">All actions</option>
              {actionOptions.map((a) => <option key={a} value={a}>{getActionMeta(a).label}</option>)}
            </select>
            <select value={actorFilter} onChange={(e) => setActorFilter(e.target.value)} className={selectCls}>
              <option value="">All users</option>
              {actorOptions.map(([k, name]) => <option key={k} value={k}>{name}</option>)}
            </select>
            <select value={riskOnly} onChange={(e) => setRiskOnly(e.target.value as '' | 'flagged' | 'high')} className={selectCls}>
              <option value="">All risk levels</option>
              <option value="flagged">Flagged (review + high)</option>
              <option value="high">High risk only</option>
            </select>
            {activeFilterCount > 0 && (
              <button type="button" onClick={clearFilters} className="inline-flex items-center gap-1 h-8 px-2 rounded text-xs font-semibold text-primary hover:bg-primary/10 cursor-pointer">
                <X className="w-3.5 h-3.5" /> Clear ({activeFilterCount})
              </button>
            )}
          </div>

          {trace && (
            <div className="px-3 py-2 border-b border-outline-variant bg-primary/5 flex items-center justify-between gap-2 text-xs">
              <span className="flex items-center gap-1.5 text-on-surface">
                <Filter className="w-3.5 h-3.5 text-primary" />
                Showing full history of <strong>{ENTITY_LABEL[trace.entity] || trace.entity} #{trace.id}</strong> ({filtered.length} events)
              </span>
              <button type="button" onClick={() => setTrace(null)} className="text-primary font-semibold hover:underline cursor-pointer">Exit history</button>
            </div>
          )}

          {filtered.length === 0 ? (
            <div className="p-8 text-center text-xs text-on-surface-variant">No audit events match the current filters.</div>
          ) : (
            <>
              {/* Desktop table */}
              <div className="hidden md:block overflow-x-auto flex-1">
                <table className="w-full text-xs text-left text-on-surface">
                  <thead className="bg-surface-container-low text-on-surface-variant uppercase text-[10px] tracking-wider border-b border-outline-variant">
                    <tr>
                      <th className="w-8 px-2 py-3" />
                      <th className="px-3 py-3 whitespace-nowrap">
                        <button type="button" onClick={() => setSortAsc((v) => !v)} className="inline-flex items-center gap-1 uppercase cursor-pointer hover:text-on-surface">
                          Timestamp <ArrowUpDown className="w-3 h-3" />
                        </button>
                      </th>
                      <th className="px-3 py-3">Record</th>
                      <th className="px-3 py-3">Action</th>
                      <th className="px-3 py-3">Details</th>
                      <th className="px-3 py-3">Performed By</th>
                      <th className="px-3 py-3">IP</th>
                      <th className="px-3 py-3">Risk</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-outline-variant text-[11px]">
                    {paginated.map((e) => {
                      const isOpen = expanded.has(e.evt.event_id);
                      return (
                        <React.Fragment key={e.evt.event_id}>
                          <tr
                            onClick={() => toggleExpand(e.evt.event_id)}
                            className={`cursor-pointer transition-colors hover:bg-surface-container-high ${
                              e.risk.level === 'high' ? 'bg-red-500/4' : ''
                            } ${isOpen ? 'bg-surface-container-high' : ''}`}
                          >
                            <td className="px-2 py-2.5 text-on-surface-variant">
                              {isOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                            </td>
                            <td className="px-3 py-2.5 whitespace-nowrap text-on-surface-variant">
                              <div className="text-on-surface">{new Date(e.evt.timestamp).toLocaleDateString()}</div>
                              <div className="text-[10px]">{new Date(e.evt.timestamp).toLocaleTimeString()}</div>
                            </td>
                            <td className="px-3 py-2.5 whitespace-nowrap">
                              <button
                                type="button"
                                onClick={(ev) => { ev.stopPropagation(); setTrace({ entity: e.evt.entity_name, id: String(e.evt.entity_id) }); }}
                                title="Show full history of this record"
                                className="font-semibold text-primary hover:underline cursor-pointer"
                              >
                                {e.ref}
                              </button>
                            </td>
                            <td className="px-3 py-2.5">
                              <span className={`inline-block px-1.5 py-0.5 rounded border text-[10px] font-semibold whitespace-nowrap ${CATEGORY_STYLE[e.meta.category]}`}>
                                {e.meta.label}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 text-on-surface-variant max-w-95">
                              <div className="truncate" title={e.summary}>{e.summary || '—'}</div>
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="text-on-surface font-medium whitespace-nowrap">{e.actorName}</div>
                              {e.evt.actor_role && <div className="text-[10px] text-on-surface-variant">{e.evt.actor_role}</div>}
                            </td>
                            <td className="px-3 py-2.5 font-mono text-on-surface-variant whitespace-nowrap">
                              {e.evt.ip_address || <span className="italic font-sans text-on-surface-variant/60">n/a</span>}
                            </td>
                            <td className="px-3 py-2.5"><RiskBadge risk={e.risk} /></td>
                          </tr>
                          {isOpen && (
                            <tr>
                              <td colSpan={8} className="p-0">{renderDetails(e)}</td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Mobile cards */}
              <div className="md:hidden divide-y divide-outline-variant">
                {paginated.map((e) => {
                  const isOpen = expanded.has(e.evt.event_id);
                  return (
                    <div key={`m_${e.evt.event_id}`} className={e.risk.level === 'high' ? 'bg-red-500/4' : ''}>
                      <button type="button" onClick={() => toggleExpand(e.evt.event_id)} className="w-full text-left p-3 space-y-1.5 text-xs cursor-pointer">
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-bold text-primary">{e.ref}</span>
                          <span className="text-[10px] text-on-surface-variant shrink-0">{new Date(e.evt.timestamp).toLocaleString()}</span>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${CATEGORY_STYLE[e.meta.category]}`}>{e.meta.label}</span>
                          <RiskBadge risk={e.risk} />
                        </div>
                        {e.summary && <div className="text-[11px] text-on-surface-variant">{e.summary}</div>}
                        <div className="text-[11px] text-on-surface-variant">By {e.actorName}{e.evt.actor_role ? ` · ${e.evt.actor_role}` : ''}</div>
                      </button>
                      {isOpen && renderDetails(e)}
                    </div>
                  );
                })}
              </div>

              <Pagination
                currentPage={page}
                totalItems={filtered.length}
                itemsPerPage={perPage}
                onPageChange={setPage}
                onItemsPerPageChange={(n) => { setPerPage(n); setPage(1); }}
              />
            </>
          )}
        </>
      )}
    </div>
  );
};
