import React, { useMemo, useState } from 'react';
import { ArrowRight, Building2, Check, Search, Store as StoreIcon, X } from 'lucide-react';
import type { StoreBrief, StoreOption } from './transferTypes';
import { MOBILE_INPUT_TEXT } from './transferTypes';
import type { AssignmentSide } from './transferTypes';

/* ---------- Store chips ---------- */

type ChipTone = 'neutral' | 'added' | 'removed';

const CHIP_TONE: Record<ChipTone, string> = {
  neutral: 'bg-surface-container text-on-surface border-outline-variant',
  added: 'bg-primary-fixed text-on-primary-fixed-variant border-primary-fixed-dim',
  removed: 'bg-error-container text-on-error-container border-error-container line-through',
};

const StoreChip: React.FC<{ store: StoreBrief; tone?: ChipTone }> = ({ store, tone = 'neutral' }) => (
  <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border text-[11px] font-medium max-w-full ${CHIP_TONE[tone]}`}>
    <Building2 className="w-3 h-3 shrink-0" />
    <span className="truncate">{store.store_name}</span>
  </span>
);

/* ---------- Side-by-side old vs new ---------- */

const CHIP_LIMIT = 4;

const AssignmentColumn: React.FC<{
  label: string;
  side: AssignmentSide;
  other: AssignmentSide;
  variant: 'old' | 'new';
}> = ({ label, side, other, variant }) => {
  const [showAll, setShowAll] = useState(false);
  const otherIds = new Set(other.access.map((s) => s.store_id));
  const storeChanged = (side.store?.store_id ?? null) !== (other.store?.store_id ?? null);
  const highlight = variant === 'new' && storeChanged;

  // Changed stores first, so the difference is visible even when collapsed.
  const sorted = [...side.access].sort(
    (a, b) => Number(otherIds.has(a.store_id)) - Number(otherIds.has(b.store_id)));
  const visible = showAll ? sorted : sorted.slice(0, CHIP_LIMIT);
  const hidden = sorted.length - visible.length;

  return (
    <div className={`min-w-0 p-2 sm:p-3 rounded border ${variant === 'new' ? 'border-primary/40 bg-primary/5' : 'border-outline-variant bg-surface-container-low'}`}>
      <div className={`text-[10px] font-semibold uppercase tracking-wider mb-1 sm:mb-1.5 ${variant === 'new' ? 'text-primary' : 'text-on-surface-variant'}`}>{label}</div>

      <div className="flex items-start gap-1.5 mb-2 sm:mb-2.5">
        <StoreIcon className={`w-3.5 h-3.5 mt-0.5 shrink-0 ${highlight ? 'text-primary' : 'text-on-surface-variant'}`} />
        <div className="min-w-0">
          <div className={`text-xs font-semibold leading-snug wrap-break-word ${highlight ? 'text-primary' : 'text-on-surface'}`}>
            {side.store ? side.store.store_name : <span className="font-normal italic text-on-surface-variant">No store</span>}
          </div>
          {side.store?.area && <div className="text-[10px] text-on-surface-variant truncate">{side.store.area}</div>}
        </div>
      </div>

      <div className="text-[10px] text-on-surface-variant mb-1">Access ({side.access.length})</div>
      <div className="flex flex-wrap gap-1">
        {side.access.length === 0 && <span className="text-[11px] italic text-on-surface-variant">None</span>}
        {visible.map((s) => {
          const inOther = otherIds.has(s.store_id);
          const tone: ChipTone = inOther ? 'neutral' : variant === 'new' ? 'added' : 'removed';
          return <StoreChip key={s.store_id} store={s} tone={tone} />;
        })}
        {(hidden > 0 || showAll) && sorted.length > CHIP_LIMIT && (
          <button type="button" onClick={() => setShowAll((v) => !v)}
            className="px-1.5 py-0.5 rounded text-[11px] font-medium text-primary hover:bg-primary/10 cursor-pointer">
            {showAll ? 'Show less' : `+${hidden} more`}
          </button>
        )}
      </div>
    </div>
  );
};

/** Old and New always sit side by side (two columns, also on phones). */
export const AssignmentCompare: React.FC<{ oldSide: AssignmentSide; newSide: AssignmentSide; oldLabel?: string; newLabel?: string }> = ({
  oldSide, newSide, oldLabel = 'Old', newLabel = 'New',
}) => (
  <div className="relative grid grid-cols-2 gap-1.5 sm:gap-3">
    <AssignmentColumn label={oldLabel} side={oldSide} other={newSide} variant="old" />
    <AssignmentColumn label={newLabel} side={newSide} other={oldSide} variant="new" />
    <div className="pointer-events-none absolute left-1/2 top-2 sm:top-3 -translate-x-1/2 w-4 h-4 sm:w-5 sm:h-5 rounded-full border border-outline-variant bg-surface-container flex items-center justify-center">
      <ArrowRight className="w-3 h-3 text-on-surface-variant" />
    </div>
  </div>
);

/* ---------- Plain-language summary (simple mobile view) ---------- */

const names = (list: StoreBrief[]) => list.map((s) => s.store_name).join(', ');

/** "Move: A → B", "Add access: …", "Remove access: …" — easy to read on a phone. */
export const ChangeSummary: React.FC<{ oldSide: AssignmentSide; newSide: AssignmentSide }> = ({ oldSide, newSide }) => {
  const oldIds = new Set(oldSide.access.map((s) => s.store_id));
  const newIds = new Set(newSide.access.map((s) => s.store_id));
  const added = newSide.access.filter((s) => !oldIds.has(s.store_id));
  const removed = oldSide.access.filter((s) => !newIds.has(s.store_id));
  const moved = (oldSide.store?.store_id ?? null) !== (newSide.store?.store_id ?? null);

  return (
    <ul className="flex flex-col divide-y divide-outline-variant rounded border border-outline-variant bg-surface-container-low">
      <li className="flex items-start gap-2.5 p-2.5">
        <StoreIcon className="w-4 h-4 mt-0.5 shrink-0 text-primary" />
        <div className="min-w-0 text-xs">
          <div className="text-on-surface-variant">{moved ? 'Move store' : 'Store'}</div>
          {moved ? (
            <div className="font-semibold text-on-surface wrap-break-word">
              <span className="text-on-surface-variant font-normal">{oldSide.store?.store_name ?? 'No store'}</span>
              <ArrowRight className="inline w-3.5 h-3.5 mx-1 -mt-0.5 text-primary" />
              {newSide.store?.store_name ?? 'No store'}
            </div>
          ) : (
            <div className="font-semibold text-on-surface wrap-break-word">{newSide.store?.store_name ?? 'No store'} <span className="font-normal text-on-surface-variant">(no change)</span></div>
          )}
        </div>
      </li>
      {added.length > 0 && (
        <li className="flex items-start gap-2.5 p-2.5">
          <span className="w-4 h-4 mt-0.5 shrink-0 rounded bg-primary text-on-primary text-xs font-bold flex items-center justify-center leading-none">+</span>
          <div className="min-w-0 text-xs">
            <div className="text-on-surface-variant">Add access ({added.length})</div>
            <div className="font-medium text-on-surface wrap-break-word">{names(added)}</div>
          </div>
        </li>
      )}
      {removed.length > 0 && (
        <li className="flex items-start gap-2.5 p-2.5">
          <span className="w-4 h-4 mt-0.5 shrink-0 rounded bg-error text-on-error text-xs font-bold flex items-center justify-center leading-none">−</span>
          <div className="min-w-0 text-xs">
            <div className="text-on-surface-variant">Remove access ({removed.length})</div>
            <div className="font-medium text-on-surface wrap-break-word">{names(removed)}</div>
          </div>
        </li>
      )}
      {added.length === 0 && removed.length === 0 && (
        <li className="p-2.5 text-xs text-on-surface-variant">Store access: no change ({newSide.access.length} stores)</li>
      )}
    </ul>
  );
};

/* ---------- Multi-select store picker ---------- */

export const StoreMultiSelect: React.FC<{
  stores: StoreOption[];
  value: string[];
  onChange: (ids: string[]) => void;
  lockedId?: string | null;
  disabled?: boolean;
}> = ({ stores, value, onChange, lockedId, disabled }) => {
  const [query, setQuery] = useState('');
  const selected = useMemo(() => new Set(value), [value]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return stores;
    return stores.filter((s) =>
      s.store_name.toLowerCase().includes(q) ||
      s.store_id.toLowerCase().includes(q) ||
      (s.area?.area_name || '').toLowerCase().includes(q));
  }, [stores, query]);

  const toggle = (id: string) => {
    if (disabled || id === lockedId) return;
    onChange(selected.has(id) ? value.filter((v) => v !== id) : [...value, id]);
  };

  const byId = useMemo(() => new Map(stores.map((s) => [s.store_id, s])), [stores]);

  return (
    <div className={`border border-outline rounded bg-surface-container ${disabled ? 'opacity-60' : ''}`}>
      {value.length > 0 && (
        <div className="flex flex-wrap gap-1 p-1.5 sm:p-2 border-b border-outline-variant">
          {value.map((id) => {
            const s = byId.get(id);
            if (!s) return null;
            const locked = id === lockedId;
            return (
              <span key={id} className="inline-flex items-center gap-1 pl-2 pr-0.5 py-0.5 rounded bg-primary-fixed text-on-primary-fixed-variant text-[11px] font-medium max-w-full">
                <span className="truncate">{s.store_name}</span>
                {locked ? (
                  <span className="text-[9px] uppercase tracking-wider px-1 opacity-80">managed</span>
                ) : (
                  <button type="button" onClick={() => toggle(id)} disabled={disabled}
                    className="p-1 rounded hover:bg-primary-fixed-dim cursor-pointer" aria-label={`Remove ${s.store_name}`}>
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </span>
            );
          })}
        </div>
      )}
      <div className="relative border-b border-outline-variant">
        <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-on-surface-variant" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search stores..."
          disabled={disabled}
          className={`w-full bg-transparent text-on-surface ${MOBILE_INPUT_TEXT} pl-8 pr-3 py-2.5 sm:py-2 focus:outline-none`}
        />
      </div>
      <ul className="max-h-64 sm:max-h-56 overflow-y-auto overscroll-contain scrollbar-thin py-1">
        {filtered.length === 0 && (
          <li className="px-3 py-3 text-xs text-on-surface-variant text-center">No stores match "{query}"</li>
        )}
        {filtered.map((s) => {
          const checked = selected.has(s.store_id);
          const locked = s.store_id === lockedId;
          return (
            <li key={s.store_id}>
              <button
                type="button"
                onClick={() => toggle(s.store_id)}
                disabled={disabled || locked}
                className="w-full flex items-center gap-2 sm:gap-2.5 px-2.5 sm:px-3 py-2 sm:py-1.5 text-left text-xs hover:bg-surface-container-high active:bg-surface-container-high disabled:cursor-not-allowed cursor-pointer"
              >
                <span className={`w-4 h-4 sm:w-3.5 sm:h-3.5 rounded border flex items-center justify-center shrink-0 ${checked ? 'bg-primary border-primary text-on-primary' : 'border-outline'}`}>
                  {checked && <Check className="w-3 h-3" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-on-surface">{s.store_name}</span>
                  {s.area?.area_name && <span className="block sm:hidden text-[10px] text-on-surface-variant truncate">{s.area.area_name}</span>}
                </span>
                {s.area?.area_name && <span className="hidden sm:block ml-auto text-[10px] text-on-surface-variant truncate max-w-[40%]">{s.area.area_name}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
};

/* ---------- Skeleton ---------- */

export const SkeletonBlock: React.FC<{ className?: string }> = ({ className = '' }) => (
  <div className={`rounded bg-outline-variant animate-pulse ${className}`} />
);

export const RequestCardSkeleton: React.FC = () => (
  <div className="p-2.5 sm:p-4 rounded border border-outline-variant bg-surface-container space-y-3">
    <div className="flex justify-between gap-2">
      <SkeletonBlock className="h-4 w-2/3 max-w-48" />
      <SkeletonBlock className="h-4 w-16" />
    </div>
    <div className="grid grid-cols-2 gap-2">
      <SkeletonBlock className="h-28 flex-1" />
      <SkeletonBlock className="h-28 flex-1" />
    </div>
  </div>
);
