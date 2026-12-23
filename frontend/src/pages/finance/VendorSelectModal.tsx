import React, { useEffect, useMemo, useState } from 'react';
import { Building2, Loader2, Pencil, Plus, X } from 'lucide-react';
import { SearchableSelect, type SelectOption } from '../../components/SearchableSelect';

const UPPER_WORDS = new Set([
  'LLC', 'WLL', 'KSC', 'KSCC', 'KSCP', 'KSCK', 'FZE', 'FZC', 'FZCO', 'LTD', 'PLC',
  'UAE', 'KSA', 'USA', 'UK', 'AC', 'HVAC', 'IT', 'MEP', 'CCTV', 'LED', 'GCC',
]);
const LOWER_WORDS = new Set(['and', 'of', 'for', 'the', 'in', 'on', 'at', 'to', 'by', 'with', '&']);

/**
 * Title-case a vendor name while it is typed: 'GULF pipes trading co w.l.l' -> 'Gulf Pipes Trading Co W.L.L'.
 * Only letter case changes (spacing is kept, so the caret stays put); the server trims spaces on save.
 * Kept in step with beautify_vendor_name in backend/apps/finance/models.py.
 */
export const beautifyVendorName = (text: string): string => {
  let wordIndex = 0;
  return text
    .split(/(\s+)/)
    .map(part => {
      if (!part || /^\s+$/.test(part)) return part;
      const index = wordIndex++;
      const bare = part.replace(/[.,]/g, '');
      if (/\./.test(part.replace(/^\.+|\.+$/g, '')) || UPPER_WORDS.has(bare.toUpperCase())) return part.toUpperCase();
      if (index > 0 && LOWER_WORDS.has(part.toLowerCase())) return part.toLowerCase();
      return part.replace(/[A-Za-z0-9]+/g, w => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase());
    })
    .join('');
};

export interface VendorItem {
  vendor_id: number;
  vendor_name: string;
  phone?: string;
}

const inputClass =
  'w-full bg-surface-container border border-outline text-on-surface text-xs rounded px-3 py-2 focus:outline-none focus:border-primary';
const secondaryBtn =
  'border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded disabled:opacity-50';
const primaryBtn =
  'bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3 py-2 rounded flex items-center gap-2 disabled:opacity-50';

const apiError = (data: any, fallback: string) =>
  data?.vendor_name?.[0] || data?.phone?.[0] || data?.detail || fallback;

interface VendorPickerProps {
  API_URL: string;
  token: string;
  /** Selected vendor id ('' when none). */
  value: string;
  onChange: (vendorId: string, vendor: VendorItem | null) => void;
  disabled?: boolean;
  /** True while an add/edit form is open or saving, so a parent can hold its own submit. */
  onBusyChange?: (busy: boolean) => void;
}

/**
 * Required vendor field for Credit Bills: pick a vendor, add a new one on the spot,
 * or correct the selected vendor's name/phone. Used by the credit dialog and the edit form.
 */
