import React, { useEffect, useState } from 'react';
import { Loader2, Save, Settings, ShieldCheck, X } from 'lucide-react';
import { API_URL, type PaymentSettingsItem } from './types';

interface PaymentSettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
  settings: PaymentSettingsItem | null;
  stores: any[];
  token: string | null;
  onSaved: (updated: PaymentSettingsItem) => void;
}

export const PaymentSettingsModal: React.FC<PaymentSettingsModalProps> = ({
  isOpen,
  onClose,
  settings,
  stores,
  token,
  onSaved,
}) => {
  const [form, setForm] = useState({
    default_collection_store: '',
    otp_expiry_minutes: 5,
    otp_length: 6,
    max_otp_attempts: 5,
    worker_poll_interval_seconds: 5,
    require_otp_for_single_payment: true,
    auto_generate_receipt: true,
    require_signatures_for_auto_receipt: true,
    enable_manual_receipt_upload: false,
    cash_officer_visibility_mode: 'SHOW_DISABLED' as 'SHOW_DISABLED' | 'ONLY_ASSIGNED',
    strict_cash_officer_assignment: true,
    allow_main_cash_office_override: true,
    allow_self_signature_setup: true,
    enable_print_all_unsigned_slips: false,
    enable_download_all_signed_slips: false,
    sync_default_store_workers: true,
  });
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen || !settings) return;
    setForm({
      default_collection_store: settings.default_collection_store ? String(settings.default_collection_store) : '',
      otp_expiry_minutes: settings.otp_expiry_minutes ?? 5,
      otp_length: settings.otp_length ?? 6,
      max_otp_attempts: settings.max_otp_attempts ?? 5,
      worker_poll_interval_seconds: settings.worker_poll_interval_seconds ?? 5,
      require_otp_for_single_payment: Boolean(settings.require_otp_for_single_payment),
      auto_generate_receipt: Boolean(settings.auto_generate_receipt),
      require_signatures_for_auto_receipt: Boolean(settings.require_signatures_for_auto_receipt),
      enable_manual_receipt_upload: Boolean(settings.enable_manual_receipt_upload),
      cash_officer_visibility_mode: settings.cash_officer_visibility_mode || 'SHOW_DISABLED',
      strict_cash_officer_assignment: Boolean(settings.strict_cash_officer_assignment),
      allow_main_cash_office_override: settings.allow_main_cash_office_override !== false,
      allow_self_signature_setup: Boolean(settings.allow_self_signature_setup),
      enable_print_all_unsigned_slips: Boolean(settings.enable_print_all_unsigned_slips),
      enable_download_all_signed_slips: Boolean(settings.enable_download_all_signed_slips),
      sync_default_store_workers: true,
    });
    setErrorMsg(null);
  }, [isOpen, settings]);

  if (!isOpen) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setSaving(true);
    setErrorMsg(null);
    try {
      const res = await fetch(`${API_URL}/finance/payment-settings/`, {
        method: 'PATCH',
        headers: {
          Authorization: `Token ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          default_collection_store: form.default_collection_store || null,
          otp_expiry_minutes: Number(form.otp_expiry_minutes),
          otp_length: Number(form.otp_length),
          max_otp_attempts: Number(form.max_otp_attempts),
          worker_poll_interval_seconds: Number(form.worker_poll_interval_seconds),
          require_otp_for_single_payment: form.require_otp_for_single_payment,
          auto_generate_receipt: form.auto_generate_receipt,
          require_signatures_for_auto_receipt: form.require_signatures_for_auto_receipt,
          enable_manual_receipt_upload: form.enable_manual_receipt_upload,
          cash_officer_visibility_mode: form.cash_officer_visibility_mode,
          strict_cash_officer_assignment: form.strict_cash_officer_assignment,
          allow_main_cash_office_override: form.allow_main_cash_office_override,
          allow_self_signature_setup: form.allow_self_signature_setup,
          enable_print_all_unsigned_slips: form.enable_print_all_unsigned_slips,
          enable_download_all_signed_slips: form.enable_download_all_signed_slips,
          sync_default_store_workers: form.sync_default_store_workers,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || JSON.stringify(data));
      }
      onSaved(data);
      onClose();
    } catch (err: any) {
      setErrorMsg(err?.message || 'Failed to update payment settings.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl bg-surface-container border border-outline-variant rounded shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-4 py-3 border-b border-outline-variant bg-surface flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded bg-primary/10 text-primary flex items-center justify-center border border-primary/20">
              <Settings className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-bold text-on-surface">Cash Office &amp; OTP Settings</h3>
              <p className="text-[11px] text-on-surface-variant">
                Configure collection routing, OTP timings, receipt generation &amp; officer visibility
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded hover:bg-surface-container-high text-on-surface-variant"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="p-4 overflow-y-auto space-y-4 text-xs">
          {errorMsg && (
            <div className="rounded border border-error/30 bg-error/10 px-3 py-2 text-error font-medium">
              {errorMsg}
            </div>
          )}

          {/* Main Cash Office / Default Collection Store */}
          <div className="rounded border border-outline-variant bg-surface p-3.5 space-y-2.5">
            <div className="font-bold text-on-surface uppercase tracking-wider text-[11px]">
              Main Cash Office (Default Worker Collection Location)
            </div>
            <div className="space-y-2">
              <label className="block text-[11px] text-on-surface-variant">
                Main Cash Office / Primary Default Store
              </label>
              <select
                value={form.default_collection_store}
                onChange={(e) => setForm({ ...form, default_collection_store: e.target.value })}
                className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
              >
                <option value="">Unset</option>
                {stores.map((s) => (
                  <option key={s.store_id} value={s.store_id}>
                    {s.store_id} — {s.store_name}
                  </option>
                ))}
              </select>
              <label className="flex items-center gap-2 text-[11px] text-on-surface-variant cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.sync_default_store_workers}
                  onChange={(e) => setForm({ ...form, sync_default_store_workers: e.target.checked })}
                  className="rounded border-outline-variant text-primary"
                />
                <span>Migrate all technicians&apos; first store (Main Cash Office) to this store; keep manually added secondary stores intact</span>
              </label>
            </div>
          </div>

          {/* OTP & Polling Timings */}
          <div className="rounded border border-outline-variant bg-surface p-3.5 space-y-3">
            <div className="font-bold text-on-surface uppercase tracking-wider text-[11px]">
              Live OTP &amp; Worker Polling Configuration
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label className="block text-[11px] text-on-surface-variant mb-1">OTP Expiry (mins)</label>
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={form.otp_expiry_minutes}
                  onChange={(e) => setForm({ ...form, otp_expiry_minutes: Number(e.target.value) })}
                  className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface focus:outline-none focus:border-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-on-surface-variant mb-1">OTP Length (digits)</label>
                <input
                  type="number"
                  min={4}
                  max={12}
                  value={form.otp_length}
                  onChange={(e) => setForm({ ...form, otp_length: Number(e.target.value) })}
                  className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface focus:outline-none focus:border-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-on-surface-variant mb-1">Max Bad Attempts</label>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={form.max_otp_attempts}
                  onChange={(e) => setForm({ ...form, max_otp_attempts: Number(e.target.value) })}
                  className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface focus:outline-none focus:border-primary"
                />
              </div>
              <div>
                <label className="block text-[11px] text-on-surface-variant mb-1">Worker Poll (sec)</label>
                <input
                  type="number"
                  min={2}
                  max={120}
                  value={form.worker_poll_interval_seconds}
                  onChange={(e) => setForm({ ...form, worker_poll_interval_seconds: Number(e.target.value) })}
                  className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-1.5 text-xs text-on-surface focus:outline-none focus:border-primary"
                />
              </div>
            </div>
          </div>

          {/* Cash Officer Scoping & Receipt Rules */}
          <div className="rounded border border-outline-variant bg-surface p-3.5 space-y-3">
            <div className="font-bold text-on-surface uppercase tracking-wider text-[11px] flex items-center gap-1.5">
              <ShieldCheck className="w-3.5 h-3.5 text-primary" />
              Scoping, Signatures &amp; Receipt Automation
            </div>

            <div>
              <label className="block text-[11px] text-on-surface-variant mb-1">
                Cash Officer Visibility Mode
              </label>
              <select
                value={form.cash_officer_visibility_mode}
                onChange={(e) =>
                  setForm({
                    ...form,
                    cash_officer_visibility_mode: e.target.value as 'SHOW_DISABLED' | 'ONLY_ASSIGNED',
                  })
                }
                className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
              >
                <option value="SHOW_DISABLED">
                  Show all bundles — disable Pay &amp; Transfer buttons for other Cash Offices
                </option>
                <option value="ONLY_ASSIGNED">
                  Show only bundles assigned to the Cash Officer&apos;s own Cash Offices / transfers
                </option>
              </select>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-1">
              {[
                {
                  key: 'require_otp_for_single_payment',
                  label: 'Require Worker OTP for Cash Settlement',
                },
                {
                  key: 'auto_generate_receipt',
                  label: 'Auto-Generate Signed Receipt on OTP Settlement',
                },
                {
                  key: 'require_signatures_for_auto_receipt',
                  label: 'Require Worker & Cash Officer Signatures',
                },
                {
                  key: 'enable_manual_receipt_upload',
                  label: 'Show Manual Slip Download & Photo Upload',
                },
                {
                  key: 'strict_cash_officer_assignment',
                  label: 'Enforce Assigned Cash Officer & Store Access',
                },
                {
                  key: 'allow_main_cash_office_override',
                  label: 'Allow Main Cash Office to Override Transfers & Pay Directly',
                },
                {
                  key: 'allow_self_signature_setup',
                  label: 'Allow Self-Service Signature Upload / Update',
                },
                {
                  key: 'enable_print_all_unsigned_slips',
                  label: 'Print All Slips (Not Signed Slip)',
                },
                {
                  key: 'enable_download_all_signed_slips',
                  label: 'All Signed Slips',
                },
              ].map((opt) => (
                <label
                  key={opt.key}
                  className="flex items-center gap-2 p-2 rounded border border-outline-variant/60 bg-surface-container-low cursor-pointer hover:bg-surface-container-high/50"
                >
                  <input
                    type="checkbox"
                    checked={(form as any)[opt.key]}
                    onChange={(e) => setForm({ ...form, [opt.key]: e.target.checked })}
                    className="rounded border-outline-variant text-primary shrink-0"
                  />
                  <span className="text-[11px] text-on-surface font-medium">{opt.label}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-outline-variant">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded border border-outline-variant bg-surface text-on-surface-variant hover:text-on-surface text-xs font-medium"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded bg-primary text-on-primary text-xs font-semibold hover:opacity-95 disabled:opacity-50"
            >
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
              {saving ? 'Saving...' : 'Save Policy Settings'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
