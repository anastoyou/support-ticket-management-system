import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import {
  AlertTriangle, ArrowLeftRight, CheckCircle2, ChevronDown, Clock, Loader2, Pencil, Send, Store as StoreIcon, XCircle,
} from 'lucide-react';
import type { RootState } from '../../store';
import { setCredentials } from '../../store/authSlice';
import { Navigate } from 'react-router-dom';
import { SearchableSelect } from '@/components/SearchableSelect';
import { isStoreManagerAccount } from '@/components/Sidebar';
import {
  API_URL, STATUS_CHIP, extractError, formatDate, notifyTransferRequestsUpdated, newSideOf, oldSideOf, toBrief,
  effectiveAccess, BTN_PRIMARY, BTN_SECONDARY, MOBILE_INPUT_TEXT,
} from './transferTypes';
import type { StoreOption, TransferRequest } from './transferTypes';
import { ChangeSummary, SkeletonBlock, StoreMultiSelect } from './TransferComponents';
export const SelfTransferView: React.FC = () => {
  const dispatch = useDispatch();
  const { token, user, accessibleStores } = useSelector((state: RootState) => state.auth);

  const [stores, setStores] = useState<StoreOption[]>([]);
  const [requests, setRequests] = useState<TransferRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [cancellingId, setCancellingId] = useState<number | null>(null);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const currentStoreId = user?.managed_store?.store_id ?? '';
  const currentAccessIds = useMemo(
    () => (accessibleStores || []).map((s) => String(s.store_id)),
    [accessibleStores]);

  const [requestedStore, setRequestedStore] = useState<string>('');
  const [requestedAccess, setRequestedAccess] = useState<string[]>([]);
  const [reason, setReason] = useState('');

  const headers = useMemo(() => ({
    Authorization: `Token ${token}`,
    'Content-Type': 'application/json',
  }), [token]);

  const resetForm = useCallback(() => {
    setRequestedStore(currentStoreId);
    setRequestedAccess(currentAccessIds);
    setReason('');
  }, [currentStoreId, currentAccessIds]);

  useEffect(() => { resetForm(); }, [resetForm]);

  const refreshProfile = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/accounts/profile/`, { headers });
      if (res.ok) {
        const data = await res.json();
        dispatch(setCredentials({
          token: token!, user: data.user, permissions: data.permissions,
          accessibleStores: data.accessible_stores,
        }));
      }
    } catch {
      // non-critical
    }
  }, [dispatch, headers, token]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [storesRes, reqRes] = await Promise.all([
        fetch(`${API_URL}/stores/store/?all=true`, { headers }),
        fetch(`${API_URL}/stores/transfer-requests/?mine=true`, { headers }),
      ]);
      if (storesRes.ok) {
        const data = await storesRes.json();
        const list: StoreOption[] = Array.isArray(data) ? data : data.results || [];
        setStores(list.filter((s) => s.active !== false));
      }
      if (reqRes.ok) {
        const data = await reqRes.json();
        setRequests(Array.isArray(data) ? data : data.results || []);
      }
    } catch {
      setError('Failed to load transfer data.');
    } finally {
      setLoading(false);
    }
  }, [headers]);

  useEffect(() => { load(); }, [load]);

  // A decision on my request changes my assignment: refresh profile + list.
  useEffect(() => {
    const onNotification = (e: Event) => {
      if ((e as CustomEvent).detail?.notification_type === 'store_transfer_decision') {
        refreshProfile();
        load();
      }
    };
    window.addEventListener('notification-received', onNotification);
    return () => window.removeEventListener('notification-received', onNotification);
  }, [load, refreshProfile]);

  const pending = requests.find((r) => r.status === 'PENDING');
  const history = requests.filter((r) => r.status !== 'PENDING');
  const storeById = useMemo(() => new Map(stores.map((s) => [s.store_id, s])), [stores]);

  const storeOptions = useMemo(() => stores.map((s) => ({
    value: s.store_id,
    label: `${s.store_name}${s.manager && s.manager.user_id !== user?.user_id ? ` — ${s.manager.full_name}` : ''}`,
  })), [stores, user?.user_id]);

  const selectedStore = requestedStore ? storeById.get(requestedStore) : undefined;
  const otherManager = selectedStore?.manager && selectedStore.manager.user_id !== user?.user_id
    ? selectedStore.manager : null;

  const handleStoreChange = (id: string) => {
    setRequestedStore(id);
    // The managed store is always accessible: keep it in the list.
    if (id && !requestedAccess.includes(id)) setRequestedAccess((prev) => [...prev, id]);
  };

  const storeChanged = requestedStore !== currentStoreId;
  const accessChanged = useMemo(() => {
    const a = new Set(requestedAccess);
    const b = new Set(currentAccessIds);
    return a.size !== b.size || [...a].some((id) => !b.has(id));
  }, [requestedAccess, currentAccessIds]);
  const hasChanges = storeChanged || accessChanged;

  const previewOld = {
    store: currentStoreId && storeById.get(currentStoreId) ? toBrief(storeById.get(currentStoreId)!) : (user?.managed_store ? { store_id: user.managed_store.store_id, store_name: user.managed_store.store_name } : null),
    access: (accessibleStores || []).map((s) => ({ store_id: String(s.store_id), store_name: s.store_name })),
  };
  const previewNew = {
    store: selectedStore ? toBrief(selectedStore) : previewOld.store,
    access: requestedAccess.map((id) => storeById.get(id)).filter(Boolean).map((s) => toBrief(s!)),
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');
    if (!hasChanges) {
      setError('Change the store or the store access before submitting.');
      return;
    }
    setSubmitting(true);
    try {
      const res = await fetch(`${API_URL}/stores/transfer-requests/`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          requested_store: requestedStore || null,
          requested_accessible_stores: requestedAccess,
          reason: reason.trim() || null,
        }),
      });
      if (!res.ok) {
        setError(await extractError(res, 'Failed to submit transfer request.'));
        return;
      }
      setSuccess('Transfer request submitted. An administrator will review it.');
      notifyTransferRequestsUpdated();
      await load();
    } catch {
      setError('Network error while submitting the request.');
    } finally {
      setSubmitting(false);
    }
  };

  const cancel = async (id: number) => {
    setError('');
    setSuccess('');
    setCancellingId(id);
    try {
      const res = await fetch(`${API_URL}/stores/transfer-requests/${id}/cancel/`, { method: 'POST', headers });
      if (!res.ok) {
        setError(await extractError(res, 'Failed to cancel request.'));
        return;
      }
      setSuccess('Transfer request cancelled.');
      notifyTransferRequestsUpdated();
      resetForm();
      await load();
    } finally {
      setCancellingId(null);
    }
  };

  const canRequest = isStoreManagerAccount(user);

  const [accessOpen, setAccessOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const statusText = (s: string) => s.charAt(0) + s.slice(1).toLowerCase();
  const newPreview = { store: previewNew.store, access: effectiveAccess(previewNew.store, previewNew.access) };

  // Self transfer is for store managers only.
  if (!canRequest) return <Navigate to="/" replace />;

  return (
    <div className="sm:p-2 lg:p-4 flex flex-col gap-3 sm:gap-4 max-w-xl w-full mx-auto">
      {/* Title */}
      <div className="flex items-center gap-2">
        <ArrowLeftRight className="w-5 h-5 text-primary shrink-0" />
        <h1 className="text-lg sm:text-xl font-semibold tracking-tight text-on-surface">Self Transfer</h1>
      </div>

      {error && (
        <div className="flex items-start gap-2 p-2.5 rounded bg-error-container text-on-error-container text-xs">
          <XCircle className="w-4 h-4 shrink-0" /> <span>{error}</span>
        </div>
      )}
      {success && (
        <div className="flex items-start gap-2 p-2.5 rounded bg-primary-fixed text-on-primary-fixed-variant text-xs">
          <CheckCircle2 className="w-4 h-4 shrink-0" /> <span>{success}</span>
        </div>
      )}

      {/* Where I am now */}
      <div className="p-3 rounded border border-outline-variant bg-surface-container flex items-center gap-3">
        <div className="w-9 h-9 rounded bg-primary-fixed text-on-primary-fixed-variant flex items-center justify-center shrink-0">
          <StoreIcon className="w-5 h-5" />
        </div>
        <div className="min-w-0">
          <div className="text-[11px] text-on-surface-variant">Your store now</div>
          <div className="text-sm font-semibold text-on-surface wrap-break-word">{previewOld.store?.store_name ?? 'No store assigned'}</div>
          <div className="text-[11px] text-on-surface-variant">Access to {previewOld.access.length} store{previewOld.access.length === 1 ? '' : 's'}</div>
        </div>
      </div>

      {loading ? (
        <div className="p-3 rounded border border-outline-variant bg-surface-container space-y-3">
          <SkeletonBlock className="h-4 w-40" />
          <SkeletonBlock className="h-10 w-full" />
          <SkeletonBlock className="h-10 w-full" />
          <SkeletonBlock className="h-10 w-full" />
        </div>
      ) : pending ? (
        /* ---- Waiting for approval ---- */
        <section className="p-3 rounded border border-tertiary/40 bg-surface-container flex flex-col gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-full bg-tertiary-fixed text-tertiary flex items-center justify-center shrink-0">
              <Clock className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-on-surface">Request sent</h2>
              <p className="text-[11px] text-on-surface-variant">Waiting for admin approval · {formatDate(pending.created_at)}</p>
            </div>
          </div>
          <ChangeSummary oldSide={oldSideOf(pending)} newSide={newSideOf(pending)} />
          {pending.requested_store_current_manager && (
            <p className="flex items-start gap-1.5 text-xs text-on-tertiary-fixed-variant">
              <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
              <span>{pending.requested_store_current_manager.full_name} manages this store now. They will be removed if approved.</span>
            </p>
          )}
          <button
            type="button"
            onClick={() => cancel(pending.request_id)}
            disabled={cancellingId === pending.request_id}
            className={`${BTN_SECONDARY} w-full`}
          >
            {cancellingId === pending.request_id ? <Loader2 className="w-4 h-4 animate-spin" /> : <XCircle className="w-4 h-4" />}
            <span>Cancel request</span>
          </button>
        </section>
      ) : (
        /* ---- New request ---- */
        <form onSubmit={submit} className="flex flex-col gap-3">
          {/* Step 1 */}
          <section className="p-3 rounded border border-outline-variant bg-surface-container">
            <label className="block text-sm font-semibold text-on-surface mb-0.5">1. Which store do you want?</label>
            <p className="text-[11px] text-on-surface-variant mb-2">Keep your store if you only need access changes.</p>
            <SearchableSelect value={requestedStore} onChange={handleStoreChange} options={storeOptions} placeholder="Select a store" />
            {otherManager && (
              <p className="mt-2 flex items-start gap-1.5 text-xs text-on-tertiary-fixed-variant">
                <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                <span>{otherManager.full_name} manages this store now. They will be removed if approved.</span>
              </p>
            )}
          </section>

          {/* Step 2 */}
          <section className="p-3 rounded border border-outline-variant bg-surface-container">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-sm font-semibold text-on-surface">2. Store access</div>
                <p className="text-[11px] text-on-surface-variant">{requestedAccess.length} store{requestedAccess.length === 1 ? '' : 's'} selected</p>
              </div>
              <button type="button" onClick={() => setAccessOpen((v) => !v)} className={`${BTN_SECONDARY} shrink-0`}>
                {accessOpen ? <ChevronDown className="w-4 h-4 rotate-180" /> : <Pencil className="w-4 h-4" />}
                <span>{accessOpen ? 'Done' : 'Change'}</span>
              </button>
            </div>
            {accessOpen && (
              <div className="mt-2">
                <StoreMultiSelect stores={stores} value={requestedAccess} onChange={setRequestedAccess} lockedId={requestedStore || null} />
              </div>
            )}
          </section>

          {/* Step 3 */}
          <section className="p-3 rounded border border-outline-variant bg-surface-container">
            <label className="block text-sm font-semibold text-on-surface mb-2">
              3. Reason <span className="text-xs font-normal text-on-surface-variant">(optional)</span>
            </label>
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              rows={2}
              maxLength={1000}
              placeholder="Why do you need this change?"
              className={`w-full bg-surface-container border border-outline text-on-surface ${MOBILE_INPUT_TEXT} rounded px-3 py-2 focus:outline-none focus:border-primary resize-none`}
            />
          </section>

          {/* Summary + submit */}
          {hasChanges && (
            <section className="flex flex-col gap-1.5">
              <div className="text-xs font-semibold text-on-surface">Your request</div>
              <ChangeSummary oldSide={previewOld} newSide={newPreview} />
            </section>
          )}

          <div className="sticky bottom-0 z-10 -mx-2.5 sm:mx-0 px-2.5 sm:px-0 py-2 bg-surface dark:bg-dark-surface flex gap-2">
            {hasChanges && (
              <button type="button" onClick={resetForm} disabled={submitting} className={`${BTN_SECONDARY} shrink-0`}>
                <span>Reset</span>
              </button>
            )}
            <button type="submit" disabled={submitting || !hasChanges} className={`${BTN_PRIMARY} flex-1`}>
              {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
              <span>{hasChanges ? 'Send request' : 'Choose a change first'}</span>
            </button>
          </div>
        </form>
      )}

      {/* History, folded away */}
      {!loading && history.length > 0 && (
        <section className="rounded border border-outline-variant bg-surface-container">
          <button type="button" onClick={() => setHistoryOpen((v) => !v)}
            className="w-full flex items-center justify-between gap-2 p-3 text-sm font-semibold text-on-surface cursor-pointer">
            <span>Previous requests ({history.length})</span>
            <ChevronDown className={`w-4 h-4 text-on-surface-variant transition-transform ${historyOpen ? 'rotate-180' : ''}`} />
          </button>
          {historyOpen && (
            <ul className="divide-y divide-outline-variant border-t border-outline-variant">
              {history.map((r) => (
                <li key={r.request_id} className="p-3 flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] text-on-surface-variant">{formatDate(r.created_at)}</span>
                    <span className={`px-2 py-0.5 rounded text-xs font-medium ${STATUS_CHIP[r.status]}`}>{statusText(r.status)}</span>
                  </div>
                  <ChangeSummary oldSide={oldSideOf(r)} newSide={newSideOf(r)} />
                  {r.modified_by_admin && <p className="text-[11px] text-on-surface-variant">The admin changed your selections before approving.</p>}
                  {r.admin_remarks && <p className="text-xs text-on-surface-variant wrap-break-word"><span className="font-medium text-on-surface">Admin:</span> {r.admin_remarks}</p>}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
};

export default SelfTransferView;