export const VendorPicker: React.FC<VendorPickerProps> = ({ API_URL, token, value, onChange, disabled, onBusyChange }) => {
  const [vendors, setVendors] = useState<VendorItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<'idle' | 'add' | 'edit'>('idle');
  const [formName, setFormName] = useState('');
  const [formPhone, setFormPhone] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetch(`${API_URL}/finance/vendors/`, { headers: { Authorization: `Token ${token}` } })
      .then(async res => {
        if (!res.ok) throw new Error('Could not load vendors.');
        const data = await res.json();
        if (!cancelled) setVendors(Array.isArray(data) ? data : data?.results || []);
      })
      .catch(err => !cancelled && setError(err.message || 'Could not load vendors.'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [API_URL, token]);

  useEffect(() => {
    onBusyChange?.(mode !== 'idle' || saving);
  }, [mode, saving, onBusyChange]);

  const options: SelectOption[] = useMemo(
    () => vendors.map(v => ({ value: v.vendor_id, label: v.phone ? `${v.vendor_name} (${v.phone})` : v.vendor_name })),
    [vendors],
  );
  const selectedVendor = vendors.find(v => String(v.vendor_id) === value) || null;

  const openForm = (next: 'add' | 'edit') => {
    setError(null);
    setFormName(next === 'edit' && selectedVendor ? selectedVendor.vendor_name : '');
    setFormPhone(next === 'edit' && selectedVendor ? selectedVendor.phone || '' : '');
    setMode(next);
  };

  const handleSave = async () => {
    const name = beautifyVendorName(formName.trim().replace(/\s+/g, ' '));
    if (!name) {
      setError('Enter the vendor name.');
      return;
    }
    const isEdit = mode === 'edit' && selectedVendor;
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(
        isEdit ? `${API_URL}/finance/vendors/${selectedVendor!.vendor_id}/` : `${API_URL}/finance/vendors/`,
        {
          method: isEdit ? 'PATCH' : 'POST',
          headers: { Authorization: `Token ${token}`, 'Content-Type': 'application/json' },
          body: JSON.stringify({ vendor_name: name, phone: formPhone.trim() }),
        },
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiError(data, isEdit ? 'Could not update the vendor.' : 'Could not add the vendor.'));
      const saved: VendorItem = data;
      setVendors(prev =>
        [...prev.filter(v => v.vendor_id !== saved.vendor_id), saved].sort((a, b) => a.vendor_name.localeCompare(b.vendor_name)),
      );
      onChange(String(saved.vendor_id), saved);
      setMode('idle');
    } catch (err: any) {
      setError(err.message || 'Could not save the vendor.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-2">
      <SearchableSelect
        value={value}
        onChange={val => {
          setError(null);
          onChange(val, vendors.find(v => String(v.vendor_id) === val) || null);
        }}
        options={options}
        loading={loading}
        disabled={disabled || loading || saving || mode !== 'idle'}
        placeholder={loading ? 'Loading vendors...' : options.length ? 'Select vendor...' : 'No vendors yet - add one below'}
        required
      />

      {mode === 'idle' ? (
        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={() => openForm('add')}
            disabled={disabled || loading}
            className="text-xs font-medium text-primary hover:underline flex items-center gap-1 disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" />
            Add
          </button>
          {selectedVendor && (
            <button
              type="button"
              onClick={() => openForm('edit')}
              disabled={disabled}
              className="text-xs font-medium text-primary hover:underline flex items-center gap-1 disabled:opacity-50"
            >
              <Pencil className="w-3.5 h-3.5" />
              Edit
            </button>
          )}
        </div>
      ) : (
        <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2">
          <p className="text-xs font-medium text-on-surface">{mode === 'edit' ? 'Edit vendor' : 'New vendor'}</p>
          {mode === 'edit' && (
            <p className="text-xs text-on-surface-variant">Changes apply to every Credit Bill that uses this vendor.</p>
          )}
          <input
            autoFocus
            value={formName}
            onChange={e => {
              // Re-case as the user types, keeping the caret where it was.
              const input = e.target;
              const { selectionStart, selectionEnd } = input;
              setFormName(beautifyVendorName(input.value));
              requestAnimationFrame(() => {
                if (document.activeElement === input && selectionStart !== null) {
                  input.setSelectionRange(selectionStart, selectionEnd);
                }
              });
            }}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault();
                handleSave();
              }
            }}
            autoCapitalize="words"
            spellCheck={false}
            placeholder="Vendor name *"
            maxLength={150}
            className={inputClass}
            disabled={saving}
          />
          <input
            value={formPhone}
            onChange={e => setFormPhone(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault();
                handleSave();
              }
            }}
            placeholder="Phone (optional)"
            maxLength={30}
            className={inputClass}
            disabled={saving}
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setMode('idle');
                setError(null);
              }}
              disabled={saving}
              className={secondaryBtn}
            >
              Cancel
            </button>
            <button type="button" onClick={handleSave} disabled={saving || !formName.trim()} className={primaryBtn}>
              {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : mode === 'edit' ? <Pencil className="w-4 h-4" /> : <Plus className="w-4 h-4" />}
              <span>{mode === 'edit' ? 'Save vendor' : 'Add vendor'}</span>
            </button>
          </div>
        </div>
      )}

      {error && <p className="text-xs text-error">{error}</p>}
    </div>
  );
};

export interface VendorPromptRequest {
  title: string;
  description: string;
  confirmLabel: string;
  /** Pre-selected vendor, e.g. when the expense already had one. */
  initialVendorId?: number | null;
}

interface VendorSelectModalProps extends VendorPromptRequest {
  API_URL: string;
  token: string;
  onCancel: () => void;
  onConfirm: (vendor: VendorItem) => void;
}

/**
 * Asks which vendor a Credit Bill is owed to. A vendor is required to move an expense to
 * Credit Bills; a missing vendor can be added (or a wrong name corrected) without leaving the dialog.
 */
export const VendorSelectModal: React.FC<VendorSelectModalProps> = ({
  API_URL,
  token,
  title,
  description,
  confirmLabel,
  initialVendorId,
  onCancel,
  onConfirm,
}) => {
  const [selectedId, setSelectedId] = useState<string>(initialVendorId ? String(initialVendorId) : '');
  const [selectedVendor, setSelectedVendor] = useState<VendorItem | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && !busy && onCancel();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onCancel, busy]);

  return (
    <div className="fixed inset-0 z-130 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4" onClick={() => !busy && onCancel()}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="vendor-select-title"
        className="bg-surface-container rounded border border-outline-variant max-w-md w-full shadow-2xl text-on-surface"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 p-4 border-b border-outline-variant">
          <div className="flex items-start gap-2.5">
            <Building2 className="w-4 h-4 mt-0.5 text-primary shrink-0" />
            <div>
              <h3 id="vendor-select-title" className="text-sm font-semibold text-on-surface">{title}</h3>
              <p className="text-xs text-on-surface-variant mt-0.5">{description}</p>
            </div>
          </div>
          <button type="button" onClick={onCancel} disabled={busy} className="text-on-surface-variant hover:text-on-surface disabled:opacity-50" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-1.5">
          <label className="text-xs font-medium text-on-surface-variant">
            Vendor <span className="text-error">*</span>
          </label>
          <VendorPicker
            API_URL={API_URL}
            token={token}
            value={selectedId}
            onChange={(id, vendor) => {
              setSelectedId(id);
              setSelectedVendor(vendor);
            }}
            onBusyChange={setBusy}
          />
        </div>

        <div className="flex justify-end gap-2 p-4 border-t border-outline-variant">
          <button type="button" onClick={onCancel} disabled={busy} className={secondaryBtn}>
            Cancel
          </button>
          <button
            type="button"
            onClick={() => selectedId && onConfirm(selectedVendor || { vendor_id: Number(selectedId), vendor_name: '' })}
            disabled={!selectedId || busy}
            title={!selectedId ? 'Select a vendor first' : undefined}
            className={primaryBtn}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};
