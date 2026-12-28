import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSelector } from 'react-redux';
import {
  AlertTriangle, ArrowLeftRight, Check, CheckCircle2, ChevronDown, Inbox, Loader2, Pencil, RefreshCw, RotateCcw, User, X, XCircle,
} from 'lucide-react';
import type { RootState } from '../../store';
import { SearchableSelect } from '@/components/SearchableSelect';
import { useTransferRequestCount } from '@/hooks/useTransferRequestCount';
import { usePermission } from '@/hooks/usePermission';
import {
  API_URL, STATUS_CHIP, extractError, formatDate, notifyTransferRequestsUpdated,
  effectiveAccess, newSideOf, oldSideOf, toBrief, BTN_DESTRUCTIVE, BTN_PRIMARY, BTN_SECONDARY, MOBILE_INPUT_TEXT,
} from './transferTypes';
import type { StoreOption, TransferRequest, TransferStatus } from './transferTypes';
import {
  AssignmentCompare, ChangeSummary, RequestCardSkeleton, StoreMultiSelect,
} from './TransferComponents';

type Filter = TransferStatus | 'ALL';
const FILTERS: { key: Filter; label: string }[] = [
  { key: 'PENDING', label: 'Pending' },
  { key: 'APPROVED', label: 'Approved' },
  { key: 'REJECTED', label: 'Rejected' },
  { key: 'CANCELLED', label: 'Cancelled' },
  { key: 'ALL', label: 'All' },
];

const statusLabel = (s: TransferStatus) => s.charAt(0) + s.slice(1).toLowerCase();

/* ---------- One request card ---------- */

