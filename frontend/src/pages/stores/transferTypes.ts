export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

/** Fired on window after any transfer request is created / approved / rejected / cancelled. */
export const TRANSFER_REQUESTS_UPDATED = 'transfer-requests-updated';

export type TransferStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'CANCELLED';

export interface StoreBrief {
  store_id: string;
  store_name: string;
  short_code?: string | null;
  area?: string | null;
}

export interface UserBrief {
  user_id: number;
  full_name: string;
  employee_no: string | null;
  username: string;
}

export interface TransferRequest {
  request_id: number;
  requester: UserBrief;
  status: TransferStatus;
  reason: string | null;
  admin_remarks: string | null;
  modified_by_admin: boolean;
  reviewed_by: UserBrief | null;
  reviewed_at: string | null;
  created_at: string;
  previous_store: StoreBrief | null;
  previous_accessible_stores: StoreBrief[];
  current_store: StoreBrief | null;
  current_accessible_stores: StoreBrief[];
  requested_store: StoreBrief | null;
  requested_accessible_stores: StoreBrief[];
  requested_store_current_manager: UserBrief | null;
}

export interface StoreOption {
  store_id: string;
  store_name: string;
  active?: boolean;
  area?: { area_id: number; area_name: string } | null;
  manager?: { user_id: number; full_name: string } | null;
}

export const STATUS_CHIP: Record<TransferStatus, string> = {
  PENDING: 'text-tertiary bg-tertiary-fixed',
  APPROVED: 'text-on-primary-fixed-variant bg-primary-fixed',
  REJECTED: 'text-on-error-container bg-error-container',
  CANCELLED: 'text-on-surface-variant bg-surface-container-high',
};

export const notifyTransferRequestsUpdated = () =>
  window.dispatchEvent(new CustomEvent(TRANSFER_REQUESTS_UPDATED));

export const extractError = async (res: Response, fallback: string): Promise<string> => {
  try {
    const data = await res.json();
    if (typeof data === 'string') return data;
    if (data.detail) return data.detail;
    if (Array.isArray(data.non_field_errors)) return data.non_field_errors.join(' ');
    const first = Object.values(data)[0];
    if (Array.isArray(first)) return String(first[0]);
    if (first) return String(first);
  } catch {
    // ignore
  }
  return fallback;
};

export const formatDate = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '—';

export interface AssignmentSide {
  store: StoreBrief | null;
  access: StoreBrief[];
}

/** Final access the backend will apply: requested access plus the managed store. */
export const effectiveAccess = (store: StoreBrief | null, access: StoreBrief[]): StoreBrief[] => {
  if (!store || access.some((s) => s.store_id === store.store_id)) return access;
  return [store, ...access];
};

/** "Old" side: live assignment while pending, snapshot once decided. */
export const oldSideOf = (r: TransferRequest): AssignmentSide =>
  r.status === 'PENDING'
    ? { store: r.current_store, access: r.current_accessible_stores }
    : { store: r.previous_store, access: r.previous_accessible_stores };

export const newSideOf = (r: TransferRequest): AssignmentSide => {
  const store = r.requested_store ?? (r.status === 'PENDING' ? r.current_store : r.previous_store);
  return { store, access: effectiveAccess(store, r.requested_accessible_stores) };
};

export const toBrief = (s: StoreOption): StoreBrief => ({
  store_id: s.store_id,
  store_name: s.store_name,
  area: s.area?.area_name ?? null,
});



/* ---------- Mobile helpers ---------- */

/** 16px on phones so iOS Safari does not zoom on focus; DESIGN.md text-xs from sm up. */
export const MOBILE_INPUT_TEXT = 'text-base sm:text-xs';

export const BTN_PRIMARY = 'bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3 py-2.5 sm:py-2 rounded flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer';
export const BTN_SECONDARY = 'border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2.5 sm:py-2 rounded flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer';
export const BTN_DESTRUCTIVE = 'bg-error hover:bg-error-container text-on-error hover:text-on-error-container text-xs font-medium px-3 py-2.5 sm:py-2 rounded flex items-center justify-center gap-2 disabled:opacity-50 cursor-pointer';
