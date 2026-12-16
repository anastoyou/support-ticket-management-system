import React, { useState, useEffect, useMemo } from 'react';
import { Eye, Download, ShieldCheck } from 'lucide-react';
import type { PaymentItem, AuditEventItem, WorkerClaimItem, LedgerItem } from './types';
import { Pagination } from './Pagination';
import { getMediaUrl } from '../ticket/TicketsTypesAndComponents';
import { AuditTrailSection, downloadCsv } from './AuditTrailSection';

const paymentTarget = (p: PaymentItem) =>
  p.claim ? `Bundle #${p.claim}` : p.ledger ? `Ledger #${p.ledger}` : p.expense ? `Expense #${p.expense}` : 'Expense';

const personName = (d?: { username: string; full_name?: string } | null, fallback?: string) =>
  d?.full_name || d?.username || fallback || '';

interface PaymentsSubpageProps {
  filteredPayments: PaymentItem[];
  payments: PaymentItem[];
  auditEvents: AuditEventItem[];
  showPaymentModal: PaymentItem | WorkerClaimItem | LedgerItem | null;
  setShowPaymentModal: (item: PaymentItem | WorkerClaimItem | LedgerItem | null) => void;
  paymentMethod: string;
  setPaymentMethod: (val: string) => void;
  paymentAmount: string;
  setPaymentAmount: (val: string) => void;
  paymentRef: string;
  setPaymentRef: (val: string) => void;
  paymentRemarks: string;
  setPaymentRemarks: (val: string) => void;
  handleProcessPayment: () => void;
  submitting: boolean;
  setPreviewMediaUrl?: (media: { url: string; title: string } | null) => void;
}