const RequestCard: React.FC<{
  request: TransferRequest;
  stores: StoreOption[];
  headers: Record<string, string>;
  onDone: (message: string) => void;
}> = ({ request: r, stores, headers, onDone }) => {
  const isPending = r.status === 'PENDING';
  const originalStore = r.requested_store?.store_id ?? '';
  const originalAccess = useMemo(() => r.requested_accessible_stores.map((s) => s.store_id), [r]);

  const [editing, setEditing] = useState(false);
  const [store, setStore] = useState(originalStore);
  const [access, setAccess] = useState<string[]>(originalAccess);
  const [remarks, setRemarks] = useState('');
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null);
  const [error, setError] = useState('');
  const [showCompare, setShowCompare] = useState(false);
  const [showRemarks, setShowRemarks] = useState(false);

  const storeById = useMemo(() => new Map(stores.map((s) => [s.store_id, s])), [stores]);

  const resetEdits = () => {
    setStore(originalStore);
    setAccess(originalAccess);
    setEditing(false);
  };

  const edited = editing && (
    store !== originalStore ||
    access.length !== originalAccess.length ||
    access.some((id) => !originalAccess.includes(id)));

  // New side reflects the admin's edits live.
  const newSide = useMemo(() => {
    if (!editing) return newSideOf(r);
    const target = store ? storeById.get(store) : undefined;
    const targetBrief = target ? toBrief(target) : r.current_store;
    const accessBriefs = access.map((id) => storeById.get(id)).filter(Boolean).map((s) => toBrief(s!));
    return { store: targetBrief, access: effectiveAccess(targetBrief, accessBriefs) };
  }, [editing, r, store, access, storeById]);

  const targetManager = useMemo(() => {
    if (!editing) return r.requested_store_current_manager;
    const m = store ? storeById.get(store)?.manager : null;
    return m && m.user_id !== r.requester.user_id ? m : null;
  }, [editing, r, store, storeById]);

  const storeOptions = useMemo(() => [
    { value: '', label: 'Keep current store' },
    ...stores.map((s) => ({
      value: s.store_id,
      label: `${s.store_name}${s.manager && s.manager.user_id !== r.requester.user_id ? ` — ${s.manager.full_name}` : ''}`,
    })),
  ], [stores, r.requester.user_id]);

  const decide = async (kind: 'approve' | 'reject') => {
    setError('');
    if (kind === 'approve' && editing && !store && access.length === 0) {
      setError('Select a store or at least one store to access.');
      return;
    }
    setBusy(kind);
    try {
      const body: Record<string, unknown> = { admin_remarks: remarks.trim() || null };
      if (kind === 'approve' && edited) {
        body.requested_store = store || null;
        body.requested_accessible_stores = access;
      }
      const res = await fetch(`${API_URL}/stores/transfer-requests/${r.request_id}/${kind}/`, {
        method: 'POST', headers, body: JSON.stringify(body),
      });
      if (!res.ok) {
        setError(await extractError(res, `Failed to ${kind} request.`));
        return;
      }
      notifyTransferRequestsUpdated();
      onDone(`Request #${r.request_id} from ${r.requester.full_name} ${kind === 'approve' ? 'approved' : 'rejected'}.`);
    } catch {
      setError('Network error. Please try again.');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="p-2.5 sm:p-4 rounded border border-outline-variant bg-surface-container flex flex-col gap-2.5 sm:gap-3">
      {/* Who + when */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-full border border-outline-variant bg-surface-container-low flex items-center justify-center shrink-0">
            <User className="w-4 h-4 text-on-surface-variant" />
          </div>
          <div className="min-w-0">
            <div className="text-sm sm:text-xs font-semibold text-on-surface truncate">{r.requester.full_name}</div>
            <div className="text-[11px] text-on-surface-variant truncate">
              {r.requester.employee_no ? `${r.requester.employee_no} · ` : ''}{formatDate(r.created_at)}
            </div>
          </div>
        </div>
        <span className={`px-2 py-0.5 rounded text-xs font-medium shrink-0 ${STATUS_CHIP[r.status]}`}>{statusLabel(r.status)}</span>
      </div>

      {/* Phones: plain summary, Old/New on demand */}
      <div className="sm:hidden flex flex-col gap-1.5">
        <ChangeSummary oldSide={oldSideOf(r)} newSide={newSide} />
        <button type="button" onClick={() => setShowCompare((v) => !v)}
          className="self-start flex items-center gap-1 text-xs font-medium text-primary py-1 cursor-pointer">
          <ChevronDown className={`w-3.5 h-3.5 transition-transform ${showCompare ? 'rotate-180' : ''}`} />
          {showCompare ? 'Hide Old / New' : 'Show Old / New'}
        </button>
        {showCompare && <AssignmentCompare oldSide={oldSideOf(r)} newSide={newSide} oldLabel="Old" newLabel="New" />}
      </div>

      {/* Tablet & desktop: Old and New side by side */}
      <div className="hidden sm:block">
        <AssignmentCompare oldSide={oldSideOf(r)} newSide={newSide} oldLabel="Old" newLabel={editing ? 'New (edited)' : 'New'} />
      </div>

      {targetManager && (
        <p className="flex items-start gap-1.5 text-xs text-on-tertiary-fixed-variant">
          <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
          <span>
            {targetManager.full_name} manages {newSide.store?.store_name} now.
            {isPending ? ' Approving will remove them from it.' : ''}
          </span>
        </p>
      )}

      {r.reason && (
        <p className="text-xs text-on-surface-variant wrap-break-word"><span className="font-medium text-on-surface">Reason:</span> {r.reason}</p>
      )}
      {(r.modified_by_admin || edited) && (
        <p className="text-[11px] text-on-secondary-container">{edited ? 'You changed the selections.' : 'Selections were changed by the admin.'}</p>
      )}
      {!isPending && (
        <p className="text-[11px] text-on-surface-variant wrap-break-word">
          {statusLabel(r.status)}{r.reviewed_by ? ` by ${r.reviewed_by.full_name}` : ''} · {formatDate(r.reviewed_at)}
          {r.admin_remarks && <> — <span className="text-on-surface">{r.admin_remarks}</span></>}
        </p>
      )}

      {/* Change selections */}
      {isPending && editing && (
        <div className="flex flex-col lg:grid lg:grid-cols-2 gap-2.5 sm:gap-3 p-2 sm:p-3 rounded border border-primary/40 bg-surface-container-low">
          <div className="min-w-0">
            <label className="block text-xs font-semibold text-on-surface mb-1.5">Store to manage</label>
            <SearchableSelect value={store} onChange={(id) => {
              setStore(id);
              if (id && !access.includes(id)) setAccess((prev) => [...prev, id]);
            }} options={storeOptions} placeholder="Select a store" />
          </div>
          <div className="min-w-0">
            <label className="block text-xs font-semibold text-on-surface mb-1.5">Store access ({access.length})</label>
            <StoreMultiSelect stores={stores} value={access} onChange={setAccess} lockedId={store || null} />
          </div>
          <button type="button" onClick={resetEdits} disabled={!!busy} className={`${BTN_SECONDARY} lg:col-span-2 lg:justify-self-start`}>
            <RotateCcw className="w-4 h-4 shrink-0" /><span>Undo changes</span>
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 p-2 rounded bg-error-container text-on-error-container text-xs">
          <XCircle className="w-4 h-4 shrink-0" /> <span>{error}</span>
        </div>
      )}

      {/* Actions */}
      {isPending && (
        <div className="flex flex-col gap-2 border-t border-outline-variant pt-2.5 sm:pt-3">
          {showRemarks ? (
            <input
              type="text"
              value={remarks}
              onChange={(e) => setRemarks(e.target.value)}
              placeholder="Remark for the manager (optional)"
              maxLength={500}
              autoFocus
              className={`w-full bg-surface-container border border-outline text-on-surface ${MOBILE_INPUT_TEXT} rounded px-3 py-2 focus:outline-none focus:border-primary`}
            />
          ) : (
            <button type="button" onClick={() => setShowRemarks(true)}
              className="self-start text-xs font-medium text-primary py-1 cursor-pointer">+ Add remark</button>
          )}
          <div className="grid grid-cols-2 sm:flex sm:justify-end gap-2">
            <button type="button" onClick={() => decide('approve')} disabled={!!busy}
              className={`${BTN_PRIMARY} col-span-2 py-3 sm:py-2 text-sm sm:text-xs sm:order-3`}>
              {busy === 'approve' ? <Loader2 className="w-4 h-4 animate-spin shrink-0" /> : <Check className="w-4 h-4 shrink-0" />}
              <span>{edited ? 'Approve with changes' : 'Approve'}</span>
            </button>
            {!editing && (
              <button type="button" onClick={() => setEditing(true)} disabled={!!busy} className={`${BTN_SECONDARY} sm:order-1`}>
                <Pencil className="w-4 h-4 shrink-0" /><span>Change</span>
              </button>
            )}
            <button type="button" onClick={() => decide('reject')} disabled={!!busy}
              className={`${BTN_DESTRUCTIVE} sm:order-2 ${editing ? 'col-span-2' : ''}`}>
              {busy === 'reject' ? <Loader2 className="w-4 h-4 animate-spin shrink-0" /> : <X className="w-4 h-4 shrink-0" />}
              <span>Reject</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

/* ---------- Page ---------- */

export const TransferRequestsView: React.FC = () => {
  const token = useSelector((state: RootState) => state.auth.token);
  const { hasPermission } = usePermission();
  const canApprove = hasPermission('stores.can_approve_store_transfer');
  const pendingCount = useTransferRequestCount(canApprove);

  const [filter, setFilter] = useState<Filter>('PENDING');
  const [requests, setRequests] = useState<TransferRequest[]>([]);
  const [stores, setStores] = useState<StoreOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const headers = useMemo(() => ({
    Authorization: `Token ${token}`,
    'Content-Type': 'application/json',
  }), [token]);

  const loadRequests = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const qs = filter === 'ALL' ? '' : `?status=${filter}`;
      const res = await fetch(`${API_URL}/stores/transfer-requests/${qs}`, { headers });
      if (!res.ok) {
        setError(await extractError(res, 'Failed to load transfer requests.'));
        return;
      }
      const data = await res.json();
      setRequests(Array.isArray(data) ? data : data.results || []);
    } catch {
      setError('Failed to load transfer requests.');
    } finally {
      setLoading(false);
    }
  }, [filter, headers]);

  useEffect(() => { loadRequests(); }, [loadRequests]);

  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API_URL}/stores/store/?all=true`, { headers });
        if (res.ok) {
          const data = await res.json();
          const list: StoreOption[] = Array.isArray(data) ? data : data.results || [];
          setStores(list.filter((s) => s.active !== false));
        }
      } catch {
        // edit pickers stay empty
      }
    })();
  }, [headers]);

  // New requests arriving elsewhere: refresh the pending list.
  useEffect(() => {
    const onNotification = (e: Event) => {
      if ((e as CustomEvent).detail?.notification_type === 'store_transfer_request' && filter === 'PENDING') loadRequests();
    };
    window.addEventListener('notification-received', onNotification);
    return () => window.removeEventListener('notification-received', onNotification);
  }, [filter, loadRequests]);

  const handleDone = (message: string) => {
    setSuccess(message);
    loadRequests();
    // Store managers changed; refresh the picker data too.
    fetch(`${API_URL}/stores/store/?all=true`, { headers })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => data && setStores((Array.isArray(data) ? data : data.results || []).filter((s: StoreOption) => s.active !== false)))
      .catch(() => undefined);
  };

  if (!canApprove) {
    return (
      <div className="sm:p-2 lg:p-4">
        <div className="p-6 sm:p-8 text-center rounded border border-outline-variant bg-surface-container">
          <XCircle className="w-8 h-8 mx-auto text-on-surface-variant mb-2" />
          <h2 className="text-sm font-semibold text-on-surface">Not allowed</h2>
          <p className="text-xs text-on-surface-variant">You do not have permission to review store transfer requests.</p>
        </div>
      </div>
    );
  }
  return (
    <div className="sm:p-2 lg:p-4 flex flex-col gap-3 sm:gap-5 max-w-5xl w-full mx-auto">
      <div className="flex justify-between items-start gap-3 border-b border-outline-variant pb-2 sm:pb-4">
        <div className="min-w-0">
          <h1 className="text-lg sm:text-xl font-semibold tracking-tight text-on-surface flex items-center gap-2">
            <ArrowLeftRight className="w-5 h-5 text-primary shrink-0" /> Transfer Requests
          </h1>
          <p className="hidden sm:block text-xs text-on-surface-variant mt-0.5">Review store managers' requests. Edit the selections before approving if needed.</p>
        </div>
        <button type="button" onClick={loadRequests} disabled={loading} aria-label="Refresh" className={`${BTN_SECONDARY} shrink-0`}>
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} /><span className="hidden sm:inline">Refresh</span>
        </button>
      </div>

      {/* Status filter: swipeable on phones */}
      <div className="-mx-2.5 px-2.5 sm:mx-0 sm:px-0 flex items-center gap-0.5 sm:gap-1 border-b border-outline-variant overflow-x-auto scrollbar-thin">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={() => { setFilter(f.key); setSuccess(''); }}
            className={`flex items-center gap-1.5 px-2.5 sm:px-3 py-2.5 sm:py-2 text-xs font-medium border-b-2 -mb-px whitespace-nowrap shrink-0 cursor-pointer transition-colors ${filter === f.key
              ? 'border-primary text-primary'
              : 'border-transparent text-on-surface-variant hover:text-on-surface'}`}
          >
            {f.label}
            {f.key === 'PENDING' && pendingCount > 0 && (
              <span className="min-w-4.5 h-4.5 px-1 rounded bg-error text-on-error text-[10px] font-semibold flex items-center justify-center">{pendingCount}</span>
            )}
          </button>
        ))}
      </div>

      {success && (
        <div className="flex items-start gap-2 p-2.5 sm:p-3 rounded bg-primary-fixed text-on-primary-fixed-variant text-xs">
          <CheckCircle2 className="w-4 h-4 shrink-0" /> <span>{success}</span>
        </div>
      )}
      {error && (
        <div className="flex items-start gap-2 p-2.5 sm:p-3 rounded bg-error-container text-on-error-container text-xs">
          <XCircle className="w-4 h-4 shrink-0" /> <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="flex flex-col gap-2 sm:gap-4">
          <RequestCardSkeleton />
          <RequestCardSkeleton />
        </div>
      ) : requests.length === 0 ? (
        <div className="p-6 sm:p-8 text-center rounded border border-outline-variant bg-surface-container">
          <Inbox className="w-8 h-8 mx-auto text-on-surface-variant mb-2" />
          <h2 className="text-sm font-semibold text-on-surface">No {filter === 'ALL' ? '' : statusLabel(filter as TransferStatus).toLowerCase()} requests</h2>
          <p className="text-xs text-on-surface-variant">Self transfer requests from store managers will appear here.</p>
        </div>
      ) : (
        <div className="flex flex-col gap-2 sm:gap-4">
          {requests.map((r) => (
            <RequestCard key={r.request_id} request={r} stores={stores} headers={headers} onDone={handleDone} />
          ))}
        </div>
      )}
    </div>
  );
};

export default TransferRequestsView;