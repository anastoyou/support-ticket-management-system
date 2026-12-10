import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import { ExternalLink, Eye, KeyRound, X } from 'lucide-react';
import type { RootState } from '../../store';
import { getMediaUrl } from '../../utils/media';
import { formatDateDMY, type WorkerPaidHistoryItem, type WorkerPaymentsPayload } from './types';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const formatCountdown = (expiresAtIso?: string | null, nowMs?: number): string => {
  if (!expiresAtIso) return '00:00';
  const target = new Date(expiresAtIso).getTime();
  const current = nowMs ?? Date.now();
  const diffSec = Math.max(0, Math.floor((target - current) / 1000));
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
};

export const WorkerPaymentView: React.FC = () => {
  const { token } = useSelector((state: RootState) => state.auth);

  const [payload, setPayload] = useState<WorkerPaymentsPayload | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [previewReceipt, setPreviewReceipt] = useState<WorkerPaidHistoryItem | null>(null);

  const pollIntervalRef = useRef<number | null>(null);

  const fetchWorkerPayments = useCallback(async (isInitial = false) => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/finance/claim/worker-payments/`, {
        headers: {
          Authorization: `Token ${token}`,
          'Content-Type': 'application/json',
        },
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData?.detail || 'Failed to load payment status.');
      }
      const data: WorkerPaymentsPayload = await res.json();
      setPayload(data);
      setErrorMsg(null);
    } catch (err: any) {
      if (isInitial) {
        setErrorMsg(err?.message || 'Unable to load payment details.');
      }
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    fetchWorkerPayments(true);
  }, [fetchWorkerPayments]);

  // Silent background poll strictly while on this page
  const pollSeconds = payload?.settings?.worker_poll_interval_seconds;
  useEffect(() => {
    if (!token || !pollSeconds || pollSeconds < 2) return;
    if (pollIntervalRef.current) {
      window.clearInterval(pollIntervalRef.current);
    }
    pollIntervalRef.current = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') {
        fetchWorkerPayments(false);
      }
    }, pollSeconds * 1000);

    return () => {
      if (pollIntervalRef.current) {
        window.clearInterval(pollIntervalRef.current);
        pollIntervalRef.current = null;
      }
    };
  }, [token, pollSeconds, fetchWorkerPayments]);

  // 1-second tick for OTP expiry countdown
  useEffect(() => {
    const t = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);

  if (loading && !payload) {
    return (
      <div className="max-w-2xl mx-auto space-y-4">
        <div className="h-24 rounded bg-surface-container border border-outline-variant animate-pulse" />
        <div className="h-40 rounded bg-surface-container border border-outline-variant animate-pulse" />
      </div>
    );
  }

  const waitingBundles = payload?.waiting_bundles || [];
  const paidHistory = payload?.paid_history || [];

  const activeOtpBundles = waitingBundles.filter((bundle) => {
    const otp = bundle.active_otp;
    if (!otp) return false;
    return new Date(otp.expires_at).getTime() > nowMs;
  });

  return (
    <div className="max-w-2xl mx-auto space-y-4">
      {errorMsg && (
        <div className="rounded bg-error-container text-on-error-container px-3.5 py-2.5 text-xs font-medium">
          {errorMsg}
        </div>
      )}

      {/* Active OTPs — shown only when Cash Officer has generated an active OTP */}
      {activeOtpBundles.length > 0 ? (
        <div className="space-y-3">
          {activeOtpBundles.map((bundle) => {
            const otp = bundle.active_otp!;
            const countdown = formatCountdown(otp.expires_at, nowMs);
            const cashOfficeName =
              otp.cash_office?.store_name ||
              bundle.collecting_point?.store_name ||
              'Cash Office';

            return (
              <div
                key={bundle.claim_id}
                className="bg-surface-container border border-primary/40 rounded p-4 space-y-3"
              >
                <div className="flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-1.5 font-semibold text-primary">
                    <KeyRound className="w-4 h-4 shrink-0" />
                    <span>{bundle.is_credit_bundle ? 'Credit Bill Cash Payment OTP' : 'Cash Payment OTP'}</span>
                  </div>
                  <span className="font-mono font-bold text-on-surface-variant tabular-nums">
                    {countdown}
                  </span>
                </div>

                <div className="py-3 px-4 rounded bg-surface-container-low border border-outline-variant text-center">
                  <div className="font-mono text-3xl font-bold tracking-[0.4em] text-primary select-all">
                    {otp.otp_code}
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 text-xs text-on-surface-variant">
                  <span className="truncate font-medium text-on-surface">{cashOfficeName}</span>
                  <span className="font-bold text-on-surface tabular-nums shrink-0">
                    KD {Number(bundle.total_claimed_amount || 0).toFixed(3)}
                  </span>
                </div>
                {(bundle.is_alternate_collector || otp.is_alternate_collector) &&
                  (otp.original_worker_name || bundle.original_worker_name) && (
                    <div className="px-2.5 py-1.5 rounded bg-amber-500/10 border border-amber-500/30 text-[11px] font-medium text-amber-800 dark:text-amber-200">
                      Collecting on behalf of:{' '}
                      <span className="font-bold">
                        {otp.original_worker_name || bundle.original_worker_name}
                        {bundle.original_worker_employee_no
                          ? ` (${bundle.original_worker_employee_no})`
                          : ''}
                      </span>
                    </div>
                  )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="bg-surface-container border border-outline-variant rounded p-4 text-center text-xs text-on-surface-variant">
          No active OTP generated.
        </div>
      )}

      {/* Past Paid Payment Details */}
      {paidHistory.length > 0 && (
        <div className="bg-surface-container border border-outline-variant rounded overflow-hidden">
          <div className="px-4 py-2.5 border-b border-outline-variant bg-surface-container-low text-xs font-semibold text-on-surface">
            Payment History
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <tbody className="divide-y divide-outline-variant">
                {paidHistory.map((item) => (
                  <tr
                    key={`${item.claim_id}-${item.payment_id || 'settled'}`}
                    className="hover:bg-surface-container-high/50"
                  >
                    <td className="px-3.5 py-2.5 text-on-surface font-medium">
                      <div>{item.cash_office?.store_name || 'Cash Office'}</div>
                      {item.is_collected_for_other && item.original_worker_name && (
                        <div className="text-[11px] font-semibold text-amber-700 dark:text-amber-300 mt-0.5">
                          Original Worker: {item.original_worker_name}
                          {item.original_worker_employee_no ? ` (${item.original_worker_employee_no})` : ''}
                        </div>
                      )}
                      {!item.is_collected_for_other &&
                        item.is_collected_by_other &&
                        item.collected_by_name && (
                          <div className="text-[11px] font-semibold text-teal-700 dark:text-teal-300 mt-0.5">
                            Received by: {item.collected_by_name}
                            {item.collected_by_employee_no ? ` (${item.collected_by_employee_no})` : ''}
                          </div>
                        )}
                    </td>
                    <td className="px-3 py-2.5 text-on-surface-variant whitespace-nowrap">
                      {item.paid_at ? formatDateDMY(item.paid_at) : formatDateDMY(item.claim_date)}
                    </td>
                    <td className="px-3 py-2.5 text-right font-semibold text-on-surface tabular-nums whitespace-nowrap">
                      KD {Number(item.amount_paid || item.total_claimed_amount || 0).toFixed(3)}
                    </td>
                    <td className="px-3.5 py-2.5 text-right">
                      {item.receipt_image ? (
                        <button
                          type="button"
                          onClick={() => setPreviewReceipt(item)}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface text-[11px] font-medium cursor-pointer"
                        >
                          <Eye className="w-3 h-3 text-primary" />
                          <span>Receipt</span>
                        </button>
                      ) : (
                        <span className="text-[11px] text-on-surface-variant">-</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Receipt Preview Modal */}
      {previewReceipt && previewReceipt.receipt_image && (
        <div
          className="fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={() => setPreviewReceipt(null)}
        >
          <div
            className="w-full max-w-2xl bg-surface-container border border-outline-variant rounded shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3 border-b border-outline-variant flex items-center justify-between gap-2 bg-surface">
              <div className="text-xs font-semibold text-on-surface truncate">
                Receipt · KD {Number(previewReceipt.amount_paid || 0).toFixed(3)}
              </div>
              <div className="flex items-center gap-2">
                <a
                  href={getMediaUrl(previewReceipt.receipt_image)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-outline-variant bg-surface-container text-on-surface hover:bg-surface-container-high text-xs font-medium"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                  <span>Open</span>
                </a>
                <button
                  type="button"
                  onClick={() => setPreviewReceipt(null)}
                  className="p-1 rounded hover:bg-surface-container-high text-on-surface-variant cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
            <div className="p-4 overflow-auto bg-surface flex items-center justify-center">
              <img
                src={getMediaUrl(previewReceipt.receipt_image)}
                alt="Payment receipt"
                className="max-w-full max-h-[75vh] object-contain rounded border border-outline-variant"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