export const PaymentsSubpage: React.FC<PaymentsSubpageProps> = ({
  filteredPayments,
  payments,
  auditEvents,
  showPaymentModal,
  setShowPaymentModal,
  paymentMethod,
  setPaymentMethod,
  paymentAmount,
  setPaymentAmount,
  paymentRef,
  setPaymentRef,
  paymentRemarks,
  setPaymentRemarks,
  handleProcessPayment,
  submitting,
  setPreviewMediaUrl,
}) => {
  // Pagination State for Payments Table
  const [paymentsPage, setPaymentsPage] = useState(1);
  const [paymentsPerPage, setPaymentsPerPage] = useState(10);

  useEffect(() => {
    setPaymentsPage(1);
  }, [filteredPayments.length]);

  const paginatedPayments = useMemo(() => {
    const start = (paymentsPage - 1) * paymentsPerPage;
    return filteredPayments.slice(start, start + paymentsPerPage);
  }, [filteredPayments, paymentsPage, paymentsPerPage]);

  const paymentTotals = useMemo(() => {
    let total = 0;
    let withReceipt = 0;
    let otpVerified = 0;
    filteredPayments.forEach((p) => {
      const n = parseFloat(p.amount_paid);
      if (Number.isFinite(n)) total += n;
      if (p.receipt_image) withReceipt += 1;
      if (p.verified_otp) otpVerified += 1;
    });
    return { total, withReceipt, otpVerified };
  }, [filteredPayments]);

  const exportPaymentsCsv = () => {
    const header = [
      'Payment ID', 'Paid At', 'Target', 'Bundle ID', 'Ledger ID', 'Expense ID', 'Amount (KD)', 'Method',
      'Transaction Reference', 'Recipient', 'Collected By', 'Cash Office', 'OTP Verified', 'OTP ID',
      'Disbursed By', 'Disbursed By (username)', 'Receipt Attached', 'Remarks',
    ];
    const rows = filteredPayments.map((p) => [
      p.payment_id, new Date(p.paid_at).toISOString(), paymentTarget(p), p.claim ?? '', p.ledger ?? '', p.expense ?? '',
      parseFloat(p.amount_paid).toFixed(3), p.payment_method, p.transaction_reference || '', p.recipient_name || '',
      personName(p.collected_by_detail), p.cash_office_detail?.store_name || p.cash_office || '',
      p.verified_otp ? 'Yes' : 'No', p.verified_otp ?? '', personName(p.paid_by_detail, p.paid_by_username),
      p.paid_by_username || '', p.receipt_image ? 'Yes' : 'No', p.remarks || '',
    ]);
    downloadCsv(`finance-payment-register-${new Date().toISOString().slice(0, 10)}.csv`, header, rows);
  };

  return (
    <div className="space-y-6">
      {/* Recorded Payments */}
      <div className="border border-outline-variant rounded overflow-hidden bg-surface-container flex flex-col">
        <div className="p-3 bg-surface-container-low border-b border-outline-variant flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-col">
            <span className="text-xs font-semibold text-on-surface">Payment & Settlement Register</span>
            <span className="text-[10px] text-on-surface-variant">
              Showing {filteredPayments.length} of {payments.length} · Total <strong className="text-emerald-600 dark:text-emerald-400">KD {paymentTotals.total.toFixed(3)}</strong>
              {' '}· {paymentTotals.withReceipt} with receipt · {paymentTotals.otpVerified} OTP-verified
            </span>
          </div>
          <button
            type="button"
            onClick={exportPaymentsCsv}
            disabled={filteredPayments.length === 0}
            className="inline-flex items-center gap-1.5 h-8 px-3 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-xs font-semibold text-on-surface disabled:opacity-50 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" /> Export CSV
          </button>
        </div>

        {filteredPayments.length === 0 ? (
          <div className="p-8 text-center text-xs text-on-surface-variant">No disbursement payments match filters.</div>
        ) : (
          <>
            {/* Mobile Card Layout */}
            <div className="md:hidden divide-y divide-outline-variant">
              {paginatedPayments.map((p) => {
                const receiptUrl = p.receipt_image ? getMediaUrl(p.receipt_image) : null;
                return (
                  <div key={`m_pay_${p.payment_id}`} className="p-3.5 space-y-2 text-xs">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <span className="font-bold text-primary">
                          {paymentTarget(p)}
                        </span>
                        <span className="text-[11px] text-on-surface-variant block mt-0.5">
                          Payment #{p.payment_id} • {p.payment_method}
                        </span>
                      </div>
                      <span className="font-extrabold text-emerald-600 dark:text-emerald-400 text-sm shrink-0">
                        KD {parseFloat(p.amount_paid).toFixed(3)}
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-[11px] text-on-surface-variant">
                      {p.recipient_name && <span className="truncate">Recipient: <span className="text-on-surface">{p.recipient_name}</span></span>}
                      {personName(p.collected_by_detail) && <span className="truncate">Collected: <span className="text-on-surface">{personName(p.collected_by_detail)}</span></span>}
                      {(p.cash_office_detail?.store_name || p.cash_office) && <span className="truncate">Office: {p.cash_office_detail?.store_name || p.cash_office}</span>}
                      {p.transaction_reference && <span className="truncate">Ref: {p.transaction_reference}</span>}
                      <span>OTP: {p.verified_otp ? <span className="text-emerald-600 dark:text-emerald-400 font-semibold">Verified</span> : '—'}</span>
                    </div>
                    {p.remarks && <div className="text-[11px] text-on-surface-variant italic">“{p.remarks}”</div>}
                    <div className="flex items-center justify-between text-[11px] text-on-surface-variant gap-2">
                      <span className="truncate">By {personName(p.paid_by_detail, p.paid_by_username) || 'System'}</span>
                      <span className="shrink-0">{new Date(p.paid_at).toLocaleString()}</span>
                    </div>
                    {receiptUrl && (
                      <button
                        type="button"
                        onClick={() => {
                          if (setPreviewMediaUrl) {
                            setPreviewMediaUrl({
                              url: receiptUrl,
                              title: `Payment Receipt #${p.payment_id}${p.claim ? ` (Bundle #${p.claim})` : ''}`,
                            });
                          } else {
                            window.open(receiptUrl, '_blank', 'noopener,noreferrer');
                          }
                        }}
                        className="w-full py-2 rounded bg-teal-500/10 hover:bg-teal-500/20 text-teal-700 dark:text-teal-300 border border-teal-500/30 text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
                      >
                        <Eye className="w-3.5 h-3.5" />
                        <span>View Receipt</span>
                      </button>
                    )}
                  </div>
                );
              })}
            </div>

            {/* Desktop Table */}
            <div className="hidden md:block overflow-x-auto flex-1">
              <table className="w-full text-xs text-left text-on-surface">
                <thead className="bg-surface-container-low text-on-surface-variant uppercase text-[10px] tracking-wider border-b border-outline-variant">
                  <tr>
                    <th className="px-3 py-3">ID</th>
                    <th className="px-3 py-3">Date</th>
                    <th className="px-3 py-3">Target</th>
                    <th className="px-3 py-3 text-right">Amount (KD)</th>
                    <th className="px-3 py-3">Method / Ref</th>
                    <th className="px-3 py-3">Recipient</th>
                    <th className="px-3 py-3">Collected By</th>
                    <th className="px-3 py-3">Cash Office</th>
                    <th className="px-3 py-3">OTP</th>
                    <th className="px-3 py-3">Disbursed By</th>
                    <th className="px-3 py-3">Remarks</th>
                    <th className="px-3 py-3">Receipt</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-outline-variant">
                  {paginatedPayments.map((p) => {
                    const receiptUrl = p.receipt_image ? getMediaUrl(p.receipt_image) : null;
                    const collector = personName(p.collected_by_detail);
                    const collectorDiffers = !!collector && !!p.recipient_name && collector.trim().toLowerCase() !== p.recipient_name.trim().toLowerCase();
                    return (
                    <tr key={p.payment_id} className="hover:bg-surface-container-high transition-colors">
                      <td className="px-3 py-3 font-medium">#{p.payment_id}</td>
                      <td className="px-3 py-3 text-on-surface-variant whitespace-nowrap">
                        <div className="text-on-surface">{new Date(p.paid_at).toLocaleDateString()}</div>
                        <div className="text-[10px]">{new Date(p.paid_at).toLocaleTimeString()}</div>
                      </td>
                      <td className="px-3 py-3 text-primary font-medium whitespace-nowrap">{paymentTarget(p)}</td>
                      <td className="px-3 py-3 text-right font-semibold text-emerald-600 dark:text-emerald-400">
                        {parseFloat(p.amount_paid).toFixed(3)}
                      </td>
                      <td className="px-3 py-3">
                        <div className="font-medium">{p.payment_method}</div>
                        {p.transaction_reference && <div className="text-[10px] text-on-surface-variant font-mono">{p.transaction_reference}</div>}
                      </td>
                      <td className="px-3 py-3">{p.recipient_name || <span className="text-on-surface-variant/60">-</span>}</td>
                      <td className="px-3 py-3">
                        {collector ? (
                          <span className={collectorDiffers ? 'text-amber-700 dark:text-amber-300 font-semibold' : ''} title={collectorDiffers ? 'Collected by someone other than the recipient' : undefined}>
                            {collector}
                          </span>
                        ) : <span className="text-on-surface-variant/60">-</span>}
                      </td>
                      <td className="px-3 py-3 text-on-surface-variant">{p.cash_office_detail?.store_name || p.cash_office || '-'}</td>
                      <td className="px-3 py-3">
                        {p.verified_otp ? (
                          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 text-[10px] font-semibold">
                            <ShieldCheck className="w-3 h-3" /> Verified
                          </span>
                        ) : <span className="text-[10px] text-on-surface-variant/60">—</span>}
                      </td>
                      <td className="px-3 py-3 text-on-surface-variant">{personName(p.paid_by_detail, p.paid_by_username) || 'System'}</td>
                      <td className="px-3 py-3 text-on-surface-variant max-w-55">
                        <div className="truncate" title={p.remarks || ''}>{p.remarks || '-'}</div>
                      </td>
                      <td className="px-3 py-3">
                        {receiptUrl ? (
                          <button
                            type="button"
                            onClick={() => {
                              if (setPreviewMediaUrl) {
                                setPreviewMediaUrl({
                                  url: receiptUrl,
                                  title: `Payment Receipt #${p.payment_id}${p.claim ? ` (Bundle #${p.claim})` : ''}`,
                                });
                              } else {
                                window.open(receiptUrl, '_blank', 'noopener,noreferrer');
                              }
                            }}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-teal-500/10 hover:bg-teal-500/20 text-teal-700 dark:text-teal-300 border border-teal-500/30 text-[11px] font-semibold cursor-pointer transition-colors"
                          >
                            <Eye className="w-3 h-3" />
                            <span>View Receipt</span>
                          </button>
                        ) : (
                          <span className="text-[11px] text-on-surface-variant/60">-</span>
                        )}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
                <tfoot className="bg-surface-container-low border-t border-outline-variant text-xs">
                  <tr>
                    <td colSpan={3} className="px-3 py-2.5 font-semibold text-on-surface-variant">
                      Total ({filteredPayments.length} payments, all pages)
                    </td>
                    <td className="px-3 py-2.5 text-right font-extrabold text-emerald-600 dark:text-emerald-400">
                      {paymentTotals.total.toFixed(3)}
                    </td>
                    <td colSpan={8} />
                  </tr>
                </tfoot>
              </table>
            </div>

            <Pagination
              currentPage={paymentsPage}
              totalItems={filteredPayments.length}
              itemsPerPage={paymentsPerPage}
              onPageChange={setPaymentsPage}
              onItemsPerPageChange={(num) => {
                setPaymentsPerPage(num);
                setPaymentsPage(1);
              }}
            />
          </>
        )}
      </div>

      {/* Immutable Audit Log */}
      <AuditTrailSection auditEvents={auditEvents} />
    </div>
  );
};
