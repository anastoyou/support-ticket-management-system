import React, { useEffect, useMemo, useState } from 'react';
import { Building2, Loader2, Plus, X } from 'lucide-react';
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
 * Credit Bills; a missing vendor can be added on the spot without leaving the dialog.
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
  const [vendors, setVendors] = useState<VendorItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<string>(initialVendorId ? String(initialVendorId) : '');
  const [error, setError] = useState<string | null>(null);

  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPhone, setNewPhone] = useState('');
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
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && !saving && onCancel();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onCancel, saving]);

  const options: SelectOption[] = useMemo(
    () => vendors.map(v => ({ value: v.vendor_id, label: v.phone ? `${v.vendor_name} (${v.phone})` : v.vendor_name })),
    [vendors],
  );
  const selectedVendor = vendors.find(v => String(v.vendor_id) === selectedId) || null;

  const handleAddVendor = async () => {
    const name = newName.trim();
    if (!name) {
      setError('Enter the vendor name.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/finance/vendors/`, {
        method: 'POST',
        headers: { Authorization: `Token ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ vendor_name: beautifyVendorName(name.replace(/\s+/g, ' ')), phone: newPhone.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg = data?.vendor_name?.[0] || data?.phone?.[0] || data?.detail || 'Could not add the vendor.';
        throw new Error(msg);
      }
      const created: VendorItem = data;
      setVendors(prev => [...prev, created].sort((a, b) => a.vendor_name.localeCompare(b.vendor_name)));
      setSelectedId(String(created.vendor_id));
      setAdding(false);
      setNewName('');
      setNewPhone('');
    } catch (err: any) {
      setError(err.message || 'Could not add the vendor.');
    } finally {
      setSaving(false);
    }
  };

  const inputClass =
    'w-full bg-surface-container border border-outline text-on-surface text-xs rounded px-3 py-2 focus:outline-none focus:border-primary';

  return (
    <div className="fixed inset-0 z-130 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4" onClick={() => !saving && onCancel()}>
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
          <button type="button" onClick={onCancel} disabled={saving} className="text-on-surface-variant hover:text-on-surface disabled:opacity-50" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3">
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-on-surface-variant">
              Vendor <span className="text-error">*</span>
            </label>
            <SearchableSelect
              value={selectedId}
              onChange={val => {
                setSelectedId(val);
                setError(null);
              }}
              options={options}
              loading={loading}
              disabled={loading || saving}
              placeholder={loading ? 'Loading vendors...' : options.length ? 'Select vendor...' : 'No vendors yet - add one below'}
              required
            />
          </div>

          {adding ? (
            <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2">
              <p className="text-xs font-medium text-on-surface">New vendor</p>
              <input
                autoFocus
                value={newName}
                onChange={e => {
                  // Re-case as the user types, keeping the caret where it was.
                  const input = e.target;
                  const { selectionStart, selectionEnd } = input;
                  setNewName(beautifyVendorName(input.value));
                  requestAnimationFrame(() => {
                    if (document.activeElement === input && selectionStart !== null) {
                      input.setSelectionRange(selectionStart, selectionEnd);
                    }
                  });
                }}
                autoCapitalize="words"
                spellCheck={false}
                onKeyDown={e => e.key === 'Enter' && handleAddVendor()}
                placeholder="Vendor name *"
                maxLength={150}
                className={inputClass}
                disabled={saving}
              />
              <input
                value={newPhone}
                onChange={e => setNewPhone(e.target.value)}
                onKeyDown={e => e.key === 'Enter' && handleAddVendor()}
                placeholder="Phone (optional)"
                maxLength={30}
                className={inputClass}
                disabled={saving}
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setAdding(false);
                    setError(null);
                  }}
                  disabled={saving}
                  className="border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleAddVendor}
                  disabled={saving || !newName.trim()}
                  className="bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3 py-2 rounded flex items-center gap-2 disabled:opacity-50"
                >
                  {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />}
                  <span>Add vendor</span>
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                setAdding(true);
                setError(null);
              }}
              disabled={loading}
              className="text-xs font-medium text-primary hover:underline flex items-center gap-1 disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              Add new vendor
            </button>
          )}

          {error && <p className="text-xs text-error">{error}</p>}
        </div>

        <div className="flex justify-end gap-2 p-4 border-t border-outline-variant">
          <button
            type="button"
            onClick={onCancel}
            disabled={saving}
            className="border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => selectedVendor && onConfirm(selectedVendor)}
            disabled={!selectedVendor || saving || adding}
            title={!selectedVendor ? 'Select a vendor first' : undefined}
            className="bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3 py-2 rounded flex items-center gap-2 disabled:opacity-50"
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};
