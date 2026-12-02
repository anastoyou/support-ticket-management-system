import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSelector } from 'react-redux';
import { ArrowRightLeft, ChevronDown, Loader2, MapPin, X } from 'lucide-react';
import { SearchableSelect, type SelectOption } from '../../components/SearchableSelect';
import type { RootState } from '../../store';
import {
  formatDateDMY,
  getUserId,
  isCashOfficeRoleUser,
  type CashOfficerOption,
  type WorkerClaimItem,
} from './types';

interface TransferPaymentModalProps {
  isOpen: boolean;
  bundle: WorkerClaimItem | null;
  cashOfficers: CashOfficerOption[];
  currentUser?: any;
  accessibleStores?: any[];
  loadingOfficers?: boolean;
  submitting?: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    to_cash_officer_id: number;
    to_cash_office_id: string;
    reason: string;
  }) => Promise<void>;
}

export const TransferPaymentModal: React.FC<TransferPaymentModalProps> = ({
  isOpen,
  bundle,
  cashOfficers,
  currentUser,
  accessibleStores,
  loadingOfficers = false,
  submitting = false,
  onClose,
  onSubmit,
}) => {
  const authUser = useSelector((state: RootState) => state.auth.user);
  const authAccessibleStores = useSelector((state: RootState) => state.auth.accessibleStores);
  const activeUser = currentUser ?? authUser;
  const activeAccessibleStores = useMemo(
    () => accessibleStores ?? authAccessibleStores ?? [],
    [accessibleStores, authAccessibleStores]
  );

  const [selectedOfficerId, setSelectedOfficerId] = useState<string>('');
  const [selectedStoreId, setSelectedStoreId] = useState<string>('');
  const [reason, setReason] = useState('');
  const [showHistory, setShowHistory] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setSelectedOfficerId('');
    setSelectedStoreId('');
    setReason('');
    setShowHistory(false);
    setErrorMsg(null);
  }, [isOpen, bundle?.claim_id]);

  const currentUserId = getUserId(activeUser);

  const isAdminOrOversight = useMemo(() => {
    if (!activeUser) return false;
    const roleName = (
      (typeof activeUser.role === 'string' ? activeUser.role : activeUser.role?.role_name) ||
      activeUser.role_name ||
      ''
    )
      .toLowerCase()
      .trim();
    return Boolean(
      activeUser.is_superuser ||
        activeUser.is_staff ||
        [
          'administrator',
          'admin',
          'office administrator',
          'management',
          'management team',
          'finance',
          'accountant',
          'accounts',
          'auditor',
        ].includes(roleName)
    );
  }, [activeUser]);

  const isCashOfficer = useMemo(() => {
    if (!activeUser || isAdminOrOversight) return false;
    if (isCashOfficeRoleUser(activeUser)) return true;
    return (
      currentUserId !== null &&
      cashOfficers.some((o) => Number(o.user_id) === currentUserId)
    );
  }, [activeUser, isAdminOrOversight, currentUserId, cashOfficers]);

  const currentOfficerStoreIds = useMemo(() => {
    const ids = new Set<string>();
    if (!isCashOfficer) return ids;
    for (const st of activeAccessibleStores || []) {
      const sid = st?.store_id ?? st;
      if (sid !== undefined && sid !== null && String(sid).trim() !== '') {
        ids.add(String(sid));
      }
    }
    if (currentUserId !== null) {
      const selfOfficer = cashOfficers.find((o) => Number(o.user_id) === currentUserId);
      for (const st of selfOfficer?.accessible_stores || []) {
        if (st?.store_id !== undefined && st?.store_id !== null) {
          ids.add(String(st.store_id));
        }
      }
    }
    return ids;
  }, [isCashOfficer, activeAccessibleStores, cashOfficers, currentUserId]);

  const bundleCurrentOfficerId =
    bundle?.assigned_cash_officer_detail?.id ?? bundle?.assigned_cash_officer ?? null;
  const bundleCurrentOfficeId =
    bundle?.assigned_cash_office_detail?.store_id ?? bundle?.assigned_cash_office ?? null;

  const getEligibleStoresForOfficer = useCallback(
    (off: CashOfficerOption) => {
      const stores = off.accessible_stores || [];
      return stores.filter((st) => {
        const sid = String(st.store_id);
        if (isCashOfficer && currentOfficerStoreIds.has(sid)) {
          return false;
        }
        if (
          bundleCurrentOfficerId !== null &&
          bundleCurrentOfficeId !== null &&
          Number(off.user_id) === Number(bundleCurrentOfficerId) &&
          sid === String(bundleCurrentOfficeId)
        ) {
          return false;
        }
        return true;
      });
    },
    [isCashOfficer, currentOfficerStoreIds, bundleCurrentOfficerId, bundleCurrentOfficeId]
  );

  const officerOptions: SelectOption[] = useMemo(
    () =>
      cashOfficers
        .filter((off) => !(isCashOfficer && currentUserId !== null && Number(off.user_id) === currentUserId))
        .map((off) => {
          const name = off.full_name || off.username;
          const allStores = off.accessible_stores || [];
          const eligibleStores = getEligibleStoresForOfficer(off);
          if (allStores.length === 0) {
            return {
              value: String(off.user_id),
              label: `${name} (No Store Assigned)`,
              disabled: true,
            };
          }
          if (eligibleStores.length === 0) {
            const storeTag = allStores.map((s) => `${s.store_id} ${s.store_name}`).join(', ');
            const reasonTag =
              isCashOfficer && allStores.every((s) => currentOfficerStoreIds.has(String(s.store_id)))
                ? 'Current Cash Officer Store'
                : 'Already Assigned';
            return {
              value: String(off.user_id),
              label: `${name} (${storeTag}) — ${reasonTag}`,
              disabled: true,
            };
          }
          const storeTag = eligibleStores.map((s) => `${s.store_id} ${s.store_name}`).join(', ');
          return {
            value: String(off.user_id),
            label: `${name} (${storeTag})`,
            disabled: false,
          };
        }),
    [cashOfficers, isCashOfficer, currentUserId, getEligibleStoresForOfficer, currentOfficerStoreIds]
  );

  const selectedOfficer = useMemo(
    () => {
      if (isCashOfficer && currentUserId !== null && String(selectedOfficerId) === String(currentUserId)) {
        return null;
      }
      return cashOfficers.find((o) => String(o.user_id) === String(selectedOfficerId)) || null;
    },
    [cashOfficers, selectedOfficerId, isCashOfficer, currentUserId]
  );

  const eligibleStoresForSelectedOfficer = useMemo(
    () => (selectedOfficer ? getEligibleStoresForOfficer(selectedOfficer) : []),
    [selectedOfficer, getEligibleStoresForOfficer]
  );

  useEffect(() => {
    if (!selectedOfficer) {
      setSelectedStoreId('');
      return;
    }
    const stores = eligibleStoresForSelectedOfficer;
    if (stores.length === 1) {
      setSelectedStoreId(String(stores[0].store_id));
    } else if (stores.length > 1) {
      setSelectedStoreId((prev) =>
        stores.some((s) => String(s.store_id) === String(prev)) ? prev : String(stores[0].store_id)
      );
    } else {
      setSelectedStoreId('');
    }
  }, [selectedOfficer, eligibleStoresForSelectedOfficer]);

  if (!isOpen || !bundle) return null;

  const isTargetDisallowed = Boolean(
    !selectedOfficer ||
      !selectedStoreId ||
      (isCashOfficer && currentUserId !== null && Number(selectedOfficer.user_id) === currentUserId) ||
      (isCashOfficer && currentOfficerStoreIds.has(String(selectedStoreId))) ||
      (bundleCurrentOfficerId !== null &&
        bundleCurrentOfficeId !== null &&
        Number(selectedOfficer.user_id) === Number(bundleCurrentOfficerId) &&
        String(selectedStoreId) === String(bundleCurrentOfficeId))
  );

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    if (!selectedOfficer) {
      setErrorMsg('Please select a Cash Officer.');
      return;
    }
    if (isCashOfficer && currentUserId !== null && Number(selectedOfficer.user_id) === currentUserId) {
      setErrorMsg('You cannot transfer a payment to the current Cash Officer.');
      return;
    }
    if (!selectedStoreId) {
      setErrorMsg('Please select a Cash Office.');
      return;
    }
    if (isCashOfficer && currentOfficerStoreIds.has(String(selectedStoreId))) {
      setErrorMsg('You cannot transfer a payment to the current Cash Officer store.');
      return;
    }
    if (
      bundleCurrentOfficerId !== null &&
      bundleCurrentOfficeId !== null &&
      Number(selectedOfficer.user_id) === Number(bundleCurrentOfficerId) &&
      String(selectedStoreId) === String(bundleCurrentOfficeId)
    ) {
      setErrorMsg('This bundle is already assigned to the selected Cash Officer and Cash Office.');
      return;
    }
    try {
      await onSubmit({
        to_cash_officer_id: selectedOfficer.user_id,
        to_cash_office_id: selectedStoreId,
        reason: reason.trim(),
      });
    } catch (err: any) {
      setErrorMsg(err?.message || 'Failed to transfer bundle payment.');
    }
  };

  const currentOffice = bundle.assigned_cash_office_detail;
  const currentOfficer = bundle.assigned_cash_officer_detail;
  const transferHistory = bundle.transfer_history || [];

  const isManualTransfer =
    bundle.cash_office_assignment_mode === 'manual_transfer' ||
    Boolean(bundle.last_transferred_at) ||
    Boolean(bundle.assigned_cash_officer) ||
    transferHistory.length > 0;
  const assignmentLabel =
    bundle.cash_office_assignment_label ||
    (isManualTransfer ? 'Manual Transfer' : 'Auto Selected');

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md bg-surface-container border border-outline-variant rounded shadow-2xl flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-4 py-3 border-b border-outline-variant bg-surface rounded-t flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <ArrowRightLeft className="w-4 h-4 text-primary shrink-0" />
            <h3 className="text-sm font-semibold text-on-surface truncate">
              Transfer Payment — Bundle #{bundle.claim_id}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-surface-container-high text-on-surface-variant cursor-pointer"
            aria-label="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleFormSubmit} className="p-4 space-y-3.5 text-xs">
          {/* Compact 2-Line Summary */}
          <div className="rounded border border-outline-variant bg-surface p-3 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-on-surface truncate">
                {bundle.worker_detail?.full_name || bundle.worker_detail?.username || 'Worker'}
              </span>
              <span className="font-bold text-emerald-600 dark:text-emerald-400 text-sm tabular-nums shrink-0">
                KD {Number(bundle.total_claimed_amount || 0).toFixed(3)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2 text-[11px] text-on-surface-variant">
              <div className="flex items-center gap-1.5 min-w-0">
                <MapPin className="w-3 h-3 text-primary shrink-0" />
                <span className="truncate">
                  {currentOffice
                    ? `${currentOffice.store_id} — ${currentOffice.store_name}`
                    : 'Main Cash Office'}
                </span>
                <span
                  className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border shrink-0 ${
                    isManualTransfer
                      ? 'bg-primary/10 text-primary border-primary/25'
                      : 'bg-surface-container-high text-on-surface-variant border-outline-variant'
                  }`}
                >
                  {assignmentLabel}
                </span>
              </div>
              {currentOfficer && (
                <span className="shrink-0 truncate max-w-[130px]" title={currentOfficer.full_name || currentOfficer.username}>
                  {currentOfficer.full_name || currentOfficer.username}
                </span>
              )}
            </div>
          </div>

          {errorMsg && (
            <div className="rounded border border-error/30 bg-error/10 px-3 py-2 text-error font-medium">
              {errorMsg}
            </div>
          )}

          {/* Cash Officer Dropdown */}
          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-on-surface-variant">
              Cash Officer
            </label>
            <SearchableSelect
              value={selectedOfficerId}
              onChange={(val) => setSelectedOfficerId(val)}
              options={officerOptions}
              loading={loadingOfficers}
              placeholder={loadingOfficers ? 'Loading officers...' : 'Select Cash Officer...'}
              className="w-full bg-surface border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
            />
            {!loadingOfficers && officerOptions.every((o) => o.disabled) && (
              <p className="text-[11px] text-amber-600 dark:text-amber-400">
                No other Cash Officers with an eligible Cash Office store are available.
              </p>
            )}
          </div>

          {/* Cash Office Store Dropdown */}
          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-on-surface-variant">
              Cash Office
            </label>
            <select
              value={selectedStoreId}
              onChange={(e) => setSelectedStoreId(e.target.value)}
              disabled={!selectedOfficer || eligibleStoresForSelectedOfficer.length === 0}
              className="w-full bg-surface border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary disabled:opacity-50"
            >
              <option value="">
                {!selectedOfficer
                  ? 'Select Cash Officer first...'
                  : eligibleStoresForSelectedOfficer.length === 0
                    ? 'No eligible Cash Office available'
                    : 'Select Cash Office...'}
              </option>
              {eligibleStoresForSelectedOfficer.map((st) => (
                <option key={st.store_id} value={st.store_id}>
                  {st.store_id} — {st.store_name}
                </option>
              ))}
            </select>
          </div>

          {/* Optional Single-Line Note */}
          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-on-surface-variant">
              Note (Optional)
            </label>
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Reason for transfer..."
              className="w-full bg-surface border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
            />
          </div>

          {/* Minimal Collapsible Transfer History */}
          {transferHistory.length > 0 && (
            <div className="pt-0.5">
              <button
                type="button"
                onClick={() => setShowHistory((prev) => !prev)}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-on-surface-variant hover:text-on-surface cursor-pointer"
              >
                <ChevronDown
                  className={`w-3.5 h-3.5 transition-transform ${showHistory ? 'rotate-180' : ''}`}
                />
                <span>Previous transfers ({transferHistory.length})</span>
              </button>
              {showHistory && (
                <div className="mt-2 rounded border border-outline-variant bg-surface p-2.5 space-y-1.5 max-h-28 overflow-y-auto">
                  {transferHistory.map((tr) => (
                    <div
                      key={tr.transfer_id}
                      className="text-[11px] text-on-surface-variant flex items-center justify-between gap-2"
                    >
                      <span className="truncate text-on-surface">
                        {tr.from_cash_office_detail?.store_id || '—'} {'->'}{' '}
                        {tr.to_cash_office_detail?.store_id || tr.to_cash_office_detail?.store_name} (
                        {tr.to_cash_officer_detail?.full_name || tr.to_cash_officer_detail?.username})
                      </span>
                      <span className="text-[10px] shrink-0">
                        {tr.transferred_at ? formatDateDMY(tr.transferred_at) : ''}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Actions */}
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-outline-variant">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded border border-outline-variant bg-surface text-on-surface-variant hover:text-on-surface text-xs font-medium cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || isTargetDisallowed}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded bg-primary text-on-primary text-xs font-semibold hover:opacity-95 disabled:opacity-50 cursor-pointer"
            >
              {submitting ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <ArrowRightLeft className="w-3.5 h-3.5" />
              )}
              <span>{submitting ? 'Transferring...' : 'Confirm Transfer'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
