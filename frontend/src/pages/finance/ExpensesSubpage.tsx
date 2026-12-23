import React, { useState, useEffect, useMemo, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Receipt, PlusCircle, Trash2, X, AlertCircle, Loader2, FileText, Eye, CheckCircle2, Building2, Calendar, DollarSign, User, Paperclip, Upload, RotateCcw, RotateCw, Image as ImageIcon, ShieldCheck, Headphones, Video, Check, ChevronDown, ChevronRight, MessageSquare, Ticket, ExternalLink, Pencil, SlidersHorizontal, Rows3, ChevronsUp, RefreshCw, Plus, ArrowUpDown, ArrowUp, ArrowDown, Send, CreditCard,
  MoveHorizontal
} from 'lucide-react';
import type { ExpenseItem, ApprovalInstanceItem, ApprovalStepInfo } from './types';
import { isCashOfficeRoleUser, isOfficeAdminOrAdminUser } from './types';
import { resolveRemarkOnExpenseTypeChange } from './expenseStatus';
import { AiRemarkBadge, AiRemarkHover, AiOriginalRemark } from './AiRemarkBadge';
import { VendorPicker, VendorSelectModal, type VendorItem, type VendorPromptRequest } from './VendorSelectModal';
import { ApprovalsSubpage, type ApprovalsSubpageProps } from './ApprovalsSubpage';
import { MediaPreviewModal, MediaGrid, getMediaUrl, AvatarCircle, isImage, isAudio, isVideo, type Media } from '../ticket/TicketsTypesAndComponents';

interface PendingMediaItem {
  id: string;
  file: File;
  previewUrl: string;
  rotation: number;
}
import { Pagination } from './Pagination';
import { SearchableSelect, type SelectOption } from '../../components/SearchableSelect';
import Can from '../../hooks/Can';
import { usePermission } from '../../hooks/usePermission';
import { confirmPopup } from '../../components/tailgrids/core/ConfirmationPopup';

// Inline (double-click) editing of expense table cells
type InlineEditField = 'category' | 'remarks' | 'worker' | 'expense_date' | 'amount';
const INLINE_EDIT_PERMISSIONS = ['finance.change_expense', 'maintenance.change_my_expence', 'accounts.change_others_expence'];
const INLINE_EDIT_LABELS: Record<InlineEditField, string> = {
  category: 'Category',
  remarks: 'Remarks',
  worker: 'Worker',
  expense_date: 'Date',
  amount: 'Amount (KD)',
};

interface ExpensesSubpageProps {
  expenses: ExpenseItem[];
  filteredExpenses?: ExpenseItem[];
  loading: boolean;
  submitting: boolean;
  renderStatusBadge: (status: string, isActionableForMe?: boolean, stepName?: string, hasCurrentUserApproved?: boolean) => React.ReactNode;
  showCreateExpenseModal: boolean;
  setShowCreateExpenseModal: (show: boolean) => void;
  handleCreateExpense: (formData: any) => Promise<void>;
  setSelectedTicketForModal: (ticket: any) => void;
  setPreviewMediaUrl: (media: { url: string; title: string } | null) => void;
  token: string;
  currentUser: any;
  API_URL: string;
  approvalsProps?: ApprovalsSubpageProps;
  ledgerBatches?: any[];
  onRefresh?: () => Promise<any> | void;
  currentPage?: number;
  totalItems?: number;
  itemsPerPage?: number;
  onPageChange?: (page: number) => void;
  onItemsPerPageChange?: (num: number) => void;
  serverTotalAmount?: number;
  serverApprovedCount?: number;
  serverPendingCount?: number;
  serverUnclaimedCount?: number;
  isSyncingNewExpense?: boolean;
  syncingExpenseInfo?: any;
  sortField?: string;
  sortDirection?: 'asc' | 'desc';
  onSortChange?: (field: string, direction: 'asc' | 'desc') => void;
}

export const formatToDdMmYyyy = (dateStr?: string | null): string => {
  if (!dateStr) return '';
  try {
    const raw = String(dateStr).trim();
    const datePart = raw.split('T')[0];
    const parts = datePart.split('-');
    if (parts.length === 3 && parts[0].length === 4) {
      const [year, month, day] = parts;
      return `${day}-${month}-${year}`;
    }
    const d = new Date(raw);
    if (!isNaN(d.getTime())) {
      const day = String(d.getDate()).padStart(2, '0');
      const month = String(d.getMonth() + 1).padStart(2, '0');
      const year = d.getFullYear();
      return `${day}-${month}-${year}`;
    }
    return raw;
  } catch {
    return dateStr || '';
  }
};

export const ExpensesSubpage: React.FC<ExpensesSubpageProps> = ({
  expenses,
  filteredExpenses = expenses,
  loading,
  submitting,
  renderStatusBadge,
  showCreateExpenseModal,
  setShowCreateExpenseModal,
  handleCreateExpense,
  setSelectedTicketForModal,
  setPreviewMediaUrl,
  token,
  currentUser,
  API_URL,
  approvalsProps,
  ledgerBatches: propLedgerBatches,
  onRefresh,
  currentPage: propCurrentPage,
  totalItems: propTotalItems,
  itemsPerPage: propItemsPerPage,
  onPageChange: propOnPageChange,
  onItemsPerPageChange: propOnItemsPerPageChange,
  serverTotalAmount: propServerTotalAmount,
  serverApprovedCount,
  serverPendingCount,
  serverUnclaimedCount,
  isSyncingNewExpense: propIsSyncingNewExpense = false,
  syncingExpenseInfo: propSyncingExpenseInfo = null,
  sortField: propSortField,
  sortDirection: propSortDirection,
  onSortChange: propOnSortChange
}) => {
  // Skeleton loader syncing state for instant feedback on new expense creation
  const [localIsSyncing, setLocalIsSyncing] = useState<boolean>(false);
  const [localSyncingInfo, setLocalSyncingInfo] = useState<any>(null);
  const effectiveIsSyncing = propIsSyncingNewExpense || localIsSyncing;
  const effectiveSyncingInfo = propSyncingExpenseInfo || localSyncingInfo;

  // Expanded row state for accordion / stepper view
  const [expandedExpenseIds, setExpandedExpenseIds] = useState<Record<number, boolean>>({});
  const toggleExpandExpense = (id: number) => {
    setExpandedExpenseIds(prev => ({ ...prev, [id]: !prev[id] }));
  };

  // Last active row state for clicked row highlight
  const [lastActiveExpenseId, setLastActiveExpenseId] = useState<number | string | null>(null);

  // Refreshing State
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);

  const handleRefreshClick = async () => {
    if (isRefreshing || loading || !onRefresh) return;
    setIsRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setIsRefreshing(false);
    }
  };

  // Check administrator privileges (Only Administrator role or Django superuser is the main admin; all others are role-based)
  const isAdmin = useMemo(() => {
    if (!currentUser) return false;
    const roleName = (
      (currentUser?.role as any)?.role_name ||
      (typeof currentUser?.role === 'string' ? currentUser.role : '') ||
      currentUser?.role_name ||
      ''
    ).toLowerCase().trim();
    const isSuper = !!currentUser?.is_superuser;
    const isAdmRole = roleName === 'administrator';
    return isSuper || isAdmRole;
  }, [currentUser]);

  const isPipelineDisabled = useMemo(
    () => !isAdmin && isCashOfficeRoleUser(currentUser),
    [isAdmin, currentUser]
  );

  const canMarkCredit = useMemo(
    () => isAdmin || isOfficeAdminOrAdminUser(currentUser),
    [isAdmin, currentUser]
  );

  // Pagination State
  const [localPage, setLocalPage] = useState(1);
  const [localItemsPerPage, setLocalItemsPerPage] = useState(10);

  const currentPage = propCurrentPage !== undefined ? propCurrentPage : localPage;
  const itemsPerPage = propItemsPerPage !== undefined ? propItemsPerPage : localItemsPerPage;
  const handlePageChange = propOnPageChange || setLocalPage;
  const handleItemsPerPageChange = propOnItemsPerPageChange || ((num: number) => {
    setLocalItemsPerPage(num);
    setLocalPage(1);
  });

  const isServerPaginated = propOnPageChange !== undefined;
  const totalItemsCount = propTotalItems !== undefined ? propTotalItems : filteredExpenses.length;

  // Form State for Create / Edit Expense Modal
  const [editingExpense, setEditingExpense] = useState<ExpenseItem | null>(null);
  const [selectedTicketId, setSelectedTicketId] = useState<string>('');
  const [selectedWorkerId, setSelectedWorkerId] = useState<string>('');
  const [selectedExpenseTypeId, setSelectedExpenseTypeId] = useState<string>('');
  const [selectedStoreId, setSelectedStoreId] = useState<string>('');
  const [amount, setAmount] = useState<string>('');
  const [expenseDate, setExpenseDate] = useState<string>(new Date().toISOString().split('T')[0]);
  const [remarks, setRemarks] = useState<string>('');
  const lastAutoFilledRemarkRef = useRef<string>('');

  const getCleanRemarks = (raw?: string) => {
    if (!raw) return '';
    const lines = raw.split('\n');
    const cleanLines = lines.filter(line => !line.trim().match(/^\[.+?\]:/));
    return cleanLines.join('\n').trim();
  };
  const [formError, setFormError] = useState<string | null>(null);

  // Media / Receipt Attachment State
  const [attachedMediaList, setAttachedMediaList] = useState<PendingMediaItem[]>([]);
  const [pendingUploadQueue, setPendingUploadQueue] = useState<PendingMediaItem[] | null>(null);

  // Lists for dropdown options
  const [ticketsList, setTicketsList] = useState<any[]>([]);
  const [expenseTypesList, setExpenseTypesList] = useState<any[]>([]);
  const [workersList, setWorkersList] = useState<any[]>([]);
  const [storesList, setStoresList] = useState<any[]>([]);
  const [fetchedLedgerBatches, setFetchedLedgerBatches] = useState<any[]>([]);
  const [hasFetchedLedgerBatches, setHasFetchedLedgerBatches] = useState<boolean>(false);
  const [loadingDropdowns, setLoadingDropdowns] = useState<boolean>(false);

  const ledgerBatches = useMemo(() => {
    return fetchedLedgerBatches.length > 0 ? fetchedLedgerBatches : (propLedgerBatches || []);
  }, [propLedgerBatches, fetchedLedgerBatches]);

  // Dynamic ticket search states
  const [ticketSearchQuery, setTicketSearchQuery] = useState<string>('');
  const [ticketSearching, setTicketSearching] = useState<boolean>(false);

  // Preview expense modal state
  const [previewExpenseItem, setPreviewExpenseItem] = useState<ExpenseItem | null>(null);

  // Per-expense approval remarks state and inline action status
  const [expenseRemarks, setExpenseRemarks] = useState<Record<number, string>>({});
  const [reworkErrors, setReworkErrors] = useState<Record<number, string>>({});
  const [actioningExpenseId, setActioningExpenseId] = useState<number | null>(null);
  const [actioningActionType, setActioningActionType] = useState<'APPROVED' | 'APPROVED_CREDIT' | 'REWORK' | null>(null);
  const [togglingCreditExpenseId, setTogglingCreditExpenseId] = useState<number | null>(null);
  // Vendor picker shown before any move to Credit Bills (a vendor is required)
  const [vendorPrompt, setVendorPrompt] = useState<(VendorPromptRequest & { resolve: (v: VendorItem | null) => void }) | null>(null);
  const askVendor = (req: VendorPromptRequest) =>
    new Promise<VendorItem | null>(resolve => setVendorPrompt({ ...req, resolve }));
  // Vendor field in the Edit & Resubmit form (Credit Bills only)
  const [editVendorId, setEditVendorId] = useState<string>('');
  const [editVendorBusy, setEditVendorBusy] = useState(false);
  const closeVendorPrompt = (vendor: VendorItem | null) => {
    vendorPrompt?.resolve(vendor);
    setVendorPrompt(null);
  };
  const [updatingExpenseId, setUpdatingExpenseId] = useState<number | null>(null);
  const [submittingExpenseId, setSubmittingExpenseId] = useState<number | null>(null);

  // Navigate to the bundle / ledger page and focus that item (FinanceView reads the focus_* param)
  const navigate = useNavigate();
  const goToBundle = (claimId: number | string) => navigate(`/finance/bundles?focus_bundle=${encodeURIComponent(String(claimId))}`);
  const goToLedger = (ledgerId: number | string) => navigate(`/finance/ledgers?focus_ledger=${encodeURIComponent(String(ledgerId))}`);

  // ---- Inline (double-click) cell editing with a reference popup ----
  const { hasPermission } = usePermission();
  const hasInlineEditPermission = INLINE_EDIT_PERMISSIONS.some(p => hasPermission(p));
  // Global "Inline Edit" switch in the toolbar (off by default, remembered in localStorage)
  const INLINE_EDIT_ENABLED_KEY = 'finance_expenses_inline_edit_enabled';
  const [inlineEditEnabled, setInlineEditEnabled] = useState<boolean>(() => {
    try { return localStorage.getItem(INLINE_EDIT_ENABLED_KEY) === 'true'; } catch { return false; }
  });
  useEffect(() => {
    try { localStorage.setItem(INLINE_EDIT_ENABLED_KEY, String(inlineEditEnabled)); } catch { /* ignore */ }
  }, [inlineEditEnabled]);

  // Short hint shown at the cursor when a double-clicked cell can't be edited inline (and why)
  const [inlineBlockedHint, setInlineBlockedHint] = useState<{ x: number; y: number; text: string } | null>(null);
  const inlineHintTimerRef = useRef<number | null>(null);
  const showInlineBlockedHint = (e: React.MouseEvent, text: string) => {
    e.stopPropagation();
    if (inlineHintTimerRef.current) window.clearTimeout(inlineHintTimerRef.current);
    setInlineBlockedHint({ x: e.clientX, y: e.clientY, text });
    inlineHintTimerRef.current = window.setTimeout(() => setInlineBlockedHint(null), 2800);
  };
  const [inlineEdit, setInlineEdit] = useState<{
    exp: any;
    field: InlineEditField;
    value: string;
    side: 'left' | 'right';
    vSide: 'top' | 'bottom';
    statusText: string;
  } | null>(null);
  const [inlineSaving, setInlineSaving] = useState(false);
  const [inlineError, setInlineError] = useState<string | null>(null);
  const [inlineExpenseTypes, setInlineExpenseTypes] = useState<any[]>([]);
  const [inlineWorkers, setInlineWorkers] = useState<any[]>([]);
  const [inlineOptionsLoading, setInlineOptionsLoading] = useState(false);
  const inlineOptionsFetchedRef = useRef(false);
  const inlineSearchRef = useRef('');
  // While the full-screen media viewer is open, clicks inside it must not close the inline editor
  const mediaPreviewOpenRef = useRef(false);

  // Resizable reference panel: width on desktop, height on small screens (remembered in localStorage)
  const REF_PANEL_SIZE_KEY = 'expenseRefPanelSize';
  const [refPanelSize, setRefPanelSize] = useState<{ width: number | null; height: number | null }>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(REF_PANEL_SIZE_KEY) || '{}');
      return { width: Number(saved.width) || null, height: Number(saved.height) || null };
    } catch {
      return { width: null, height: null };
    }
  });
  const [isDesktopViewport, setIsDesktopViewport] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.matchMedia('(min-width: 768px)').matches : true
  );
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 768px)');
    const onChange = () => setIsDesktopViewport(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  useEffect(() => {
    try { localStorage.setItem(REF_PANEL_SIZE_KEY, JSON.stringify(refPanelSize)); } catch { /* ignore */ }
  }, [refPanelSize]);

  const startRefPanelResize = (ev: React.PointerEvent<HTMLDivElement>, side: 'left' | 'right', vSide: 'top' | 'bottom') => {
    ev.preventDefault();
    ev.stopPropagation();
    const handle = ev.currentTarget;
    const panel = handle.parentElement as HTMLElement;
    const rect = panel.getBoundingClientRect();
    const startX = ev.clientX;
    const startY = ev.clientY;
    const desktop = isDesktopViewport;
    handle.setPointerCapture(ev.pointerId);
    const prevSelect = document.body.style.userSelect;
    document.body.style.userSelect = 'none';

    const onMove = (e: PointerEvent) => {
      if (desktop) {
        // Panel on the left grows to the right; panel on the right grows to the left
        const dx = side === 'left' ? e.clientX - startX : startX - e.clientX;
        const width = Math.round(Math.min(window.innerWidth - 32, Math.max(280, rect.width + dx)));
        setRefPanelSize(prev => ({ ...prev, width }));
      } else {
        // Sheet at the top grows downward; sheet at the bottom grows upward
        const dy = vSide === 'top' ? e.clientY - startY : startY - e.clientY;
        const height = Math.round(Math.min(window.innerHeight - 16, Math.max(200, rect.height + dy)));
        setRefPanelSize(prev => ({ ...prev, height }));
      }
    };
    const onUp = () => {
      handle.removeEventListener('pointermove', onMove);
      handle.removeEventListener('pointerup', onUp);
      handle.removeEventListener('pointercancel', onUp);
      document.body.style.userSelect = prevSelect;
    };
    handle.addEventListener('pointermove', onMove);
    handle.addEventListener('pointerup', onUp);
    handle.addEventListener('pointercancel', onUp);
  };

  const loadInlineOptions = () => {
    if (inlineOptionsFetchedRef.current || !token) return;
    inlineOptionsFetchedRef.current = true;
    setInlineOptionsLoading(true);
    const headers = { Authorization: `Token ${token}` };
    Promise.all([
      fetch(`${API_URL}/finance/expensetype/?page_size=all`, { headers }).then(r => (r.ok ? r.json() : [])),
      fetch(`${API_URL}/accounts/customuser/?page_size=all`, { headers }).then(r => (r.ok ? r.json() : [])),
    ])
      .then(([typesRes, usersRes]) => {
        setInlineExpenseTypes(Array.isArray(typesRes) ? typesRes : (typesRes?.results || []));
        setInlineWorkers(Array.isArray(usersRes) ? usersRes : (usersRes?.results || []));
      })
      .catch(err => {
        console.error('Failed to load inline edit options:', err);
        inlineOptionsFetchedRef.current = false;
      })
      .finally(() => setInlineOptionsLoading(false));
  };

  const closeInlineEdit = () => {
    setInlineEdit(null);
    setInlineError(null);
  };

  const startInlineEdit = (e: React.MouseEvent, exp: any, field: InlineEditField, initialValue: string, statusText: string) => {
    e.stopPropagation();
    e.preventDefault();
    window.getSelection()?.removeAllRanges();
    // Popup goes on the opposite side of where the user double-clicked
    const side: 'left' | 'right' = e.clientX > window.innerWidth / 2 ? 'left' : 'right';
    // Small screens use a half-height sheet, placed in the half away from the edited row
    const vSide: 'top' | 'bottom' = e.clientY > window.innerHeight / 2 ? 'top' : 'bottom';
    setInlineError(null);
    setInlineEdit({ exp, field, value: initialValue, side, vSide, statusText });
    if (field === 'category' || field === 'worker') loadInlineOptions();
  };

  // Close the popup / editor when clicking anywhere outside them, or on Escape
  useEffect(() => {
    if (!inlineEdit) return;
    const onMouseDown = (ev: MouseEvent) => {
      const target = ev.target as HTMLElement | null;
      if (target && target.closest('[data-inline-edit-zone]')) return;
      if (mediaPreviewOpenRef.current) return;
      closeInlineEdit();
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      // Esc closes the media viewer first (it handles its own Esc), then the editor
      if (ev.key === 'Escape' && !mediaPreviewOpenRef.current) closeInlineEdit();
    };
    document.addEventListener('mousedown', onMouseDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onMouseDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [inlineEdit]);

  const inlineCategoryOptions = useMemo<SelectOption[]>(() => {
    if (!inlineEdit || inlineEdit.field !== 'category') return [];
    const exp = inlineEdit.exp;
    // Only offer categories from the expense's own department (backend enforces ticket department)
    const deptName = (exp.expense_type_detail?.department_name || '').toLowerCase().trim();
    const sameDept = deptName
      ? inlineExpenseTypes.filter(et => {
        const n = (et.department_name || et.department_detail?.department_name || '').toLowerCase().trim();
        return !n || n === deptName;
      })
      : inlineExpenseTypes;
    const list = sameDept.length > 0 ? sameDept : inlineExpenseTypes;
    return list.map(et => ({ value: String(et.expense_type_id || et.id), label: et.expense_name }));
  }, [inlineEdit, inlineExpenseTypes]);

  const inlineWorkerOptions = useMemo<SelectOption[]>(() => {
    if (!inlineEdit || inlineEdit.field !== 'worker') return [];
    return inlineWorkers
      .filter(u => u.is_active !== false)
      .map(u => ({
        value: String(u.id ?? u.user_id),
        label: `${u.full_name || u.username}${u.employee_no ? ` (${u.employee_no})` : ''}`,
      }));
  }, [inlineEdit, inlineWorkers]);

  const saveInlineEdit = async (overrideValue?: string) => {
    if (!inlineEdit || inlineSaving) return;
    const { exp, field } = inlineEdit;
    const value = (overrideValue ?? inlineEdit.value).trim();
    const payload: Record<string, any> = {};

    if (field === 'amount') {
      const num = parseFloat(value);
      if (!value || isNaN(num) || num <= 0) {
        setInlineError('Amount must be a valid positive number.');
        return;
      }
      payload.amount = num;
    } else if (field === 'expense_date') {
      if (!value) {
        setInlineError('Please select a date.');
        return;
      }
      payload.expense_date = value;
    } else if (field === 'category') {
      if (!value) {
        setInlineError('Please select a category.');
        return;
      }
      payload.expense_type = parseInt(value, 10);
    } else if (field === 'worker') {
      if (!value) {
        setInlineError('Please select a worker.');
        return;
      }
      payload.worker = parseInt(value, 10);
    } else if (field === 'remarks') {
      // Keep system lines such as "[AI]: ..." that are hidden from the visible remark
      const metaLines = String(exp.remarks || '').split('\n').filter(line => line.trim().match(/^\[.+?\]:/));
      payload.remarks = [...metaLines, value].filter(Boolean).join('\n');
    }

    setInlineSaving(true);
    setInlineError(null);
    setUpdatingExpenseId(exp.expense_id);
    try {
      const res = await fetch(`${API_URL}/finance/expense/${exp.expense_id}/`, {
        method: 'PATCH',
        headers: { Authorization: `Token ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        let msg = 'Failed to update expense';
        if (data && typeof data === 'object') {
          if (data.detail) msg = data.detail;
          else {
            const errEntries = Object.entries(data).map(([f, errs]) => `${f}: ${Array.isArray(errs) ? errs.join(', ') : errs}`);
            if (errEntries.length) msg = errEntries.join(' • ');
          }
        }
        throw new Error(msg);
      }
      closeInlineEdit();
      setLastActiveExpenseId(exp.expense_id);
      if (onRefresh) await onRefresh();
    } catch (err: any) {
      setInlineError(err.message || 'Failed to update expense');
    } finally {
      setInlineSaving(false);
      setUpdatingExpenseId(null);
    }
  };

  const renderInlineEditor = () => {
    if (!inlineEdit) return null;
    const { field, value } = inlineEdit;
    const setValue = (v: string) => setInlineEdit(prev => (prev ? { ...prev, value: v } : prev));
    const onKeyDown = (ev: React.KeyboardEvent) => {
      if (ev.key === 'Enter' && !(field === 'remarks' && ev.shiftKey)) {
        ev.preventDefault();
        saveInlineEdit();
      }
    };
    // Borderless editor that sits in place of the cell text (same font, no separate box)
    const inputCls = 'w-full p-0 m-0 border-0 bg-transparent text-inherit font-inherit text-[length:inherit] leading-[inherit] focus:outline-none focus:ring-0';
    let editor: React.ReactNode;
    if (field === 'category' || field === 'worker') {
      const options = field === 'category' ? inlineCategoryOptions : inlineWorkerOptions;
      const onSelectKeyDown = (ev: React.KeyboardEvent) => {
        if (ev.key !== 'Enter') return;
        ev.preventDefault();
        ev.stopPropagation();
        const term = inlineSearchRef.current.toLowerCase().trim();
        const match = term
          ? options.find(o => o.label.toLowerCase().includes(term))
          : options.find(o => String(o.value) === value);
        if (match) saveInlineEdit(String(match.value));
      };
      editor = (
        <div
          onKeyDownCapture={onSelectKeyDown}
          // Open the dropdown straight away so the double-click lands on the option list
          ref={el => {
            if (el && !el.dataset.autoOpened) {
              el.dataset.autoOpened = '1';
              inlineSearchRef.current = '';
              setTimeout(() => el.querySelector<HTMLButtonElement>('button')?.click(), 0);
            }
          }}
        >
          <SearchableSelect
            value={value}
            onChange={v => {
              setValue(v);
              if (v && v !== value) saveInlineEdit(v);
            }}
            onSearchChange={term => { inlineSearchRef.current = term; }}
            options={options}
            loading={inlineOptionsLoading}
            placeholder={inlineOptionsLoading ? 'Loading...' : `Select ${INLINE_EDIT_LABELS[field]}`}
            containerClassName="w-full min-w-40"
            className="w-full p-0 border-0 bg-transparent text-inherit text-xs font-medium focus:outline-none"
          />
        </div>
      );
    } else if (field === 'remarks') {
      editor = (
        <textarea
          autoFocus
          rows={2}
          value={value}
          onChange={ev => setValue(ev.target.value)}
          onKeyDown={onKeyDown}
          onFocus={ev => ev.currentTarget.setSelectionRange(ev.currentTarget.value.length, ev.currentTarget.value.length)}
          className={`${inputCls} min-w-50 resize-none text-[11px]`}
        />
      );
    } else {
      editor = (
        <input
          autoFocus
          type={field === 'amount' ? 'number' : 'date'}
          step={field === 'amount' ? '0.001' : undefined}
          min={field === 'amount' ? '0' : undefined}
          value={value}
          onChange={ev => setValue(ev.target.value)}
          onKeyDown={onKeyDown}
          onFocus={ev => { if (field === 'amount') ev.currentTarget.select(); }}
          className={`${inputCls} ${field === 'amount' ? 'text-right w-24 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none' : 'w-32'}`}
        />
      );
    }
    return (
      <div data-inline-edit-zone className="flex flex-col gap-0.5" onClick={ev => ev.stopPropagation()} onDoubleClick={ev => ev.stopPropagation()}>
        {editor}
        {inlineSaving && (
          <span className="text-[10px] text-primary flex items-center gap-1"><Loader2 className="w-3 h-3 animate-spin" /> Saving...</span>
        )}
        {inlineError && <span className="text-[10px] text-rose-600 dark:text-rose-400 whitespace-normal">{inlineError}</span>}
      </div>
    );
  };

  // Multi-line View Toggle State
  const [isMultiLineView, setIsMultiLineView] = useState<boolean>(false);

  // Receipts attached to existing expense for edit modal
  const [existingReceipts, setExistingReceipts] = useState<any[]>([]);

  // Bulk Approval State
  const [selectedExpenseIdsForBulk, setSelectedExpenseIdsForBulk] = useState<number[]>([]);
  const [bulkApproving, setBulkApproving] = useState<boolean>(false);
  const [bulkActionMsg, setBulkActionMsg] = useState<{ type: 'success' | 'error' | 'info' | 'warning'; text: string } | null>(null);

  // Lightbox Media Preview State
  const [mediaPreviewState, setMediaPreviewState] = useState<{ items: any[]; index: number } | null>(null);
  mediaPreviewOpenRef.current = !!mediaPreviewState;

  useEffect(() => {
    setLocalPage(1);
    setSelectedExpenseIdsForBulk([]);
  }, [filteredExpenses.length]);

  // Load ledger batches independently (guarded to avoid re-fetch loop)
  const batchesFetchedRef = useRef(false);
  useEffect(() => {
    if (!token) return;
    if (propLedgerBatches && propLedgerBatches.length > 0) {
      setHasFetchedLedgerBatches(true);
      return;
    }
    if (batchesFetchedRef.current) return;
    batchesFetchedRef.current = true;

    const headers = { Authorization: `Token ${token}` };
    fetch(`${API_URL}/finance/ledger-batches/?page_size=200`, { headers })
      .then(res => res.ok ? res.json() : [])
      .then(data => {
        const rawBatches = Array.isArray(data) ? data : (data?.results || []);
        setFetchedLedgerBatches(rawBatches);
        setHasFetchedLedgerBatches(true);
      })
      .catch(() => setHasFetchedLedgerBatches(true));
  }, [token, API_URL, propLedgerBatches?.length]);

  // Fetch dropdown metadata when modal opens (tickets fetched via page=1&page_size=100)
  useEffect(() => {
    if ((showCreateExpenseModal || editingExpense) && token) {
      setLoadingDropdowns(true);
      const headers = { Authorization: `Token ${token}` };

      Promise.all([
        fetch(`${API_URL}/maintenance/ticket/?page=1&page_size=100&search=`, { headers }).then(res => res.ok ? res.json() : []),
        fetch(`${API_URL}/finance/expensetype/?page_size=all`, { headers }).then(res => res.ok ? res.json() : []),
        fetch(`${API_URL}/accounts/customuser/?page_size=all`, { headers }).then(res => res.ok ? res.json() : []),
        fetch(`${API_URL}/stores/store/?page_size=all`, { headers }).then(res => res.ok ? res.json() : []),
        fetch(`${API_URL}/finance/ledger-batches/?page_size=200`, { cache: 'no-store', headers }).then(res => res.ok ? res.json() : [])
      ]).then(([ticketsRes, expTypesRes, usersRes, storesRes, batchesRes]) => {
        const rawTickets = Array.isArray(ticketsRes) ? ticketsRes : (ticketsRes?.results || []);
        setTicketsList(rawTickets);

        const rawExpTypes = Array.isArray(expTypesRes) ? expTypesRes : (expTypesRes?.results || []);
        setExpenseTypesList(rawExpTypes);

        const rawUsers = Array.isArray(usersRes) ? usersRes : (usersRes?.results || []);
        setWorkersList(rawUsers);

        const rawStores = Array.isArray(storesRes) ? storesRes : (storesRes?.results || []);
        setStoresList(rawStores);

        const rawBatches = Array.isArray(batchesRes) ? batchesRes : (batchesRes?.results || []);
        setFetchedLedgerBatches(rawBatches);
        setHasFetchedLedgerBatches(true);
      }).catch(err => {
        console.error('Error fetching dropdown metadata for expense creation:', err);
      }).finally(() => {
        setLoadingDropdowns(false);
      });
    }
  }, [showCreateExpenseModal, editingExpense, token, API_URL]);

  // Dynamic Ticket Search via API effect (debounced)
  useEffect(() => {
    if ((!showCreateExpenseModal && !editingExpense) || !token) return;
    const timer = setTimeout(() => {
      setTicketSearching(true);
      const headers = { Authorization: `Token ${token}` };
      const url = `${API_URL}/maintenance/ticket/?page=1&page_size=100&search=${encodeURIComponent(ticketSearchQuery)}`;
      fetch(url, { headers })
        .then(res => res.ok ? res.json() : [])
        .then(resData => {
          const rawTickets = Array.isArray(resData) ? resData : (resData?.results || []);
          setTicketsList(prev => {
            const selectedTicketObj = prev.find(t => String(t.ticket_id || t.id) === String(selectedTicketId));
            if (selectedTicketObj && !rawTickets.some((t: any) => String(t.ticket_id || t.id) === String(selectedTicketId))) {
              return [selectedTicketObj, ...rawTickets];
            }
            return rawTickets;
          });
        })
        .catch(err => console.error('Error searching tickets API:', err))
        .finally(() => setTicketSearching(false));
    }, 300);

    return () => clearTimeout(timer);
  }, [ticketSearchQuery, showCreateExpenseModal, editingExpense, token, API_URL, selectedTicketId]);

  // Ensure full ticket with allocated workers is loaded when selectedTicketId changes
  useEffect(() => {
    if (!selectedTicketId || !token) return;
    const existing = ticketsList.find(t => String(t.ticket_id || t.id) === String(selectedTicketId));
    if (!existing || !existing.allocations || existing.allocations.length === 0) {
      fetch(`${API_URL}/maintenance/ticket/${selectedTicketId}/`, {
        headers: { Authorization: `Token ${token}` }
      })
        .then(res => res.ok ? res.json() : null)
        .then(ticketData => {
          if (ticketData) {
            setTicketsList(prev => {
              const idx = prev.findIndex(t => String(t.ticket_id || t.id) === String(selectedTicketId));
              if (idx >= 0) {
                const next = [...prev];
                next[idx] = ticketData;
                return next;
              }
              return [ticketData, ...prev];
            });
          }
        })
        .catch(err => console.error('Error loading ticket details for allocations:', err));
    }
  }, [selectedTicketId, token, API_URL]);

  // 1. Derived store object for selected ticket
  const selectedTicketStore = useMemo(() => {
    if (!selectedTicketId || !ticketsList.length) return null;
    const ticket = ticketsList.find(t => String(t.ticket_id || t.id) === String(selectedTicketId));
    if (!ticket) return null;

    const rawStore = ticket.store || ticket.store_detail || ticket.store_details;
    if (typeof rawStore === 'object' && rawStore !== null) {
      const sId = String(rawStore.store_id || rawStore.id || '');
      const sName = rawStore.store_name || rawStore.name || `Store ${sId}`;
      return { storeId: sId, storeName: sName };
    } else if (typeof rawStore === 'number' || (typeof rawStore === 'string' && rawStore !== '')) {
      const sId = String(rawStore);
      const foundStore = storesList.find(s => String(s.store_id || s.id) === sId);
      return {
        storeId: sId,
        storeName: foundStore ? (foundStore.store_name || foundStore.name) : `Store ${sId}`
      };
    } else if (ticket.store_id) {
      const sId = String(ticket.store_id);
      const foundStore = storesList.find(s => String(s.store_id || s.id) === sId);
      return {
        storeId: sId,
        storeName: foundStore ? (foundStore.store_name || foundStore.name) : `Store ${sId}`
      };
    }
    return null;
  }, [selectedTicketId, ticketsList, storesList]);

  // Options for Responsible Store dropdown (restricted ONLY to the selected ticket's store, NOT selected by default)
  const storeDropdownOptions = useMemo(() => {
    if (!selectedTicketId) {
      return [{ value: '', label: 'Select Ticket First' }];
    }
    if (!selectedTicketStore || !selectedTicketStore.storeId) {
      return [{ value: '', label: 'Ticket Has No Store Linked' }];
    }
    return [
      { value: '', label: 'Select Responsible Store (Optional)' },
      { value: selectedTicketStore.storeId, label: selectedTicketStore.storeName }
    ];
  }, [selectedTicketId, selectedTicketStore]);

  // 2. Derived workers working on the selected ticket (Allocated technicians only)
  const ticketWorkers = useMemo(() => {
    if (!selectedTicketId || !ticketsList.length) return [];
    const ticket = ticketsList.find(t => String(t.ticket_id || t.id) === String(selectedTicketId));
    if (!ticket) return [];

    const workersMap = new Map<string, any>();

    // Check ticket.allocations
    if (Array.isArray(ticket.allocations)) {
      ticket.allocations.forEach((alloc: any) => {
        const w = alloc.worker || alloc.worker_detail || alloc.user || alloc;
        if (typeof w === 'object' && w !== null) {
          const id = String(w.user_id || w.id || '');
          if (id) {
            const matchedUser = workersList.find(u => String(u.id || u.user_id) === id);
            workersMap.set(id, matchedUser || w);
          }
        } else if (typeof w === 'number' || typeof w === 'string') {
          const id = String(w);
          const found = workersList.find(u => String(u.id || u.user_id) === id);
          if (found) workersMap.set(id, found);
        }
      });
    }

    // Check ticket.allocated_workers / ticket.assigned_workers / ticket.workers
    const otherWorkerLists = (ticket as any).allocated_workers || (ticket as any).assigned_workers || (ticket as any).workers;
    if (Array.isArray(otherWorkerLists)) {
      otherWorkerLists.forEach((w: any) => {
        if (typeof w === 'object' && w !== null) {
          const id = String(w.user_id || w.id || '');
          if (id) {
            const matchedUser = workersList.find(u => String(u.id || u.user_id) === id);
            workersMap.set(id, matchedUser || w);
          }
        } else if (typeof w === 'number' || typeof w === 'string') {
          const id = String(w);
          const found = workersList.find(u => String(u.id || u.user_id) === id);
          if (found) workersMap.set(id, found);
        }
      });
    }

    return Array.from(workersMap.values());
  }, [selectedTicketId, ticketsList, workersList]);

  // Options for Worker dropdown (Strictly allocated workers only)
  const workerDropdownOptions = useMemo(() => {
    if (!selectedTicketId) {
      return [{ value: '', label: 'Select Ticket First' }];
    }
    if (ticketWorkers.length > 0) {
      return [
        { value: '', label: 'Select Allocated Worker' },
        ...ticketWorkers.map(w => ({
          value: String(w.user_id || w.id),
          label: `${w.full_name || w.username || `User ${w.user_id || w.id}`}${w.employee_no ? ` (${w.employee_no})` : ''}`
        }))
      ];
    }
    return [
      { value: '', label: 'No Allocated Workers on This Ticket' }
    ];
  }, [selectedTicketId, ticketWorkers]);

  // 3. Derived ticket department ID and filtered expense categories
  const selectedTicketDepartment = useMemo(() => {
    if (!selectedTicketId || !ticketsList.length) return null;
    const ticket = ticketsList.find(t => String(t.ticket_id || t.id) === String(selectedTicketId));
    if (!ticket) return null;

    const dep = ticket.department || ticket.department_detail || ticket.department_details;
    if (typeof dep === 'object' && dep !== null) {
      const dId = String(dep.department_id || dep.id || '');
      const dName = dep.department_name || dep.name || `Dept ${dId}`;
      return { departmentId: dId, departmentName: dName };
    } else if (typeof dep === 'number' || (typeof dep === 'string' && dep !== '')) {
      return { departmentId: String(dep), departmentName: `Dept ${dep}` };
    } else if (ticket.department_id) {
      return { departmentId: String(ticket.department_id), departmentName: `Dept ${ticket.department_id}` };
    }
    return null;
  }, [selectedTicketId, ticketsList]);

  // Derived selected ticket object and sub-department resolution
  const selectedTicketObj = useMemo(() => {
    if (!selectedTicketId || !ticketsList.length) return null;
    return ticketsList.find(t => String(t.ticket_id || t.id) === String(selectedTicketId)) || null;
  }, [selectedTicketId, ticketsList]);

  const selectedTicketSubDeptId = useMemo(() => {
    if (!selectedTicketObj) return null;
    const tAny = selectedTicketObj as any;
    const raw =
      tAny?.nature?.sub_department?.sub_department_id ??
      tAny?.nature?.sub_department?.id ??
      (typeof tAny?.nature?.sub_department === 'number' || typeof tAny?.nature?.sub_department === 'string'
        ? tAny.nature.sub_department
        : null) ??
      tAny?.sub_department?.sub_department_id ??
      tAny?.sub_department?.id ??
      (typeof tAny?.sub_department === 'number' || typeof tAny?.sub_department === 'string'
        ? tAny.sub_department
        : null) ??
      tAny?.sub_department_id ??
      tAny?.nature?.sub_department_id;

    if (raw != null && !isNaN(Number(raw))) {
      return Number(raw);
    }
    return null;
  }, [selectedTicketObj]);

  const selectedTicketSubDeptName = useMemo(() => {
    if (!selectedTicketObj) return '';
    const tAny = selectedTicketObj as any;
    const rawName =
      tAny?.nature?.sub_department?.sub_department_name ??
      tAny?.sub_department?.sub_department_name ??
      (typeof tAny?.nature?.sub_department === 'string' ? tAny.nature.sub_department : '') ??
      (typeof tAny?.sub_department === 'string' ? tAny.sub_department : '');
    return String(rawName || '');
  }, [selectedTicketObj]);

  const isTicketSubDeptInLedgerBatch = useMemo(() => {
    if (!selectedTicketId || !selectedTicketObj) return true;
    if (!hasFetchedLedgerBatches) return true;
    if (ledgerBatches.length === 0) return false;

    if (!selectedTicketSubDeptId && !selectedTicketSubDeptName) {
      return false;
    }

    const lowerName = selectedTicketSubDeptName ? selectedTicketSubDeptName.toLowerCase().trim() : '';

    return ledgerBatches.some((b: any) => {
      if (b.active === false) return false;

      if (Array.isArray(b.sub_departments)) {
        const hasMatch = b.sub_departments.some((sd: any) => {
          const sdId = Number(typeof sd === 'object' && sd !== null ? (sd.sub_department_id || sd.id) : sd);
          if (selectedTicketSubDeptId != null && !isNaN(sdId) && sdId === selectedTicketSubDeptId) return true;
          if (lowerName && typeof sd === 'object' && sd?.sub_department_name) {
            return String(sd.sub_department_name).toLowerCase().trim() === lowerName;
          }
          return false;
        });
        if (hasMatch) return true;
      }

      if (Array.isArray(b.sub_departments_detail)) {
        const hasMatch = b.sub_departments_detail.some((sd: any) => {
          if (!sd) return false;
          const sdId = Number(sd.sub_department_id || sd.id);
          if (selectedTicketSubDeptId != null && !isNaN(sdId) && sdId === selectedTicketSubDeptId) return true;
          if (lowerName && sd.sub_department_name) {
            return String(sd.sub_department_name).toLowerCase().trim() === lowerName;
          }
          return false;
        });
        if (hasMatch) return true;
      }

      return false;
    });
  }, [selectedTicketId, selectedTicketObj, hasFetchedLedgerBatches, ledgerBatches, selectedTicketSubDeptId, selectedTicketSubDeptName]);

  // 4. Derived ticket creation date (raw ISO YYYY-MM-DD for min date attribute & comparisons)
  const ticketCreatedDateIso = useMemo(() => {
    if (!selectedTicketId || !ticketsList.length) return null;

    const ticket = ticketsList.find(
      t => String(t.ticket_id || t.id) === String(selectedTicketId)
    );

    if (!ticket) return null;

    const rawDate = ticket.created_date || (ticket as any).created_at;
    if (!rawDate) return null;

    try {
      const d = new Date(rawDate);

      if (!isNaN(d.getTime())) {
        const day = String(d.getDate()).padStart(2, '0');
        const month = String(d.getMonth() + 1).padStart(2, '0');
        const year = d.getFullYear();

        return `${year}-${month}-${day}`;
      }

      return String(rawDate).split('T')[0];
    } catch {
      return null;
    }
  }, [selectedTicketId, ticketsList]);

  // Derived ticket creation date formatted as DD-MM-YYYY for UI display
  const ticketCreatedDateFormatted = useMemo(() => {
    return formatToDdMmYyyy(ticketCreatedDateIso);
  }, [ticketCreatedDateIso]);
  const filteredExpenseTypes = useMemo(() => {
    if (!selectedTicketId) return [];
    if (!selectedTicketDepartment?.departmentId) return expenseTypesList;

    return expenseTypesList.filter(et => {
      const etDep = et.department || et.department_detail;
      let etDepId = '';
      if (typeof etDep === 'object' && etDep !== null) {
        etDepId = String(etDep.department_id || etDep.id || '');
      } else if (typeof etDep === 'number' || typeof etDep === 'string') {
        etDepId = String(etDep);
      } else if (et.department_id) {
        etDepId = String(et.department_id);
      }
      return !etDepId || etDepId === selectedTicketDepartment.departmentId;
    });
  }, [selectedTicketId, selectedTicketDepartment, expenseTypesList]);

  const expenseTypeDropdownOptions = useMemo(() => {
    if (!selectedTicketId) {
      return [{ value: '', label: 'Select Ticket First' }];
    }
    if (filteredExpenseTypes.length === 0) {
      return [{ value: '', label: 'No Categories for Ticket Department' }];
    }
    return [
      { value: '', label: 'Select Expense Category' },
      ...filteredExpenseTypes.map(et => ({
        value: String(et.expense_type_id || et.id),
        label: et.expense_name
      }))
    ];
  }, [selectedTicketId, filteredExpenseTypes]);

  // Selected Expense Type Object & Requirement Check
  const selectedExpenseTypeObj = useMemo(() => {
    if (!selectedExpenseTypeId || !expenseTypesList.length) return null;
    return expenseTypesList.find(et => String(et.expense_type_id || et.id) === String(selectedExpenseTypeId)) || null;
  }, [selectedExpenseTypeId, expenseTypesList]);

  const isReceiptRequired = useMemo(() => {
    if (!selectedExpenseTypeObj) return false;
    return selectedExpenseTypeObj.required !== false;
  }, [selectedExpenseTypeObj]);

  const isRemarksRequired = useMemo(() => {
    if (!selectedExpenseTypeObj) return false;
    return selectedExpenseTypeObj.required !== false;
  }, [selectedExpenseTypeObj]);

  // Handler when ticket selection changes
  const handleTicketChange = (ticketId: string) => {
    setSelectedTicketId(ticketId);
    setSelectedExpenseTypeId('');
    setSelectedStoreId(''); // By default Responsible Store NOT selected
    if (lastAutoFilledRemarkRef.current && remarks.trim() === lastAutoFilledRemarkRef.current.trim()) {
      setRemarks('');
    }
    lastAutoFilledRemarkRef.current = '';

    // Preselect worker if current user is allocated or if only 1 worker is allocated to this ticket
    const ticket = ticketsList.find(t => String(t.ticket_id || t.id) === String(ticketId));
    let preselectedId = '';
    if (ticket) {
      const allocs = Array.isArray(ticket.allocations) ? ticket.allocations : [];
      const workerIds = allocs.map((a: any) => String(a.worker?.id || a.worker?.user_id || a.worker || ''));
      const currentId = String(currentUser?.user_id || currentUser?.id || '');
      if (currentId && workerIds.includes(currentId)) {
        preselectedId = currentId;
      } else if (workerIds.length === 1 && workerIds[0]) {
        preselectedId = workerIds[0];
      }

      // Ensure expenseDate is not prior to the ticket created date
      const rawDate = ticket.created_date || (ticket as any).created_at;
      if (rawDate) {
        try {
          const d = new Date(rawDate);
          if (!isNaN(d.getTime())) {
            const ticketDateStr = d.toISOString().split('T')[0];
            if (expenseDate && expenseDate < ticketDateStr) {
              setExpenseDate(ticketDateStr);
            }
          }
        } catch { }
      }
    }
    setSelectedWorkerId(preselectedId);
  };

  // Media Handlers
  const handleFilePicked = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (files.length > 0) {
      const queueItems: PendingMediaItem[] = files.map(file => ({
        id: Math.random().toString(36).substring(2, 9),
        file,
        previewUrl: URL.createObjectURL(file),
        rotation: 0
      }));
      setPendingUploadQueue(queueItems);
    }
    e.target.value = '';
  };

  const handleConfirmPendingUpload = () => {
    if (pendingUploadQueue && pendingUploadQueue.length > 0) {
      setAttachedMediaList(prev => [...prev, ...pendingUploadQueue]);
    }
    setPendingUploadQueue(null);
  };

  const handleCancelPendingUpload = () => {
    if (pendingUploadQueue) {
      pendingUploadQueue.forEach(item => URL.revokeObjectURL(item.previewUrl));
    }
    setPendingUploadQueue(null);
  };

  const handleRemoveAttachedMedia = (id: string) => {
    setAttachedMediaList(prev => {
      const item = prev.find(i => i.id === id);
      if (item) URL.revokeObjectURL(item.previewUrl);
      return prev.filter(i => i.id !== id);
    });
  };

  const handleExpenseTypeChange = (nextTypeId: string) => {
    setSelectedExpenseTypeId(nextTypeId);
    const expTypeObj = expenseTypesList.find(
      et => String(et.expense_type_id || et.id) === String(nextTypeId)
    );
    const resolved = resolveRemarkOnExpenseTypeChange(
      remarks,
      lastAutoFilledRemarkRef.current,
      expTypeObj,
      selectedTicketStore?.storeName
    );
    if (resolved.changed) {
      setRemarks(resolved.remarks);
      lastAutoFilledRemarkRef.current = resolved.nextAutoFilledRemark;
    }
  };

  const resetForm = () => {
    setSelectedTicketId('');
    setSelectedWorkerId('');
    setSelectedExpenseTypeId('');
    setSelectedStoreId('');
    setAmount('');
    setExpenseDate(new Date().toISOString().split('T')[0]);
    setRemarks('');
    lastAutoFilledRemarkRef.current = '';
    setFormError(null);
    attachedMediaList.forEach(item => URL.revokeObjectURL(item.previewUrl));
    setAttachedMediaList([]);
    setPendingUploadQueue(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    const missingFields: string[] = [];
    if (!selectedTicketId) {
      missingFields.push('Ticket (Please select a maintenance ticket)');
    } else if (!isTicketSubDeptInLedgerBatch) {
      setFormError(`Cannot add expenses for current department${selectedTicketSubDeptName ? ` (${selectedTicketSubDeptName})` : ''}`);
      return;
    }
    if (!selectedExpenseTypeId) {
      missingFields.push('Expense Category (Please select category)');
    }
    if (!amount || isNaN(parseFloat(amount)) || parseFloat(amount) <= 0) {
      missingFields.push('Amount (Must be a valid positive number)');
    }
    if (!expenseDate) {
      missingFields.push('Expense Date (Please select date)');
    } else if (ticketCreatedDateIso && expenseDate < ticketCreatedDateIso) {
      missingFields.push(`Expense Date (${formatToDdMmYyyy(expenseDate)}) cannot be before the Ticket Creation Date (${ticketCreatedDateFormatted})`);
    }
    if (isRemarksRequired && !remarks.trim()) {
      missingFields.push(`Remarks / Description (Mandatory for category "${selectedExpenseTypeObj?.expense_name || 'selected category'}")`);
    }
    if (isReceiptRequired && attachedMediaList.length === 0) {
      missingFields.push(`Expense Bill / Receipt (Attachment is mandatory for category "${selectedExpenseTypeObj?.expense_name || 'selected category'}")`);
    }

    if (missingFields.length > 0) {
      if (missingFields.length === 1) {
        setFormError(missingFields[0]);
      } else {
        setFormError(`Please fill in all required fields:\n• ${missingFields.join('\n• ')}`);
      }
      return;
    }

    // Resolve metadata for instant skeleton preview
    const ticketObj = ticketsList.find((t: any) => String(t.ticket_id || t.id) === String(selectedTicketId));
    const workerObj = workersList.find((w: any) => String(w.id || w.user_id) === String(selectedWorkerId)) || currentUser;
    const catObj = expenseTypesList.find((et: any) => String(et.expense_type_id || et.id) === String(selectedExpenseTypeId));

    const optimisticInfo = {
      expense_id: null,
      category: catObj?.expense_name || 'General',
      remarks: remarks.trim() || undefined,
      worker_name: workerObj?.full_name || workerObj?.username || (workerObj ? `Worker ${workerObj.id || workerObj.user_id}` : 'Technician'),
      ticket_no: ticketObj?.work_order_no || (ticketObj?.ticket_id ? `#${ticketObj.ticket_id}` : `#${selectedTicketId}`),
      sub_department: ticketObj?.sub_department_name || ticketObj?.nature?.sub_department?.sub_department_name || '',
      expense_date: expenseDate || new Date().toISOString().split('T')[0],
      amount: parseFloat(amount) || 0,
      receipts_count: attachedMediaList.length,
      has_receipts: attachedMediaList.length > 0
    };

    const payload = {
      ticket: parseInt(selectedTicketId, 10),
      worker: selectedWorkerId ? parseInt(selectedWorkerId, 10) : currentUser?.id,
      expense_type: parseInt(selectedExpenseTypeId, 10),
      amount: parseFloat(amount),
      expense_date: expenseDate,
      // Store ids are text codes such as "003": send them as-is (parseInt would drop the leading zeros)
      responsible_store: selectedStoreId ? String(selectedStoreId) : null,
      remarks: remarks.trim() || undefined,
      files: attachedMediaList.map(item => item.file),
      media_rotations: attachedMediaList.map(item => ({ file_name: item.file.name, rotation: item.rotation }))
    };

    setLocalSyncingInfo(optimisticInfo);
    setLocalIsSyncing(true);
    setShowCreateExpenseModal(false);

    try {
      await handleCreateExpense(payload);
      resetForm();
    } catch (err: any) {
      setShowCreateExpenseModal(true);
      setFormError(err.message || 'Failed to create expense entry.');
    } finally {
      setTimeout(() => {
        setLocalIsSyncing(false);
        setLocalSyncingInfo(null);
      }, 800);
    }
  };

  const openEditExpenseModal = (exp: ExpenseItem) => {
    setEditingExpense(exp);
    const expAny = exp as any;
    const tId = expAny.ticket_details?.ticket_id || expAny.ticket_details?.id || (typeof expAny.ticket === 'object' && expAny.ticket ? (expAny.ticket.ticket_id || expAny.ticket.id) : expAny.ticket);
    const wId = expAny.worker_detail?.user_id || expAny.worker_detail?.id || (typeof expAny.worker === 'object' && expAny.worker ? (expAny.worker.id || expAny.worker.user_id) : expAny.worker);
    const cId = expAny.expense_type_detail?.expense_type_id || expAny.expense_type_detail?.id || (typeof expAny.expense_type === 'object' && expAny.expense_type ? (expAny.expense_type.expense_type_id || expAny.expense_type.id) : expAny.expense_type);
    const sId = expAny.responsible_store?.store_id || expAny.responsible_store?.id || expAny.store_detail?.store_id || expAny.store_detail?.id || (typeof expAny.responsible_store === 'object' && expAny.responsible_store ? expAny.responsible_store.store_id : expAny.responsible_store);

    setSelectedTicketId(tId ? String(tId) : '');
    setSelectedWorkerId(wId ? String(wId) : '');
    setSelectedExpenseTypeId(cId ? String(cId) : '');
    setSelectedStoreId(sId ? String(sId) : '');
    setAmount(String(exp.amount || ''));
    setExpenseDate(exp.expense_date ? String(exp.expense_date).split('T')[0] : new Date().toISOString().split('T')[0]);
    setRemarks(getCleanRemarks(exp.remarks));
    setEditVendorId(exp.vendor ? String(exp.vendor) : '');
    lastAutoFilledRemarkRef.current = '';
    setFormError(null);
    setAttachedMediaList([]);

    const modalMedia: any[] = [
      ...(exp.receipts || []),
      ...(exp.receipt && !exp.receipts?.some((r: any) => r.media_id === exp.receipt?.media_id) ? [exp.receipt] : [])
    ];
    setExistingReceipts(modalMedia);
  };

  // Submit an expense in Rework or Draft for approval
  const handleSendToApproval = async (exp: ExpenseItem) => {
    setSubmittingExpenseId(exp.expense_id);
    try {
      const res = await fetch(`${API_URL}/finance/expense/${exp.expense_id}/submit/`, {
        method: 'POST',
        headers: {
          'Authorization': `Token ${token}`,
          'Content-Type': 'application/json'
        }
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Failed to submit expense for approval');
      }
      if (onRefresh) {
        setIsRefreshing(true);
        try {
          await onRefresh();
        } finally {
          setIsRefreshing(false);
        }
      } else {
        window.location.reload();
      }
    } catch (err: any) {
      alert(err.message || 'Failed to submit expense for approval');
    } finally {
      setSubmittingExpenseId(null);
    }
  };

  const handleDeleteExistingReceipt = async (mediaId: number) => {
    const confirmed = await confirmPopup({
      preset: 'delete',
      title: 'Delete Attached Receipt',
      description: 'Are you sure you want to delete this attached receipt file? This action cannot be undone.',
    });
    if (!confirmed) return;
    try {
      const res = await fetch(`${API_URL}/common/media/${mediaId}/`, {
        method: 'DELETE',
        headers: { Authorization: `Token ${token}` }
      });
      if (res.ok) {
        setExistingReceipts(prev => prev.filter(m => m.media_id !== mediaId));
        if (editingExpense) {
          setEditingExpense(prev => {
            if (!prev) return null;
            return {
              ...prev,
              receipts: prev.receipts?.filter((r: any) => r.media_id !== mediaId),
              receipt: prev.receipt?.media_id === mediaId ? undefined : prev.receipt
            };
          });
        }
      }
    } catch (err) {
      console.error('Failed to delete media receipt:', err);
    }
  };

  const [deletingExpenseId, setDeletingExpenseId] = useState<number | null>(null);

  const handleDeleteExpense = async () => {
    if (!editingExpense) return;
    if (editingExpense.is_claimed) {
      setFormError('Claimed expenses cannot be deleted. Remove from the bundle/claim first.');
      return;
    }
    // if (editingExpense.approved) {
    //   setFormError('Approved expenses cannot be deleted.');
    //   return;
    // }

    const confirmed = await confirmPopup({
      preset: 'delete',
      title: 'Delete Expense',
      description: `Are you sure you want to delete Expense ${editingExpense.expense_id} (${editingExpense.amount} KWD)? This action cannot be undone.`,
    });
    if (!confirmed) return;

    setDeletingExpenseId(editingExpense.expense_id);
    try {
      const res = await fetch(`${API_URL}/finance/expense/${editingExpense.expense_id}/`, {
        method: 'DELETE',
        headers: {
          'Authorization': `Token ${token}`
        }
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || 'Failed to delete expense');
      }
      resetForm();
      setEditingExpense(null);
      if (onRefresh) {
        await onRefresh();
      } else {
        window.location.reload();
      }
    } catch (err: any) {
      setFormError(err.message || 'Failed to delete expense.');
    } finally {
      setDeletingExpenseId(null);
    }
  };

  const handleUpdateExpenseSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingExpense) return;
    setFormError(null);

    const missingFields: string[] = [];
    if (!selectedTicketId) missingFields.push('Ticket (Please select a maintenance ticket)');
    if (!selectedExpenseTypeId) missingFields.push('Expense Category (Please select category)');
    if (!amount || isNaN(parseFloat(amount)) || parseFloat(amount) <= 0) missingFields.push('Amount (Must be a valid positive number)');
    if (!expenseDate) {
      missingFields.push('Expense Date (Please select date)');
    } else if (ticketCreatedDateIso && expenseDate < ticketCreatedDateIso) {
      missingFields.push(`Expense Date (${formatToDdMmYyyy(expenseDate)}) cannot be before the Ticket Creation Date (${ticketCreatedDateFormatted})`);
    }
    if (isRemarksRequired && !remarks.trim()) {
      missingFields.push(`Remarks / Description (Mandatory for category "${selectedExpenseTypeObj?.expense_name || 'selected category'}")`);
    }
    if (isReceiptRequired && existingReceipts.length === 0 && attachedMediaList.length === 0) {
      missingFields.push(`Expense Bill / Receipt (Attachment is mandatory for category "${selectedExpenseTypeObj?.expense_name || 'selected category'}")`);
    }
    if (editingExpense.is_credit && !editVendorId) {
      missingFields.push('Vendor (Required for Credit Bills)');
    }
    if (editVendorBusy) {
      missingFields.push('Vendor (Finish adding or editing the vendor first)');
    }

    if (missingFields.length > 0) {
      if (missingFields.length === 1) {
        setFormError(missingFields[0]);
      } else {
        setFormError(`Please fill in all required fields:\n• ${missingFields.join('\n• ')}`);
      }
      return;
    }

    const currentUpdatingId = editingExpense.expense_id;
    setUpdatingExpenseId(currentUpdatingId);

    const payload: any = {
      ticket: parseInt(selectedTicketId, 10),
      worker: selectedWorkerId ? parseInt(selectedWorkerId, 10) : currentUser?.id,
      expense_type: parseInt(selectedExpenseTypeId, 10),
      amount: parseFloat(amount),
      expense_date: expenseDate,
      // Store ids are text codes such as "003": send them as-is (parseInt would drop the leading zeros)
      responsible_store: selectedTicketStore?.storeId ? String(selectedTicketStore.storeId) : (selectedStoreId ? String(selectedStoreId) : null),
      remarks: remarks.trim() || undefined,
      ...(editingExpense.is_credit && editVendorId ? { vendor: parseInt(editVendorId, 10) } : {}),
    };

    try {
      const res = await fetch(`${API_URL}/finance/expense/${editingExpense.expense_id}/`, {
        method: 'PATCH',
        headers: {
          'Authorization': `Token ${token}`,
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) {
        let msg = 'Failed to update expense';
        if (data && typeof data === 'object') {
          if (data.detail) msg = data.detail;
          else {
            const errEntries = Object.entries(data).map(([field, errs]) => `${field}: ${Array.isArray(errs) ? errs.join(', ') : errs}`);
            if (errEntries.length) msg = errEntries.join(' • ');
          }
        }
        throw new Error(msg);
      }

      // Upload newly attached media files if any
      if (attachedMediaList.length > 0) {
        const uploadPromises = attachedMediaList.map(async (item) => {
          const mediaFormData = new FormData();
          if (selectedTicketId) mediaFormData.append('ticket', String(selectedTicketId));
          mediaFormData.append('file_url', item.file);
          mediaFormData.append('file_name', item.file.name);
          const workerId = selectedWorkerId || currentUser?.user_id || currentUser?.id;
          if (workerId) {
            mediaFormData.append('uploaded_by', String(workerId));
          }
          mediaFormData.append('expense', String(editingExpense.expense_id));
          if (item.rotation) {
            mediaFormData.append('rotation', String(item.rotation));
          }

          const mRes = await fetch(`${API_URL}/common/media/`, {
            method: 'POST',
            headers: { 'Authorization': `Token ${token}` },
            body: mediaFormData
          });
          if (!mRes.ok) {
            console.error('Failed to upload receipt file for expense:', item.file.name);
          }
        });

        await Promise.all(uploadPromises);
      }

      resetForm();
      setEditingExpense(null);
      if (onRefresh) {
        await onRefresh();
      } else {
        window.location.reload();
      }
    } catch (err: any) {
      setFormError(err.message || 'Failed to update expense.');
    } finally {
      setUpdatingExpenseId(null);
    }
  };

  const totalAmount = useMemo(() => {
    if (propServerTotalAmount !== undefined && propServerTotalAmount !== null) {
      return propServerTotalAmount;
    }
    return filteredExpenses.reduce((sum, e) => sum + (parseFloat(String(e.amount)) || 0), 0);
  }, [propServerTotalAmount, filteredExpenses]);

  const paginatedExpenses = useMemo(() => {
    if (isServerPaginated) return expenses;
    const start = (currentPage - 1) * itemsPerPage;
    return filteredExpenses.slice(start, start + itemsPerPage);
  }, [isServerPaginated, expenses, filteredExpenses, currentPage, itemsPerPage]);

  // Sorting state
  const [localSortField, setLocalSortField] = useState<string>('expense_date');
  const [localSortDirection, setLocalSortDirection] = useState<'asc' | 'desc'>('desc');

  const currentSortField = propSortField !== undefined ? propSortField : localSortField;
  const currentSortDirection = propSortDirection !== undefined ? propSortDirection : localSortDirection;

  const handleSort = (field: string) => {
    let nextDirection: 'asc' | 'desc' = 'asc';
    if (currentSortField === field) {
      nextDirection = currentSortDirection === 'asc' ? 'desc' : 'asc';
    } else {
      nextDirection = (field === 'amount' || field === 'expense_id' || field === 'expense_date') ? 'desc' : 'asc';
    }
    if (propOnSortChange) {
      propOnSortChange(field, nextDirection);
    } else {
      setLocalSortField(field);
      setLocalSortDirection(nextDirection);
    }
  };

  const sortedExpenses = useMemo(() => {
    const list = [...paginatedExpenses];
    if (!currentSortField) return list;
    return list.sort((a: any, b: any) => {
      let valA: any = '';
      let valB: any = '';

      if (currentSortField === 'expense_id') {
        valA = Number(a.expense_id || 0);
        valB = Number(b.expense_id || 0);
        return currentSortDirection === 'asc' ? valA - valB : valB - valA;
      } else if (currentSortField === 'amount') {
        valA = parseFloat(String(a.amount || 0));
        valB = parseFloat(String(b.amount || 0));
        return currentSortDirection === 'asc' ? valA - valB : valB - valA;
      } else if (currentSortField === 'expense_date') {
        valA = new Date(a.expense_date || 0).getTime();
        valB = new Date(b.expense_date || 0).getTime();
        return currentSortDirection === 'asc' ? valA - valB : valB - valA;
      } else if (currentSortField === 'category') {
        valA = (a.expense_type_detail?.expense_name || (typeof a.expense_type === 'object' ? a.expense_type?.expense_name : '') || '').toLowerCase();
        valB = (b.expense_type_detail?.expense_name || (typeof b.expense_type === 'object' ? b.expense_type?.expense_name : '') || '').toLowerCase();
      } else if (currentSortField === 'remarks') {
        valA = (a.remarks || '').toLowerCase();
        valB = (b.remarks || '').toLowerCase();
      } else if (currentSortField === 'worker') {
        const workerA = a.worker_detail || (typeof a.worker === 'object' ? a.worker : null);
        const workerB = b.worker_detail || (typeof b.worker === 'object' ? b.worker : null);
        valA = (workerA?.full_name || workerA?.username || '').toLowerCase();
        valB = (workerB?.full_name || workerB?.username || '').toLowerCase();
      } else if (currentSortField === 'ticket') {
        const rawTicketA = a.ticket_details || a.ticket;
        const rawTicketB = b.ticket_details || b.ticket;
        valA = (typeof rawTicketA === 'object' && rawTicketA ? (rawTicketA.work_order_no || `${rawTicketA.ticket_id || ''}`) : `${rawTicketA || ''}`).toLowerCase();
        valB = (typeof rawTicketB === 'object' && rawTicketB ? (rawTicketB.work_order_no || `${rawTicketB.ticket_id || ''}`) : `${rawTicketB || ''}`).toLowerCase();
      } else if (currentSortField === 'sub_department') {
        valA = (a.ticket_details?.sub_department_name || a.sub_department_name || (typeof a.ticket === 'object' && a.ticket?.nature?.sub_department?.sub_department_name) || '').toLowerCase();
        valB = (b.ticket_details?.sub_department_name || b.sub_department_name || (typeof b.ticket === 'object' && b.ticket?.nature?.sub_department?.sub_department_name) || '').toLowerCase();
      }

      if (valA < valB) return currentSortDirection === 'asc' ? -1 : 1;
      if (valA > valB) return currentSortDirection === 'asc' ? 1 : -1;
      return 0;
    });
  }, [paginatedExpenses, currentSortField, currentSortDirection]);

  const renderSortHeader = (field: string, label: string, className = "px-4 py-3", alignRight = false) => {
    const isActive = currentSortField === field;
    return (
      <th className={`${className} select-none`}>
        <button
          type="button"
          onClick={() => handleSort(field)}
          className={`inline-flex items-center gap-1 font-bold uppercase tracking-wider transition-colors cursor-pointer group hover:text-primary ${isActive ? 'text-primary dark:text-primary font-extrabold' : 'text-on-surface-variant'
            } ${alignRight ? 'ml-auto justify-end' : ''}`}
          title={`Sort by ${label} (${isActive ? (currentSortDirection === 'asc' ? 'Ascending' : 'Descending') : 'Click to sort'})`}
        >
          <span>{label}</span>
          <span className={`inline-flex items-center justify-center shrink-0 transition-all ${isActive ? 'text-primary' : 'text-on-surface-variant/40 group-hover:text-primary'
            }`}>
            {isActive ? (
              currentSortDirection === 'asc' ? (
                <ArrowUp className="w-3 h-3 stroke-[2.5]" />
              ) : (
                <ArrowDown className="w-3 h-3 stroke-[2.5]" />
              )
            ) : (
              <ArrowUpDown className="w-3 h-3 opacity-40 group-hover:opacity-100" />
            )}
          </span>
        </button>
      </th>
    );
  };

  const pendingApprovalsCount = useMemo(() => {
    if (!approvalsProps?.displayedApprovals) return 0;
    return approvalsProps.displayedApprovals.filter(a => {
      const type = a.target_summary?.type || (a.claim ? 'Bundle' : (a.ledger ? 'Ledger' : 'Expense'));
      return type === 'Expense' && a.status === 'Pending';
    }).length;
  }, [approvalsProps]);

  // Helper to extract approval data and workflow pipeline for an expense
  const getExpenseApprovalGroup = (exp: ExpenseItem) => {
    // 1. Direct approval instances on the expense object from API serializer
    const expDirectInstances: ApprovalInstanceItem[] = (exp as any).approval_instances || [];

    // 2. Global matching approval instances
    const allApprovals = [
      ...(approvalsProps?.approvals || []),
      ...(approvalsProps?.displayedApprovals || []),
      ...(approvalsProps?.roleFilteredApprovals || [])
    ];

    const directPending = expDirectInstances.find(a => a.status === 'Pending');
    const globalPending = !exp.approved ? allApprovals.find(a =>
      (a.expense === exp.expense_id ||
        a.expense_id === exp.expense_id ||
        (a.target_summary?.type === 'Expense' && a.target_summary?.id === exp.expense_id)) &&
      a.status === 'Pending'
    ) : undefined;
    const activePending = directPending || globalPending;

    const matchingApp = activePending || expDirectInstances[0] || allApprovals.find(a =>
      a.expense === exp.expense_id ||
      a.expense_id === exp.expense_id ||
      (a.target_summary?.type === 'Expense' && a.target_summary?.id === exp.expense_id)
    ) || null;

    // Combine history items without duplicates, keeping latest order
    const rawHistory: ApprovalInstanceItem[] = [
      ...expDirectInstances,
      ...((matchingApp?.approval_history as ApprovalInstanceItem[]) || []),
      ...(matchingApp ? [matchingApp] : [])
    ];
    const seenInstanceIds = new Set<number | string>();
    const historyItems: ApprovalInstanceItem[] = [];
    for (const item of rawHistory) {
      const id = item.instance_id || (item as any).id;
      if (id) {
        if (!seenInstanceIds.has(id)) {
          seenInstanceIds.add(id);
          historyItems.push(item);
        }
      } else {
        historyItems.push(item);
      }
    }

    // Try to find full workflow steps (e.g. all 4 levels)
    let workflowSteps: ApprovalStepInfo[] = [];
    if (matchingApp?.workflow_steps && matchingApp.workflow_steps.length > 0) {
      workflowSteps = matchingApp.workflow_steps;
    } else {
      for (const inst of expDirectInstances) {
        if (inst.workflow_steps && inst.workflow_steps.length > 0) {
          workflowSteps = inst.workflow_steps;
          break;
        }
      }
    }

    if (workflowSteps.length === 0 && allApprovals.length > 0) {
      const anyExpenseApp = allApprovals.find(a => a.workflow_steps && a.workflow_steps.length > 0 && (a.target_summary?.type === 'Expense' || a.expense || a.expense_id));
      if (anyExpenseApp?.workflow_steps) {
        workflowSteps = anyExpenseApp.workflow_steps;
      }
    }

    if (matchingApp || historyItems.length > 0) {
      if (workflowSteps.length > 0 && historyItems.length > 0) {
        historyItems[0] = { ...historyItems[0], workflow_steps: workflowSteps };
      }

      const hasPendingApproval = !exp.approved && historyItems.some(i => i.status === 'Pending');

      return {
        app: matchingApp,
        group: {
          label: `Expense ${exp.expense_id}`,
          type: 'Expense' as const,
          id: exp.expense_id,
          items: historyItems,
          isApproved: exp.approved || !hasPendingApproval,
          remarks: typeof exp.remarks === 'string' ? exp.remarks : ''
        }
      };
    }

    if (exp.approved) {
      const approvedItems = workflowSteps.length > 0 ? workflowSteps.map(s => ({
        instance_id: exp.expense_id,
        step_id: s.step_id,
        step_name: s.step_name,
        step_order: s.step_order,
        assigned_role_name: s.assigned_role_name || 'Finance / Admin',
        assigned_users_names: s.assigned_users_names || [],
        status: 'Approved' as const,
        created_at: exp.expense_date || '',
        workflow_steps: workflowSteps
      })) : [
        {
          instance_id: exp.expense_id,
          step_name: 'Approval',
          step_order: 1,
          assigned_role_name: 'Finance / Admin',
          status: 'Approved' as const,
          created_at: exp.expense_date || ''
        }
      ];

      return {
        app: null,
        group: {
          label: `Expense ${exp.expense_id}`,
          type: 'Expense' as const,
          id: exp.expense_id,
          items: approvedItems as any,
          isApproved: true
        }
      };
    }

    // Pending approval fallback for expense items without a workflow instance record
    const approveRequired = (exp.expense_type_detail as any)?.approve_required !== false && (exp.expense_type as any)?.approve_required !== false;
    if (!exp.approved && approveRequired) {
      const fallbackItems = workflowSteps.length > 0 ? workflowSteps.map((s, idx) => ({
        instance_id: exp.expense_id,
        step_id: s.step_id,
        step_name: s.step_name,
        step_order: s.step_order,
        assigned_role_name: s.assigned_role_name || 'Authorized Approver',
        assigned_users_names: s.assigned_users_names || [],
        status: idx === 0 ? ('Pending' as const) : ('Pending' as const),
        created_at: exp.expense_date || '',
        can_action: idx === 0,
        expense: exp.expense_id,
        expense_id: exp.expense_id,
        is_direct_expense: true,
        workflow_steps: workflowSteps
      })) : [
        {
          instance_id: exp.expense_id,
          step_name: 'Expense Approval',
          step_order: 1,
          assigned_role_name: 'Authorized Approver',
          status: 'Pending' as const,
          created_at: exp.expense_date || '',
          can_action: true,
          expense: exp.expense_id,
          expense_id: exp.expense_id,
          is_direct_expense: true
        }
      ];

      return {
        app: fallbackItems[0] as any,
        group: {
          label: `Expense ${exp.expense_id}`,
          type: 'Expense' as const,
          id: exp.expense_id,
          items: fallbackItems as any,
          isApproved: false
        }
      };
    }

    return null;
  };

  // Inline approval / rework action handler with remarks (and optional Approve as Credit)
  const handleInlineExpenseAction = async (
    exp: ExpenseItem,
    action: 'APPROVED' | 'REWORK',
    markAsCredit?: boolean
  ) => {
    const approvalData = getExpenseApprovalGroup(exp);
    let remark = (expenseRemarks[exp.expense_id] || '').trim();

    if (action === 'REWORK' && !remark) {
      setReworkErrors(prev => ({ ...prev, [exp.expense_id]: 'Please enter a reason for rework' }));
      return;
    }

    // Clear error on this expense
    setReworkErrors(prev => {
      if (!prev[exp.expense_id]) return prev;
      const next = { ...prev };
      delete next[exp.expense_id];
      return next;
    });

    let vendorId: number | undefined;
    if (action === 'APPROVED' && markAsCredit) {
      const vendor = await askVendor({
        title: 'Approve as Credit Bill',
        description: `Select the vendor for Expense #${exp.expense_id}. A vendor is required for Credit Bills.`,
        confirmLabel: 'Approve as Credit',
        initialVendorId: exp.vendor ?? null,
      });
      if (!vendor) return;
      vendorId = vendor.vendor_id;
    }

    setActioningExpenseId(exp.expense_id);
    setActioningActionType(action === 'APPROVED' && markAsCredit ? 'APPROVED_CREDIT' : action);

    try {
      if (approvalsProps?.handleActionApproval) {
        if (approvalData?.app && !(approvalData.app as any).is_direct_expense) {
          await (approvalsProps.handleActionApproval as any)(
            action,
            remark,
            approvalData.app,
            undefined,
            undefined,
            markAsCredit,
            vendorId
          );
        } else {
          const directApp: any = {
            instance_id: exp.expense_id,
            expense_id: exp.expense_id,
            is_direct_expense: true
          };
          await (approvalsProps.handleActionApproval as any)(
            action,
            remark,
            directApp,
            undefined,
            undefined,
            markAsCredit,
            vendorId
          );
        }
      } else {
        const res = await fetch(`${API_URL}/finance/expense/${exp.expense_id}/action/`, {
          method: 'POST',
          headers: {
            'Authorization': `Token ${token}`,
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            action,
            remarks: remark,
            ...(typeof markAsCredit === 'boolean' ? { mark_as_credit: markAsCredit } : {}),
            ...(vendorId ? { vendor: vendorId } : {})
          })
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.detail || 'Failed to action expense');
        }
        if (onRefresh) {
          setIsRefreshing(true);
          try {
            await onRefresh();
          } finally {
            setIsRefreshing(false);
          }
        }
      }
    } catch (err: any) {
      setReworkErrors(prev => ({ ...prev, [exp.expense_id]: err.message || 'Failed to action expense' }));
    } finally {
      setActioningExpenseId(null);
      setActioningActionType(null);
    }
  };

  // Mark / Unmark an already-approved unclaimed expense as Credit Bill (Payable to Office Admin at Main CO)
  const handleToggleCreditMark = async (exp: ExpenseItem, targetCredit: boolean) => {
    if (togglingCreditExpenseId === exp.expense_id) return;

    if (!targetCredit) {
      const confirmed = await confirmPopup({
        preset: 'approve',
        title: 'Revert Credit Bill to Worker Expense',
        description: `Unmark Expense #${exp.expense_id} from Credit Bills? The cash reimbursement will go back to the original technician instead of Office Staff.`,
        button1: 'Cancel',
        button2: 'Unmark Credit',
        variant: 'warning',
      });
      if (!confirmed) return;
    }

    let vendorId: number | undefined;
    if (targetCredit) {
      const vendor = await askVendor({
        title: 'Move to Credit Bills',
        description: `Select the vendor for Expense #${exp.expense_id}. A vendor is required to move it to Credit Bills.`,
        confirmLabel: 'Move to Credit Bill',
        initialVendorId: exp.vendor ?? null,
      });
      if (!vendor) return;
      vendorId = vendor.vendor_id;
    }

    setTogglingCreditExpenseId(exp.expense_id);
    setBulkActionMsg(null);
    try {
      const res = await fetch(`${API_URL}/finance/expense/${exp.expense_id}/mark-credit/`, {
        method: 'POST',
        headers: {
          'Authorization': `Token ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ is_credit: targetCredit, ...(vendorId ? { vendor: vendorId } : {}) }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || 'Failed to update Credit Bill status.');
      }
      setBulkActionMsg({
        type: 'success',
        text:
          data?.message ||
          (targetCredit
            ? `Expense #${exp.expense_id} marked as Credit Bill (Main Cash Office).`
            : `Expense #${exp.expense_id} reverted to Worker Expense.`),
      });
      if (onRefresh) {
        await onRefresh();
      }
      setTimeout(() => setBulkActionMsg(null), 5000);
    } catch (err: any) {
      setBulkActionMsg({
        type: 'error',
        text: err?.message || 'Unable to update Credit Bill status.',
      });
    } finally {
      setTogglingCreditExpenseId(null);
    }
  };

  // Pending Expenses that the current logged-in user is authorized to action right now
  const pendingExpenses = useMemo(() => {
    return filteredExpenses.filter((exp: any) => {
      const rawStatus = exp.status_display || (exp.approved ? 'Approved' : 'Pending Approval');
      const approvalData = getExpenseApprovalGroup(exp);
      const activePendingInstance = approvalData?.group?.items?.find(i => i.status === 'Pending');
      const isPaid = Boolean(exp.is_paid || rawStatus === 'Paid' || (exp.claim && (exp.claim.status === 'Paid' || exp.claim_status === 'Paid')));
      const isApproved = isPaid || exp.approved === true || rawStatus === 'Approved';
      const isRework = !isApproved && !activePendingInstance && (
        rawStatus === 'Rework' ||
        (approvalData?.app?.status === 'Rework')
      );
      const isRejected = !isApproved && !activePendingInstance && !isRework && (
        rawStatus === 'Rejected' ||
        (approvalData?.app?.status === 'Rejected')
      );
      const requiresApproval = (exp.expense_type_detail as any)?.approve_required !== false && (exp.expense_type as any)?.approve_required !== false;
      if (isPaid || isApproved || isRework || isRejected || !requiresApproval) return false;

      // Check if current user is authorized to approve this specific active pending step
      if (isAdmin) return true;

      const activeApp: any = activePendingInstance || approvalData?.app;
      if (activeApp?.can_action === true) return true;
      if (!activeApp) return false;

      const currentUserId = currentUser?.id ?? currentUser?.user_id;
      const currentUsername = currentUser?.username;
      const currentRoleName = (
        (currentUser?.role as any)?.role_name ||
        (typeof currentUser?.role === 'string' ? currentUser.role : '') ||
        currentUser?.role_name ||
        ''
      ).toLowerCase().trim();

      const currentStepInfo = activeApp.workflow_steps?.find(
        (s: any) => s.step_id === activeApp.step_id || s.step_name === activeApp.step_name || s.step_order === activeApp.step_order
      );

      const assignedUserIds: any[] = currentStepInfo?.assigned_users_ids || activeApp?.assigned_users_ids || [];
      const assignedUserNames: string[] = currentStepInfo?.assigned_users_names || activeApp?.assigned_users_names || [];

      if (assignedUserIds.length > 0 || assignedUserNames.length > 0) {
        return Boolean(
          (currentUserId && assignedUserIds.some(id => String(id) === String(currentUserId))) ||
          (currentUsername && assignedUserNames.some(u => u.toLowerCase() === currentUsername.toLowerCase())) ||
          (currentUser?.full_name && assignedUserNames.some(u => u.toLowerCase() === currentUser.full_name.toLowerCase()))
        );
      }

      const stepRoleName = (currentStepInfo?.assigned_role_name || activeApp?.assigned_role_name || '').toLowerCase().trim();
      return Boolean(stepRoleName && currentRoleName && stepRoleName === currentRoleName);
    });
  }, [filteredExpenses, approvalsProps, isAdmin, currentUser]);

  const handleSelectAllPending = () => {
    const pendingIds = pendingExpenses.map(e => e.expense_id);
    if (selectedExpenseIdsForBulk.length === pendingIds.length && pendingIds.length > 0) {
      setSelectedExpenseIdsForBulk([]);
    } else {
      setSelectedExpenseIdsForBulk(pendingIds);
    }
  };

  const handleToggleSelectExpense = (id: number) => {
    setSelectedExpenseIdsForBulk(prev =>
      prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]
    );
  };

  const handleBulkApprove = async (idsToApprove?: number[], markAsCredit = false) => {
    const ids = idsToApprove || selectedExpenseIdsForBulk;
    if (ids.length === 0) return;

    let vendorId: number | undefined;
    if (markAsCredit) {
      // The vendor dialog doubles as the confirmation for a credit approval.
      const vendor = await askVendor({
        title: 'Approve Pending Expenses as Credit Bills',
        description: `Approve ${ids.length} pending expense(s) and mark them as Credit Bills linked to you for Main Cash Office collection. Select the vendor they are owed to.`,
        confirmLabel: `Approve ${ids.length} as Credit`,
      });
      if (!vendor) return;
      vendorId = vendor.vendor_id;
    } else {
      const confirmed = await confirmPopup({
        preset: 'approve',
        title: 'Approve Pending Expenses',
        description: `Are you sure you want to approve all ${ids.length} pending expense(s)?`,
        button1: 'Cancel',
        button2: 'Approve All',
        variant: 'primary',
      });
      if (!confirmed) return;
    }

    setBulkApproving(true);
    setBulkActionMsg(null);

    // Process in batches of 50 to prevent NGINX / Gunicorn 504 Gateway Timeouts
    const BATCH_SIZE = 50;
    const totalBatches = Math.ceil(ids.length / BATCH_SIZE);
    let totalApproved = 0;
    const allErrors: string[] = [];

    try {
      for (let i = 0; i < ids.length; i += BATCH_SIZE) {
        const chunk = ids.slice(i, i + BATCH_SIZE);
        const batchNum = Math.floor(i / BATCH_SIZE) + 1;

        if (totalBatches > 1) {
          setBulkActionMsg({
            type: 'info',
            text: `Approving batch ${batchNum} of ${totalBatches} (${Math.min(i + BATCH_SIZE, ids.length)}/${ids.length} expenses)...`
          });
        }

        const res = await fetch(`${API_URL}/finance/expense/bulk-approve/`, {
          method: 'POST',
          headers: {
            'Authorization': `Token ${token}`,
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            expense_ids: chunk,
            comments: markAsCredit ? 'Bulk approved as Credit Bill' : 'Bulk approved',
            ...(markAsCredit ? { mark_as_credit: true, vendor: vendorId } : {})
          })
        });

        const text = await res.text();
        let data: any = null;
        try {
          data = JSON.parse(text);
        } catch {
          allErrors.push(`Batch ${batchNum} failed: Server returned non-JSON response (${res.status} ${res.statusText})`);
          continue;
        }

        if (!res.ok) {
          const detail = data?.detail || (Array.isArray(data?.errors) ? data.errors.join(', ') : 'Approval failed');
          allErrors.push(`Batch ${batchNum}: ${detail}`);
          continue;
        }

        const approvedCount = data.approved_count ?? chunk.length;
        totalApproved += approvedCount;
        if (Array.isArray(data.errors) && data.errors.length > 0) {
          allErrors.push(...data.errors);
        }
      }

      if (totalApproved > 0 && allErrors.length === 0) {
        setBulkActionMsg({
          type: 'success',
          text: `Successfully approved all ${totalApproved} expense(s)!`
        });
      } else if (totalApproved > 0 && allErrors.length > 0) {
        setBulkActionMsg({
          type: 'warning',
          text: `Approved ${totalApproved} expense(s). Encountered ${allErrors.length} issue(s): ${allErrors.slice(0, 2).join('; ')}`
        });
      } else {
        setBulkActionMsg({
          type: 'error',
          text: allErrors.slice(0, 4).join('; ') || 'Bulk approval failed.'
        });
      }

      setSelectedExpenseIdsForBulk([]);
      if (onRefresh) {
        setIsRefreshing(true);
        try {
          await onRefresh();
        } finally {
          setIsRefreshing(false);
        }
      }
      setTimeout(() => setBulkActionMsg(null), 6000);
    } catch (err: any) {
      setBulkActionMsg({
        type: 'error',
        text: err.message || 'Error occurred during bulk approval.'
      });
    } finally {
      setBulkApproving(false);
    }
  };

  // Render Visual Stepper Pipeline UI (Start -> Steps -> End)
  const renderApprovalStepper = (group: { label: string; type: 'Bundle' | 'Ledger' | 'Expense'; id: number; items: ApprovalInstanceItem[]; isApproved?: boolean; remarks?: string }, compact = false) => {
    let steps: ApprovalStepInfo[] = [];
    for (const item of group.items) {
      if (item.workflow_steps && item.workflow_steps.length > 0) {
        steps = item.workflow_steps;
        break;
      }
    }

    if (steps.length === 0 && approvalsProps?.approvals) {
      const matchInAll = approvalsProps.approvals.find(a =>
        (a.workflow_steps && a.workflow_steps.length > 0) &&
        (a.target_summary?.type === group.type || (group.type === 'Expense' && (a.expense || a.expense_id)))
      );
      if (matchInAll?.workflow_steps) {
        steps = matchInAll.workflow_steps;
      }
    }

    if (steps.length === 0) {
      const stepNamesSeen = new Set<string>();
      group.items.forEach(i => {
        if (!stepNamesSeen.has(i.step_name)) {
          stepNamesSeen.add(i.step_name);
          steps.push({
            step_id: steps.length + 1,
            step_order: steps.length + 1,
            step_name: i.step_name,
            assigned_role_name: i.assigned_role_name || ''
          });
        }
      });
    }

    // Find the current active step index if pending
    const activePendingItem = group.items.find(i => i.status === 'Pending');

    // Is the overall pipeline completely finished/approved?
    const isFinished = !activePendingItem && (
      group.isApproved ||
      (steps.length > 0 && group.items.some(i => i.status === 'Approved' && ((i as any).is_final_step || i.step_order === steps.length))) ||
      (group.items.length > 0 && group.items.every(i => i.status === 'Approved'))
    );
    const activePendingOrder: number = (activePendingItem && typeof activePendingItem.step_order === 'number') ? activePendingItem.step_order : (isFinished ? steps.length + 1 : 1);

    return (
      <div className={compact ? "p-1.5 bg-transparent overflow-x-auto" : "p-4 bg-surface-container-low border border-outline-variant/60 rounded overflow-x-auto shadow-2xs"}>
        <div className={`flex items-start justify-between px-1 py-1 w-full ${compact ? 'min-w-[440px] lg:min-w-0' : 'min-w-[540px] lg:min-w-0'}`}>
          {/* START NODE */}
          <div className={`flex flex-col items-center shrink-0 ${compact ? 'w-12' : 'w-16'}`}>
            <div className={`${compact ? 'w-6 h-6 text-[9px]' : 'w-7 h-7 text-[10px]'} rounded-full bg-emerald-500/20 text-emerald-600 dark:text-emerald-400 flex items-center justify-center font-bold border border-emerald-500/40 shrink-0`}>
              Start
            </div>
            <span className="text-[9px] text-on-surface-variant mt-0.5 font-medium">Submitted</span>
          </div>

          {/* STEP NODES & CONNECTORS */}
          {steps.map((step, idx) => {
            const stepOrderNum = typeof step.step_order === 'number' ? step.step_order : (idx + 1);
            const stepInst = group.items.find(i => (i.step_name === step.step_name || i.step_order === step.step_order) && i.status === 'Pending')
              || group.items.find(i => i.step_name === step.step_name || i.step_order === step.step_order);

            const isPending = !isFinished && (activePendingItem ? (stepOrderNum === activePendingOrder) : (stepInst?.status === 'Pending'));
            const isApproved = !isPending && (isFinished || (activePendingItem ? (stepOrderNum < activePendingOrder && stepInst?.status === 'Approved') : (stepInst?.status === 'Approved')));
            const isRejected = !isFinished && !activePendingItem && (stepInst?.status === 'Rejected');
            const isRework = !isFinished && !activePendingItem && (stepInst?.status === 'Rework');
            const isUpcoming = !isApproved && !isPending && !isRejected && !isRework;

            let circleClass = "bg-surface-container-high text-on-surface-variant border-outline";
            let labelBadge = step.assigned_role_name;
            if (step.assigned_users_names && step.assigned_users_names.length > 0) {
              labelBadge = `${step.assigned_role_name ? step.assigned_role_name + ': ' : ''}${step.assigned_users_names.join(', ')}`;
            }
            let iconNode: React.ReactNode = step.step_order;

            const actionUserDisplay = stepInst?.action_by_full_name || stepInst?.action_by_username || (typeof (stepInst as any)?.action_by === 'object' ? ((stepInst as any).action_by?.full_name || (stepInst as any).action_by?.username) : '') || '';

            if (isApproved) {
              circleClass = "bg-emerald-500 text-white border-emerald-600 font-bold shadow-sm";
              iconNode = <Check className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />;
              labelBadge = actionUserDisplay ? `Approved by ${actionUserDisplay}` : `Approved (${labelBadge || 'Level ' + stepOrderNum})`;
            } else if (isPending) {
              circleClass = "bg-amber-500 text-white border-amber-600 font-bold animate-pulse shadow-md ring-2 ring-amber-500/30";
              iconNode = step.step_order;
              labelBadge = `Pending (${labelBadge || 'Level ' + stepOrderNum})`;
            } else if (isRejected) {
              circleClass = "bg-error text-on-error border-error font-bold shadow-sm";
              iconNode = <X className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />;
              labelBadge = `Rejected by ${actionUserDisplay || 'User'}`;
            } else if (isRework) {
              circleClass = "bg-purple-600 text-white border-purple-700 font-bold shadow-sm";
              iconNode = <RotateCcw className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />;
              labelBadge = `Rework requested by ${actionUserDisplay || 'User'}`;
            } else if (isUpcoming) {
              circleClass = "bg-surface-container text-on-surface-variant/70 border-outline-variant/60";
              iconNode = step.step_order;
              labelBadge = `Upcoming (${labelBadge || 'Level ' + stepOrderNum})`;
            }

            // Connector line before this step (from previous node)
            const isPrevCompleted = idx === 0 ? true : (isFinished || (stepOrderNum <= activePendingOrder));

            return (
              <React.Fragment key={step.step_id || idx}>
                {/* CONNECTOR LINE */}
                <div className={`flex-1 h-0.5 mx-1 ${compact ? 'mt-3' : 'mt-3.5'} transition-colors ${isPrevCompleted && (isApproved || isPending) ? 'bg-emerald-500' : 'bg-outline-variant'}`} />

                {/* STEP NODE */}
                <div className={`flex flex-col items-center text-center shrink-0 ${compact ? 'w-[130px]' : 'w-[170px]'}`}>
                  <div className={`${compact ? 'w-6 h-6 text-[10px]' : 'w-7 h-7 text-xs'} rounded-full flex items-center justify-center transition-all border shrink-0 ${circleClass}`}>
                    {iconNode}
                  </div>
                  <span className={`${compact ? 'text-[10px]' : 'text-[11px]'} font-semibold text-on-surface mt-1 line-clamp-1 w-full`}>{step.step_name}</span>
                  <span className="text-[9px] text-on-surface-variant line-clamp-1 w-full">{labelBadge}</span>

                  {stepInst && stepInst.actioned_at && (
                    <span className="text-[8px] text-on-surface-variant mt-0.5">
                      {new Date(stepInst.actioned_at).toLocaleDateString()}
                    </span>
                  )}

                  {(() => {
                    const stepNameNormalized = (step.step_name || '').toLowerCase().trim();
                    const collectedComments: Array<{
                      comment: string;
                      author?: string;
                      status?: string;
                      date?: string;
                    }> = [];

                    const seenComments = new Set<string>();

                    // Gather comments from all approval history instances for this step
                    group.items.forEach(i => {
                      const itemStepName = (i.step_name || '').toLowerCase().trim();
                      if (itemStepName === stepNameNormalized || i.step_order === step.step_order) {
                        if (i.comments && String(i.comments).trim()) {
                          const cleanComment = String(i.comments).trim();
                          const authorName = i.action_by_full_name || i.action_by_username || (typeof (i as any).action_by === 'object' ? ((i as any).action_by?.full_name || (i as any).action_by?.username) : (i as any).action_by) || '';
                          const key = `${cleanComment}_${authorName}`;
                          if (!seenComments.has(key)) {
                            seenComments.add(key);
                            collectedComments.push({
                              comment: cleanComment,
                              author: authorName,
                              status: i.status,
                              date: i.actioned_at ? new Date(i.actioned_at).toLocaleDateString() : undefined
                            });
                          }
                        }
                      }
                    });

                    if (collectedComments.length === 0) return null;

                    return (
                      <div className="mt-1.5 p-1.5 rounded bg-surface-container border border-outline-variant text-[10px] text-on-surface w-full shadow-xs text-left font-sans space-y-1">
                        <div className="flex items-center gap-1 font-semibold text-[8px] text-primary not-italic uppercase tracking-wider">
                          <MessageSquare className="w-2.5 h-2.5 shrink-0" /> Comment{collectedComments.length > 1 ? `s (${collectedComments.length})` : ''}:
                        </div>
                        {collectedComments.map((c, cIdx) => (
                          <div key={cIdx} className={`text-[9px] ${cIdx > 0 ? 'pt-1 border-t border-outline-variant/60' : ''}`}>
                            <p className="italic text-on-surface font-normal">"{c.comment}"</p>
                            {(c.author || c.date) && (
                              <span className="text-[8px] text-on-surface-variant/80 block mt-0.5 font-medium">
                                - {c.author} {c.date ? `(${c.date})` : ''}
                              </span>
                            )}
                          </div>
                        ))}
                      </div>
                    );
                  })()}
                </div>
              </React.Fragment>
            );
          })}

          {/* CONNECTOR LINE TO END */}
          <div className={`flex-1 h-0.5 mx-1 ${compact ? 'mt-3' : 'mt-3.5'} transition-colors ${isFinished ? 'bg-emerald-500' : 'bg-outline-variant'}`} />

          {/* END NODE */}
          <div className={`flex flex-col items-center shrink-0 ${compact ? 'w-12' : 'w-16'}`}>
            <div className={`${compact ? 'w-6 h-6 text-[9px]' : 'w-7 h-7 text-[10px]'} rounded-full flex items-center justify-center font-bold border shrink-0 ${isFinished ? 'bg-emerald-500 text-white border-emerald-600' : 'bg-surface-container-high text-on-surface-variant border-outline'}`}>
              End
            </div>
            <span className="text-[9px] text-on-surface-variant mt-0.5 font-medium">Approved</span>
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-4">
      {/* Summary Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <div className="p-4 rounded border border-outline-variant bg-surface-container">
          <span className="text-xs font-medium text-on-surface-variant block">Total Expenses Recorded</span>
          <span className="text-2xl font-semibold text-on-surface mt-1 block">
            {propTotalItems !== undefined ? propTotalItems : filteredExpenses.length}
          </span>
          <span className="text-xs text-on-surface-variant mt-1 block">{totalAmount.toFixed(3)} KD total</span>
        </div>
        <div className="p-4 rounded border border-outline-variant bg-surface-container">
          <span className="text-xs font-medium text-on-surface-variant block">Approved Expenses</span>
          <span className="text-2xl font-semibold text-emerald-500 mt-1 block">
            {serverApprovedCount !== undefined
              ? serverApprovedCount
              : filteredExpenses.filter(e => e.approved || (e.expense_type as any)?.approve_required === false).length}
          </span>
        </div>
        <div className="p-4 rounded border border-outline-variant bg-surface-container">
          <span className="text-xs font-medium text-on-surface-variant block">Pending Approval</span>
          <span className="text-2xl font-semibold text-amber-500 mt-1 block">
            {serverPendingCount !== undefined
              ? serverPendingCount
              : filteredExpenses.filter(e => !e.approved && (e.expense_type as any)?.approve_required !== false).length}
          </span>
        </div>
        <div className="p-4 rounded border border-outline-variant bg-surface-container">
          <span className="text-xs font-medium text-on-surface-variant block">Eligible (Unclaimed)</span>
          <span className="text-2xl font-semibold text-blue-500 mt-1 block">
            {serverUnclaimedCount !== undefined
              ? serverUnclaimedCount
              : filteredExpenses.filter(e => !e.is_claimed && !e.claim && (e.approved || (e.expense_type as any)?.approve_required === false)).length}
          </span>
        </div>
      </div>

      {/* Main Expenses Table */}
      <div className="border border-outline-variant rounded overflow-hidden bg-surface-container flex flex-col">
        <div className="p-3 bg-surface-container-low border-b border-outline-variant flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            {/* <span className="text-xs font-semibold text-on-surface">Expense Line Items</span> */}
            <span className="text-xs text-on-surface-variant font-medium">
              Showing {filteredExpenses.length} of {propTotalItems !== undefined ? propTotalItems : expenses.length}
            </span>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {/* Multi-line Stepper View Toggle — hidden when Approval Pipeline is disabled for Cash Office */}
            {!isPipelineDisabled && (
              <button
                type="button"
                onClick={() => setIsMultiLineView(prev => !prev)}
                className={`px-2.5 py-1.5 rounded border text-[11px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${isMultiLineView
                  ? 'bg-primary/15 border-primary text-primary dark:bg-primary/25 font-semibold shadow-2xs'
                  : 'border-outline-variant text-on-surface hover:bg-surface-container'
                  }`}
                title="Toggle multi-line view: shows approval steps & quick approve/rework buttons on every row"
              >
                <Rows3 className="w-3.5 h-3.5" />
                <span>{isMultiLineView ? 'Multi-line' : 'Multi-line'}</span>
              </button>
            )}

            {/* Global Inline Edit switch: when on, editable cells can be double-clicked to edit */}
            <button
              type="button"
              role="switch"
              aria-checked={inlineEditEnabled}
              onClick={() => {
                if (inlineEditEnabled) closeInlineEdit();
                setInlineEditEnabled(!inlineEditEnabled);
              }}
              className={`px-2.5 py-1.5 rounded border text-[11px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${inlineEditEnabled
                ? 'bg-primary/15 border-primary text-primary dark:bg-primary/25 font-semibold shadow-2xs'
                : 'border-outline-variant text-on-surface hover:bg-surface-container'
                }`}
              title={inlineEditEnabled
                ? 'Inline edit is ON: double-click Category, Remarks, Worker, Date or Amount to edit (click to turn off)'
                : 'Turn on inline edit: double-click cells to edit them in place'}
            >
              <Pencil className="w-3.5 h-3.5" />
              <span>Inline Edit</span>
              <span className={`relative inline-flex h-3.5 w-6 shrink-0 rounded-full transition-colors ${inlineEditEnabled ? 'bg-primary' : 'bg-outline-variant'}`}>
                <span className={`absolute top-0.5 h-2.5 w-2.5 rounded-full bg-white shadow-xs transition-all ${inlineEditEnabled ? 'left-3' : 'left-0.5'}`} />
              </span>
            </button>

            {/* Close All Button */}
            <button
              type="button"
              onClick={() => {
                setExpandedExpenseIds({});
                setIsMultiLineView(false);
              }}
              className="px-2.5 py-1.5 rounded border border-outline-variant text-[11px] font-medium text-on-surface hover:bg-surface-container flex items-center gap-1.5 transition-colors cursor-pointer"
              title="Collapse all opened accordions and multi-line rows (single-line view)"
            >
              <ChevronsUp className="w-3.5 h-3.5 text-on-surface-variant" />
              <span>Close All</span>
            </button>

            {pendingExpenses.length > 0 && (
              <>
                <button
                  type="button"
                  disabled={bulkApproving}
                  onClick={() => handleBulkApprove(selectedExpenseIdsForBulk.length > 0 ? selectedExpenseIdsForBulk : pendingExpenses.map(e => e.expense_id), false)}
                  className="px-3.5 py-1.5 rounded text-[11px] font-semibold flex items-center gap-1.5 transition-all shadow-sm cursor-pointer bg-emerald-600 hover:bg-emerald-700 text-white disabled:opacity-50 disabled:cursor-not-allowed"
                  title="Approve pending expenses for worker reimbursement"
                >
                  {bulkApproving ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Approving...</span>
                    </>
                  ) : (
                    <>
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>
                        {selectedExpenseIdsForBulk.length > 0
                          ? `Bulk Approve (${selectedExpenseIdsForBulk.length})`
                          : `Approve All Pending (${pendingExpenses.length})`}
                      </span>
                    </>
                  )}
                </button>
                {canMarkCredit && selectedExpenseIdsForBulk.length > 0 && (
                  <button
                    type="button"
                    disabled={bulkApproving}
                    onClick={() => handleBulkApprove(selectedExpenseIdsForBulk, true)}
                    className="px-3 py-1.5 rounded text-[11px] font-semibold flex items-center gap-1.5 transition-all shadow-sm cursor-pointer bg-indigo-600 hover:bg-indigo-700 text-white disabled:opacity-50 disabled:cursor-not-allowed"
                    title="Approve selected pending expenses and mark them as Credit Bills assigned to you (Main Cash Office)"
                  >
                    <CreditCard className="w-3.5 h-3.5" />
                    <span>Approve as Credit ({selectedExpenseIdsForBulk.length})</span>
                  </button>
                )}
              </>
            )}

            {onRefresh && (
              <button
                type="button"
                onClick={handleRefreshClick}
                disabled={isRefreshing || loading}
                className="px-2.5 py-1.5 rounded border border-outline-variant text-[11px] font-medium text-on-surface hover:bg-surface-container flex items-center gap-1.5 transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                title={isRefreshing ? "Refreshing Expenses..." : "Refresh Expenses"}
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isRefreshing || loading ? 'animate-spin text-primary' : ''}`} />
                <span>{isRefreshing ? 'Refreshing...' : 'Refresh'}</span>
              </button>
            )}

            <Can permission={'finance.add_expense'}>

              <button
                type="button"
                onClick={() => setShowCreateExpenseModal(true)}
                className="bg-primary hover:bg-primary/90 text-on-primary text-[11px] font-semibold px-3 py-1.5 rounded flex items-center gap-1.5 transition-colors cursor-pointer shadow-xs"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Create Expense</span>
              </button>
            </Can>
          </div>
        </div>

        {bulkActionMsg && (
          <div className={`px-4 py-2 text-xs flex items-center justify-between border-b ${bulkActionMsg.type === 'success'
            ? 'bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-900'
            : bulkActionMsg.type === 'info'
              ? 'bg-blue-50 text-blue-800 border-blue-200 dark:bg-blue-950/50 dark:text-blue-300 dark:border-blue-900'
              : bulkActionMsg.type === 'warning'
                ? 'bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-900'
                : 'bg-red-50 text-red-800 border-red-200 dark:bg-red-950/50 dark:text-red-300 dark:border-red-900'
            }`}>
            <div className="flex items-center gap-2">
              {bulkActionMsg.type === 'success' && <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />}
              {bulkActionMsg.type === 'info' && <Loader2 className="w-4 h-4 text-blue-600 shrink-0 animate-spin" />}
              {bulkActionMsg.type === 'warning' && <AlertCircle className="w-4 h-4 text-amber-600 shrink-0" />}
              {bulkActionMsg.type === 'error' && <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />}
              <span>{bulkActionMsg.text}</span>
            </div>
            <button onClick={() => setBulkActionMsg(null)} className="text-on-surface-variant hover:text-on-surface cursor-pointer ml-2">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {loading ? (
          <div className="p-12 text-center text-xs text-on-surface-variant flex items-center justify-center gap-2">
            <Loader2 className="w-4 h-4 animate-spin text-primary" /> Loading expenses...
          </div>
        ) : filteredExpenses.length === 0 && !effectiveIsSyncing ? (
          <div className="p-12 text-center text-on-surface-variant space-y-2">
            <Receipt className="w-8 h-8 mx-auto text-outline" />
            <p className="text-xs font-medium text-on-surface">No expenses found</p>
            <p className="text-xs">Create a new expense entry linked to a maintenance ticket.</p>
            <button
              onClick={() => setShowCreateExpenseModal(true)}
              className="mt-2 px-3 py-1.5 rounded bg-primary text-on-primary text-xs font-medium hover:bg-primary-container inline-flex items-center gap-1.5 cursor-pointer"
            >
              <PlusCircle className="w-4 h-4" />
              <span>Create First Expense</span>
            </button>
          </div>
        ) : (
          <>
            <div className="overflow-x-auto flex-1">
              <table className="w-full text-xs text-left text-on-surface">
                <thead className="bg-surface-container-low text-on-surface-variant uppercase text-[10px] tracking-wider border-b border-outline-variant">
                  <tr>
                    <th className="w-8 px-2 py-3"></th>
                    {renderSortHeader('expense_id', 'Exp')}
                    {renderSortHeader('category', 'Category')}
                    {renderSortHeader('remarks', 'Remarks', 'px-4 py-3 min-w-[150px]')}
                    {renderSortHeader('worker', 'Worker')}
                    {renderSortHeader('ticket', 'Linked Ticket')}
                    {/* {renderSortHeader('sub_department', 'Sub Department')} */}
                    {renderSortHeader('expense_date', 'Date')}
                    <th className="px-4 py-3">Expense Bill</th>
                    {renderSortHeader('amount', 'Amount (KD)', 'px-4 py-3 text-right', true)}
                    <th className="px-4 py-3">Approval & Claim</th>
                    <th className="px-4 py-3 text-right">Action</th>
                    <th className="w-10 px-2 py-3 text-center" title="Select All Pending Expenses">
                      <input
                        type="checkbox"
                        className="rounded border-outline-variant text-primary focus:ring-primary cursor-pointer h-3.5 w-3.5"
                        checked={selectedExpenseIdsForBulk.length === pendingExpenses.length && pendingExpenses.length > 0}
                        onChange={handleSelectAllPending}
                        disabled={pendingExpenses.length === 0}
                        title={pendingExpenses.length > 0 ? "Select all pending expenses" : "No pending expenses"}
                      />
                    </th>
                  </tr>
                </thead>
                <tbody className={isMultiLineView ? "" : "divide-y divide-outline-variant"}>
                  {/* SKELETON / ROW LOADER UNTIL THE NEW EXPENSE IS VISIBLE IN UI */}
                  {effectiveIsSyncing && (
                    <React.Fragment key="syncing-expense-skeleton">
                      <tr className="animate-pulse bg-primary/10 dark:bg-primary/20 border-l-4 border-l-primary transition-all">
                        <td className="w-8 px-2 py-3 text-center">
                          <div className="w-5 h-5 mx-auto rounded flex items-center justify-center bg-primary/20 text-primary">
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          </div>
                        </td>
                        <td className="px-4 py-3 font-semibold text-primary">
                          <div className="flex items-center gap-1.5">
                            <span className="font-bold text-xs text-primary">
                              {effectiveSyncingInfo?.expense_id ? `Exp ${effectiveSyncingInfo.expense_id}` : 'New Exp'}
                            </span>
                            <span className="text-[9px] px-1.5 py-0.5 rounded-full bg-primary/25 text-primary font-bold animate-pulse">
                              Syncing...
                            </span>
                          </div>
                        </td>
                        <td className="px-4 py-3 font-medium text-on-surface">
                          {effectiveSyncingInfo?.category ? (
                            <span>{effectiveSyncingInfo.category}</span>
                          ) : (
                            <div className="h-4 w-20 bg-slate-300/60 dark:bg-slate-700/60 rounded animate-pulse" />
                          )}
                        </td>
                        <td className="px-4 py-3 text-on-surface-variant max-w-[220px]">
                          {effectiveSyncingInfo?.remarks ? (
                            <div className="text-[11px] text-on-surface leading-relaxed line-clamp-2 font-normal">
                              {effectiveSyncingInfo.remarks}
                            </div>
                          ) : (
                            <div className="h-4 w-28 bg-slate-300/60 dark:bg-slate-700/60 rounded animate-pulse" />
                          )}
                        </td>
                        <td className="px-4 py-3 text-on-surface-variant">
                          <div className="flex items-center gap-2 min-w-0">
                            <div className="w-6 h-6 rounded-full bg-primary/20 flex items-center justify-center text-primary font-bold text-[10px] shrink-0">
                              <Loader2 className="w-3 h-3 animate-spin" />
                            </div>
                            <span className="font-medium text-on-surface truncate">
                              {effectiveSyncingInfo?.worker_name || 'Technician'}
                            </span>
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          {effectiveSyncingInfo?.ticket_no ? (
                            <span className="font-mono font-medium text-primary text-[11px]">
                              {effectiveSyncingInfo.ticket_no}
                            </span>
                          ) : (
                            <div className="h-4 w-16 bg-slate-300/60 dark:bg-slate-700/60 rounded animate-pulse" />
                          )}
                        </td>
                        {/* <td className="px-4 py-3 text-on-surface-variant font-medium">
                          {effectiveSyncingInfo?.sub_department ? (
                            <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-surface-container-high text-on-surface border border-outline-variant/60">
                              {effectiveSyncingInfo.sub_department}
                            </span>
                          ) : (
                            <div className="h-4 w-20 bg-slate-300/60 dark:bg-slate-700/60 rounded animate-pulse" />
                          )}
                        </td> */}
                        <td className="px-4 py-3 text-on-surface-variant">
                          <span className="text-xs font-mono">{effectiveSyncingInfo?.expense_date || 'Today'}</span>
                        </td>
                        <td className="px-4 py-3">
                          {effectiveSyncingInfo?.has_receipts ? (
                            <div className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/20 text-[10px] font-semibold">
                              <FileText className="w-3 h-3 text-primary" />
                              <span>{effectiveSyncingInfo.receipts_count || 1} Receipt{(effectiveSyncingInfo.receipts_count || 1) > 1 ? 's' : ''}</span>
                            </div>
                          ) : (
                            <span className="text-on-surface-variant/40 italic text-[11px]">None</span>
                          )}
                        </td>
                        <td className="px-4 py-3 text-right font-mono font-bold text-primary">
                          {effectiveSyncingInfo?.amount !== undefined && effectiveSyncingInfo?.amount !== null ? (
                            `KD ${Number(effectiveSyncingInfo.amount).toFixed(3)}`
                          ) : (
                            <div className="h-4 w-16 bg-slate-300/60 dark:bg-slate-700/60 rounded ml-auto animate-pulse" />
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-xs font-semibold bg-amber-500/20 text-amber-600 dark:text-amber-400 border border-amber-500/30 whitespace-nowrap">
                            <Loader2 className="w-3 h-3 animate-spin" />
                            <span>Creating...</span>
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right">
                          <div className="flex items-center justify-end gap-1.5 opacity-40 pointer-events-none">
                            <div className="h-6 w-14 bg-slate-300/60 dark:bg-slate-700/60 rounded" />
                          </div>
                        </td>
                        <td className="w-10 px-2 py-3 text-center">
                          <div className="w-4 h-4 mx-auto rounded bg-slate-300/40 dark:bg-slate-700/40 animate-pulse" />
                        </td>
                      </tr>
                      {!isPipelineDisabled && isMultiLineView && (
                        <tr className="border-b-2 border-outline-variant/80 bg-primary/5 dark:bg-primary/10">
                          <td colSpan={12} className="px-4 py-2.5">
                            <div className="flex items-center gap-2 p-2.5 rounded border border-outline-variant/60 bg-surface-container-low animate-pulse">
                              <Loader2 className="w-3.5 h-3.5 text-primary animate-spin" />
                              <span className="text-xs text-on-surface-variant font-medium">Preparing approval workflow pipeline & uploading attachments...</span>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  )}
                  {sortedExpenses
                    .filter((exp: any) => !effectiveIsSyncing || !effectiveSyncingInfo?.expense_id || String(exp.expense_id) !== String(effectiveSyncingInfo.expense_id))
                    .map((exp: any, expIdx: number) => {
                      const isOdd = expIdx % 2 === 1;
                      const catName = exp.expense_type_detail?.expense_name || (typeof exp.expense_type === 'object' ? exp.expense_type?.expense_name : 'General');
                      const workerObj = exp.worker_detail || (typeof exp.worker === 'object' ? exp.worker : null);
                      const workerName = workerObj?.full_name || workerObj?.username || (exp.worker ? `Worker ${exp.worker}` : 'N/A');
                      const rawTicket = exp.ticket_details || exp.ticket;
                      const ticketNo = typeof rawTicket === 'object' && rawTicket ? (rawTicket.work_order_no || `${rawTicket.ticket_id || rawTicket.id}`) : (rawTicket ? `${rawTicket}` : 'N/A');
                      const subDeptName = exp.ticket_details?.sub_department_name ||
                        exp.sub_department_name ||
                        (typeof rawTicket === 'object' && rawTicket?.sub_department_name) ||
                        (typeof exp.ticket === 'object' && exp.ticket?.nature?.sub_department?.sub_department_name) ||
                        '';
                      const getShortCode = (name: string): string => {
                        if (!name?.trim()) return "-";

                        const words = name.trim().split(/\s+/);

                        if (words.length === 1) {
                          return words[0].substring(0, 3).toUpperCase();
                        }

                        const initials = words.map(word => word[0]).join("");

                        return initials.length >= 3
                          ? initials.toUpperCase()
                          : (initials + words[words.length - 1].substring(1))
                            .substring(0, 3)
                            .toUpperCase();
                      };
                      const storeName = typeof exp.responsible_store === 'object' && exp.responsible_store ? exp.responsible_store.store_name : (exp.store_detail?.store_name || 'General');
                      const rawStatus = exp.status_display || (exp.approved ? 'Approved' : 'Pending Approval');
                      const isExpanded = !!expandedExpenseIds[exp.expense_id];
                      const approvalData = getExpenseApprovalGroup(exp);

                      const mediaList: any[] = [
                        ...(exp.receipts || []),
                        ...(exp.receipt && !exp.receipts?.some((r: any) => r.media_id === exp.receipt?.media_id) ? [exp.receipt] : [])
                      ];

                      const activePendingInstance = !exp.approved ? (
                        approvalData?.group?.items?.find(i => i.status === 'Pending') ||
                        ((exp as any).approval_instances || []).find((i: any) => i.status === 'Pending') ||
                        (approvalData?.app?.status === 'Pending' ? approvalData?.app : undefined)
                      ) : undefined;
                      const reworkInstance = approvalData?.group?.items?.find((i: any) => i.status === 'Rework');
                      const rejectedInstance = approvalData?.group?.items?.find((i: any) => i.status === 'Rejected');
                      const latestInstance = approvalData?.group?.items?.[0] || approvalData?.app;

                      const isExpensePaid = Boolean(
                        exp.is_paid ||
                        rawStatus === 'Paid' ||
                        (exp.claim && (exp.claim.status === 'Paid' || exp.claim_status === 'Paid'))
                      );
                      const isExpenseApproved = !isExpensePaid && (exp.approved === true || rawStatus === 'Approved');

                      // An expense is actively in Rework ONLY if it has not yet been resubmitted to Pending
                      const isCurrentlyRework = !isExpensePaid && !isExpenseApproved && !activePendingInstance && (
                        rawStatus === 'Rework' ||
                        (approvalData?.app?.status === 'Rework') ||
                        (latestInstance?.status === 'Rework')
                      );

                      // An expense is actively in Rejected ONLY if it has not yet been resubmitted to Pending
                      const isCurrentlyRejected = !isExpensePaid && !isExpenseApproved && !activePendingInstance && !isCurrentlyRework && (
                        rawStatus === 'Rejected' ||
                        (approvalData?.app?.status === 'Rejected') ||
                        (latestInstance?.status === 'Rejected')
                      );

                      const isRework = isCurrentlyRework;
                      const isRejected = isCurrentlyRejected;
                      const isRejectedOrRework = isRework || isRejected;

                      const statusText = isExpensePaid ? 'Paid' : isExpenseApproved ? 'Approved' : isRework ? 'Rework' : isRejected ? 'Rejected' : 'Pending Approval';

                      const isPendingState = !isExpensePaid && !isExpenseApproved && !isRejectedOrRework && (!!activePendingInstance || approvalData?.app?.status === 'Pending' || rawStatus === 'Pending Approval');
                      const isExpensePending = isPendingState && ((exp.expense_type_detail as any)?.approve_required !== false && (exp.expense_type as any)?.approve_required !== false);

                      const activeApp: any = activePendingInstance || reworkInstance || rejectedInstance || approvalData?.app || {
                        instance_id: exp.expense_id,
                        step_name: 'Expense Approval',
                        step_order: 1,
                        assigned_role_name: 'Administrator',
                        status: isRework ? ('Rework' as const) : isRejected ? ('Rejected' as const) : ('Pending' as const),
                        created_at: exp.expense_date || '',
                        can_action: isAdmin,
                        expense: exp.expense_id,
                        expense_id: exp.expense_id,
                        is_direct_expense: true
                      };
                      const currentUserId = currentUser?.id ?? currentUser?.user_id;
                      const currentUsername = currentUser?.username;
                      const currentRoleName = (
                        (currentUser?.role as any)?.role_name ||
                        (typeof currentUser?.role === 'string' ? currentUser.role : '') ||
                        currentUser?.role_name ||
                        ''
                      ).toLowerCase().trim();

                      const currentStepInfo = activeApp.workflow_steps?.find(
                        (s: any) => s.step_id === activeApp.step_id || s.step_name === activeApp.step_name || s.step_order === activeApp.step_order
                      );

                      let canUserActionActiveStep = false;
                      if (isAdmin) {
                        canUserActionActiveStep = true;
                      } else if (activeApp?.can_action === true) {
                        canUserActionActiveStep = true;
                      } else {
                        const assignedUserIds: any[] = currentStepInfo?.assigned_users_ids || activeApp?.assigned_users_ids || [];
                        const assignedUserNames: string[] = currentStepInfo?.assigned_users_names || activeApp?.assigned_users_names || [];

                        const stepRoleName = (currentStepInfo?.assigned_role_name || activeApp?.assigned_role_name || '').toLowerCase().trim();
                        const isRoleMatch = Boolean(stepRoleName && currentRoleName && stepRoleName === currentRoleName);

                        const isUserMatch = Boolean(
                          (currentUserId && assignedUserIds.some(id => String(id) === String(currentUserId))) ||
                          (currentUsername && assignedUserNames.some(u => u.toLowerCase() === currentUsername.toLowerCase())) ||
                          (currentUser?.full_name && assignedUserNames.some(u => u.toLowerCase() === currentUser.full_name.toLowerCase()))
                        );

                        canUserActionActiveStep = isUserMatch || isRoleMatch;
                      }

                      const canActionExpense = canUserActionActiveStep;

                      // Person / Approver info
                      let approverDetailText = '';
                      if (isExpenseApproved) {
                        approverDetailText = 'Approved';
                      } else if (isRework) {
                        const reworkUsername = reworkInstance?.action_by_full_name || reworkInstance?.action_by_username || (typeof reworkInstance?.action_by === 'object' ? (reworkInstance.action_by.full_name || reworkInstance.action_by.username) : reworkInstance?.action_by) || (typeof activeApp?.action_by === 'object' ? (activeApp.action_by.full_name || activeApp.action_by.username) : (activeApp?.action_by_full_name || activeApp?.action_by_username)) || '';
                        approverDetailText = reworkUsername ? `Rework requested by ${reworkUsername}` : 'Rework requested';
                      } else if (isRejected) {
                        const rejectedUsername = rejectedInstance?.action_by_full_name || rejectedInstance?.action_by_username || (typeof rejectedInstance?.action_by === 'object' ? (rejectedInstance.action_by.full_name || rejectedInstance.action_by.username) : rejectedInstance?.action_by) || (typeof activeApp?.action_by === 'object' ? (activeApp.action_by.full_name || activeApp.action_by.username) : (activeApp?.action_by_full_name || activeApp?.action_by_username)) || '';
                        approverDetailText = rejectedUsername ? `Rejected by ${rejectedUsername}` : 'Rejected';
                      } else if (activePendingInstance || activeApp) {
                        const appToUse = activePendingInstance || activeApp;
                        const userNames = appToUse.workflow_steps?.find((s: any) => s.step_name === appToUse.step_name)?.assigned_users_names || appToUse.assigned_users_names;
                        if (userNames && userNames.length > 0) {
                          approverDetailText = `Pending: ${userNames.join(', ')}`;
                        } else {
                          approverDetailText = `Pending: ${appToUse.assigned_role_name || 'Assigned Approver'}`;
                        }
                      }

                      // Authorized user check: Same assigned worker, submitter/creator, or administrator
                      const expenseWorkerId = exp.worker_detail?.id ?? exp.worker_detail?.user_id ?? (typeof exp.worker === 'object' ? (exp.worker?.id ?? exp.worker?.user_id) : exp.worker);
                      const expenseCreatorId = exp.added_by?.id ?? exp.added_by?.user_id ?? (typeof exp.added_by === 'object' ? (exp.added_by?.id ?? exp.added_by?.user_id) : exp.added_by) ?? exp.created_by?.id ?? exp.created_by?.user_id ?? exp.created_by;
                      const isSameUser = Boolean(
                        currentUserId && (
                          String(expenseWorkerId) === String(currentUserId) ||
                          String(expenseCreatorId) === String(currentUserId)
                        )
                      );
                      const canEditExpense = Boolean(isAdmin || isSameUser);
                      const isLastActive = lastActiveExpenseId === exp.expense_id;

                      // Inline double-click edit: only Pending / Approved / Rework / Rejected, not bundled or paid, and only with edit rights
                      // Bundled expenses: editable while the bundle is Draft/Rework/Rejected/Approved and its ledger isn't paid
                      const inlineBundleId = exp.claim ? (typeof exp.claim === 'object' ? exp.claim.claim_id : exp.claim) : null;
                      const inlineBundleStatus = exp.claim ? String((typeof exp.claim === 'object' ? exp.claim.status : '') || exp.claim_status || '') : '';
                      const inlineBundleLocked = Boolean(exp.claim) && (
                        (inlineBundleStatus !== '' && !['Draft', 'Rework', 'Rejected', 'Approved'].includes(inlineBundleStatus)) ||
                        exp.ledger_detail?.status === 'Paid'
                      );
                      const canInlineEdit = Boolean(
                        inlineEditEnabled &&
                        !inlineBundleLocked && !isExpensePaid &&
                        (isRejectedOrRework || isExpenseApproved || isPendingState) &&
                        (canEditExpense || hasInlineEditPermission)
                      );
                      // Why this row can't be edited inline (shown as a hint on double-click)
                      const inlineBlockReason = !inlineEditEnabled ? null
                        : isExpensePaid ? 'Paid expenses cannot be edited'
                          : inlineBundleLocked ? (exp.ledger_detail?.status === 'Paid'
                            ? `Bundle ${inlineBundleId} is in paid Ledger #${exp.ledger_detail.ledger_id}, so it cannot be edited`
                            : `Bundle ${inlineBundleId} is ${inlineBundleStatus}, so it cannot be edited right now`)
                            : !(isRejectedOrRework || isExpenseApproved || isPendingState) ? `${statusText} expenses cannot be edited`
                              : !(canEditExpense || hasInlineEditPermission) ? 'You can only edit your own expenses (no edit permission for others)'
                                : null;
                      const isEditingCell = (field: InlineEditField) =>
                        inlineEdit?.exp?.expense_id === exp.expense_id && inlineEdit?.field === field;
                      const inlineCellProps = (field: InlineEditField, initialValue: string) => (canInlineEdit && field === 'worker' && exp.claim) ? {
                        onDoubleClick: (e: React.MouseEvent) => showInlineBlockedHint(e, `Bundle ${inlineBundleId} belongs to this worker: remove the expense from the bundle to change it`),
                      } : canInlineEdit ? {
                        onDoubleClick: (e: React.MouseEvent) => startInlineEdit(e, exp, field, initialValue, statusText),
                        title: `Double-click to edit ${INLINE_EDIT_LABELS[field]}`,
                        'data-inline-edit-zone': isEditingCell(field) ? true : undefined,
                      } : inlineBlockReason ? {
                        onDoubleClick: (e: React.MouseEvent) => showInlineBlockedHint(e, inlineBlockReason),
                      } : {};
                      const inlineCellCls = (field: InlineEditField) => (canInlineEdit && !(field === 'worker' && exp.claim))
                        ? (isEditingCell(field) ? ' ring-2 ring-inset ring-primary bg-primary/5 align-top' : ' cursor-cell hover:outline hover:outline-1 hover:outline-dashed hover:outline-primary/50')
                        : '';
                      const expTypeIdForEdit = String(exp.expense_type_detail?.expense_type_id || exp.expense_type_detail?.id || (typeof exp.expense_type === 'object' && exp.expense_type ? (exp.expense_type.expense_type_id || exp.expense_type.id) : exp.expense_type) || '');
                      const workerIdForEdit = String(workerObj?.id ?? workerObj?.user_id ?? (typeof exp.worker === 'object' ? '' : exp.worker) ?? '');

                      return (
                        <React.Fragment key={exp.expense_id}>

                          <tr
                            onClick={() => {
                              setLastActiveExpenseId(exp.expense_id);
                              toggleExpandExpense(exp.expense_id);
                            }}
                            className={`cursor-pointer transition-colors ${isLastActive
                              ? 'bg-blue-100/75 dark:bg-blue-900/40 border-l-4 border-l-blue-600 dark:border-l-blue-400 ring-1 ring-inset ring-blue-500/30'
                              : isExpanded
                                ? 'bg-primary/10 dark:bg-primary/20 border-l-4 border-l-primary'
                                : isMultiLineView
                                  ? 'bg-amber-50/75 dark:bg-amber-950/30 hover:bg-amber-100/75 dark:hover:bg-amber-950/45 border-l-4 border-l-amber-500 dark:border-l-amber-400 border-t border-amber-200/60 dark:border-amber-900/40'
                                  : 'hover:bg-surface-container-high'
                              }`}
                          >
                            <td className="w-8 px-2 py-3 text-center" onClick={(e) => { e.stopPropagation(); setLastActiveExpenseId(exp.expense_id); toggleExpandExpense(exp.expense_id); }}>
                              <button
                                type="button"
                                className={`p-1 rounded transition-colors cursor-pointer ${isExpanded ? 'bg-primary text-on-primary shadow-xs' : 'hover:bg-surface-container-highest text-on-surface-variant'}`}
                              >
                                {isExpanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                              </button>
                            </td>
                            <td className="px-4 py-3 font-semibold text-primary">
                              <div className="flex items-center gap-1.5">
                                <span>{exp.expense_id}</span>
                                {updatingExpenseId === exp.expense_id && (
                                  <span title="Updating expense...">
                                    <Loader2 className="w-3.5 h-3.5 animate-spin text-purple-600 dark:text-purple-400" />
                                  </span>
                                )}
                              </div>
                            </td>
                            <td className={`px-4 py-3 font-medium text-on-surface${inlineCellCls('category')}`} {...inlineCellProps('category', expTypeIdForEdit)}>
                              {isEditingCell('category') ? renderInlineEditor() : (
                                <> <span className='font-semibold text-rose-700' title={subDeptName}> {getShortCode(subDeptName)}</span> - {catName}</>
                              )}
                            </td>
                            <td className={`px-4 py-3 text-on-surface-variant max-w-[220px]${inlineCellCls('remarks')}`} {...inlineCellProps('remarks', getCleanRemarks(exp.remarks))} title={(!exp.ref_remark && getCleanRemarks(exp.remarks)) || undefined}>
                              {isEditingCell('remarks') ? renderInlineEditor() : getCleanRemarks(exp.remarks) ? (
                                <AiRemarkHover expense={exp} className="text-[11px] text-on-surface leading-relaxed line-clamp-2 font-normal">
                                  <AiRemarkBadge expense={exp} className="mr-1" />
                                  {getCleanRemarks(exp.remarks)}
                                </AiRemarkHover>
                              ) : (
                                <span className="text-on-surface-variant/40 italic text-[11px]">-</span>
                              )}
                            </td>
                            <td className={`px-4 py-3 text-on-surface-variant${inlineCellCls('worker')}`} {...inlineCellProps('worker', workerIdForEdit)}>
                              <div className="flex flex-col gap-1 min-w-0">
                                {isEditingCell('worker') ? renderInlineEditor() : (
                                  <div className="flex items-center gap-2 min-w-0">
                                    <AvatarCircle user={workerObj} name={workerName} size="xs" />
                                    <span className="truncate text-on-surface font-medium">{workerName}</span>
                                  </div>
                                )}
                                {exp.is_credit && (() => {
                                  const cObj = exp.credit_assigned_to_detail || (typeof exp.credit_assigned_to === 'object' ? exp.credit_assigned_to : null);
                                  const cName = cObj?.full_name || cObj?.username || (exp.credit_assigned_to ? `Office Staff #${exp.credit_assigned_to}` : 'Office Admin');
                                  const cEmp = cObj?.employee_no ? ` (${cObj.employee_no})` : '';
                                  const cRole = cObj?.role || 'Office Administrator';
                                  const vendorName = exp.vendor_detail?.vendor_name;
                                  return (
                                    <>
                                      <div className="flex flex-nowrap items-center gap-1.5 min-w-0 whitespace-nowrap">
                                        <div
                                          className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-indigo-500/10 border border-indigo-500/25 text-indigo-700 dark:text-indigo-300 text-[10px] font-semibold max-w-[130px] shrink-0"
                                          title={`Credit Bill • Payable to ${cName}${cEmp} (${cRole}) at Main Cash Office only`}
                                        >
                                          {/* <CreditCard className="w-3 h-3 shrink-0" /> */}
                                          <span className="truncate">{cName}</span>
                                        </div>

                                        {vendorName && (
                                          <div
                                            className="flex items-center gap-1 text-[10px] text-on-surface-variant min-w-0 max-w-[110px]"
                                            title={`Vendor: ${vendorName}${exp.vendor_detail?.phone ? ` (${exp.vendor_detail.phone})` : ''}`}
                                          >
                                            {/* <Building2 className="w-3 h-3 shrink-0" /> */}
                                            <span className="truncate">{vendorName}</span>
                                          </div>
                                        )}
                                      </div>
                                    </>
                                  );
                                })()}
                              </div>
                            </td>
                            <td className="px-4 py-3" onClick={(e) => e.stopPropagation()}>
                              {rawTicket ? (
                                <button
                                  onClick={() => setSelectedTicketForModal(typeof rawTicket === 'object' ? rawTicket : { ticket_id: rawTicket })}
                                  className="font-mono font-medium text-primary hover:underline text-[11px] cursor-pointer"
                                >
                                  {ticketNo}
                                </button>
                              ) : (
                                <span className="text-on-surface-variant/60 italic text-[11px]">No Ticket</span>
                              )}
                            </td>

                            <td className={`px-4 py-3 text-on-surface-variant${inlineCellCls('expense_date')}`} {...inlineCellProps('expense_date', exp.expense_date ? String(exp.expense_date).split('T')[0] : '')}>
                              {isEditingCell('expense_date') ? renderInlineEditor() : (formatToDdMmYyyy(exp.expense_date) || 'N/A')}
                            </td>
                            {/* <td className="px-4 py-3 text-on-surface-variant">{storeName}</td> */}
                            <td className="px-4 py-3" onClick={(e) => e.stopPropagation()}>
                              {mediaList.length === 0 ? (
                                <span className="text-on-surface-variant/40 italic text-[11px]">None</span>
                              ) : (
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  {mediaList.slice(0, 2).map((m: any, mIdx: number) => {
                                    const url = getMediaUrl(m.file_url);
                                    const isImg = isImage(m.file_name);
                                    const isAud = isAudio(m.file_name);
                                    const isVid = isVideo(m.file_name);

                                    return (
                                      <button
                                        key={m.media_id || mIdx}
                                        type="button"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setMediaPreviewState({ items: mediaList, index: mIdx });
                                        }}
                                        className="w-7 h-7 rounded border border-outline-variant bg-surface-container-high overflow-hidden hover:border-primary transition-all relative flex items-center justify-center cursor-pointer shadow-xs group"
                                        title={`Preview ${m.file_name || 'Receipt'}`}
                                      >
                                        {isImg ? (
                                          <img
                                            src={url}
                                            alt={m.file_name}
                                            style={{ transform: `rotate(${m.rotation || 0}deg)` }}
                                            className="w-full h-full object-cover group-hover:scale-110 transition-transform"
                                          />
                                        ) : isAud ? (
                                          <Headphones className="w-3.5 h-3.5 text-primary" />
                                        ) : isVid ? (
                                          <Video className="w-3.5 h-3.5 text-primary" />
                                        ) : (
                                          <FileText className="w-3.5 h-3.5 text-on-surface-variant" />
                                        )}
                                        <div className="absolute inset-0 bg-black/0 group-hover:bg-black/20 transition-colors" />
                                      </button>
                                    );
                                  })}
                                  {mediaList.length > 2 && (
                                    <button
                                      type="button"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setMediaPreviewState({ items: mediaList, index: 2 });
                                      }}
                                      className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-primary/10 text-primary border border-primary/20 hover:bg-primary/20 transition-colors cursor-pointer"
                                      title={`+${mediaList.length - 2} more media files`}
                                    >
                                      +{mediaList.length - 2}
                                    </button>
                                  )}
                                </div>
                              )}
                            </td>
                            <td className={`px-4 py-3 text-right font-bold text-emerald-600 dark:text-emerald-400${inlineCellCls('amount')}`} {...inlineCellProps('amount', String(exp.amount ?? ''))}>
                              {isEditingCell('amount') ? renderInlineEditor() : parseFloat(exp.amount || '0').toFixed(3)}
                            </td>
                            <td className="px-4 py-3">
                              <div className="flex flex-col gap-0.5">
                                {updatingExpenseId === exp.expense_id ? (
                                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] font-semibold bg-purple-500/10 text-purple-600 dark:text-purple-400 border border-purple-500/20">
                                    <Loader2 className="w-3 h-3 animate-spin" /> Updating...
                                  </span>
                                ) : (
                                  // Bundle / Ledger chips once claimed or in a ledger, otherwise the approval status (step in the tooltip)
                                  (exp.claim || exp.ledger_detail) ? (
                                    // Bundle and/or ledger the expense has moved into
                                    <div className="flex items-center gap-1 whitespace-nowrap self-start" onClick={(e) => e.stopPropagation()}>
                                      {exp.claim && (() => {
                                        const claimId = typeof exp.claim === 'object' ? exp.claim.claim_id : exp.claim;
                                        return (
                                          <button
                                            type="button"
                                            onClick={() => goToBundle(claimId)}
                                            className="px-2 py-0.5 rounded text-xs font-medium bg-blue-500/10 text-blue-600 dark:text-blue-400 border border-blue-500/20 hover:bg-blue-500/20 hover:underline cursor-pointer transition-colors"
                                            title={`Open Bundle ${claimId} • ${statusText}${exp.claim_status ? ` • Bundle ${exp.claim_status}` : ''}`}
                                          >
                                            Bundle {claimId}
                                          </button>
                                        );
                                      })()}
                                      {exp.ledger_detail && (
                                        <button
                                          type="button"
                                          onClick={() => goToLedger(exp.ledger_detail.ledger_id)}
                                          className="px-2 py-0.5 rounded text-xs font-medium bg-violet-500/10 text-violet-600 dark:text-violet-400 border border-violet-500/20 hover:bg-violet-500/20 hover:underline cursor-pointer transition-colors"
                                          title={`Open Ledger ${exp.ledger_detail.ledger_id}${exp.ledger_detail.group_name ? ` • ${exp.ledger_detail.group_name}` : ''}${exp.ledger_detail.status ? ` • ${exp.ledger_detail.status}` : ''}`}
                                        >
                                          Ledger {exp.ledger_detail.ledger_id}
                                        </button>
                                      )}
                                    </div>
                                  ) : (
                                  <div
                                    className="whitespace-nowrap"
                                    title={[
                                      statusText,
                                      statusText === 'Pending Approval' ? (activePendingInstance || activeApp)?.step_name : '',
                                      approverDetailText && approverDetailText !== statusText ? approverDetailText : '',
                                      'Unclaimed',
                                    ].filter(Boolean).join(' • ')}
                                  >
                                    {renderStatusBadge(
                                      statusText,
                                      isExpensePending && !isRejectedOrRework && canActionExpense,
                                      undefined,
                                      isExpensePending && Boolean(
                                        (approvalData?.group?.items || (exp as any).approval_instances || []).some(
                                          (inst: any) => inst.status === 'Approved' && (
                                            (inst.action_by_username && currentUsername && inst.action_by_username.toLowerCase() === currentUsername.toLowerCase()) ||
                                            (inst.action_by && currentUserId && (String(inst.action_by) === String(currentUserId) || String((inst.action_by as any)?.id) === String(currentUserId)))
                                          )
                                        )
                                      )
                                    )}
                                    {/* {isExpensePending && !isRejectedOrRework && approverDetailText && (
                                      <div className="text-[10px] text-on-surface-variant font-medium mt-0.5 truncate max-w-[190px]" title={approverDetailText}>
                                        {approverDetailText}
                                      </div>
                                    )} */}
                                  </div>
                                  )
                                )}
                              </div>
                            </td>
                            <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                              {isExpensePaid ? (
                                <span className="text-[11px] font-semibold text-teal-600 dark:text-teal-400 inline-flex items-center gap-1">
                                  <CheckCircle2 className="w-3.5 h-3.5 text-teal-600 dark:text-teal-400" />
                                  <span>Paid</span>
                                </span>
                              ) : !exp.claim ? (
                                (isRejectedOrRework || isExpenseApproved || isPendingState) ? (
                                  <div className="flex items-center justify-end gap-1.5">
                                    {isRejectedOrRework && (
                                      <Can permission={canEditExpense ? true : ["maintenance.change_my_expence", "accounts.change_others_expence", "finance.change_expense", "finance.add_expense"] as any}>
                                        <button
                                          type="button"
                                          disabled={submittingExpenseId === exp.expense_id}
                                          onClick={() => handleSendToApproval(exp)}
                                          className="px-2 py-1 rounded bg-blue-600 hover:bg-blue-700 text-white text-[11px] font-semibold transition-colors inline-flex items-center gap-1 cursor-pointer shadow-xs disabled:opacity-50"
                                          title="Send to Approval"
                                        >
                                          {submittingExpenseId === exp.expense_id ? (
                                            <>
                                              <Loader2 className="w-3 h-3 animate-spin" />
                                              <span>Submitting...</span>
                                            </>
                                          ) : (
                                            <>
                                              <Send className="w-3 h-3" />
                                              <span>Submit</span>
                                            </>
                                          )}
                                        </button>
                                      </Can>
                                    )}
                                    {(isExpenseApproved || isPendingState) && canMarkCredit && (() => {
                                      const creditOwnerId = exp.credit_assigned_to_detail?.id ?? exp.credit_assigned_to_detail?.user_id ?? (typeof exp.credit_assigned_to === 'object' ? exp.credit_assigned_to?.id : exp.credit_assigned_to);
                                      const canUnmarkThisCredit = isAdmin || !creditOwnerId || String(creditOwnerId) === String(currentUserId);
                                      if (!exp.is_credit) {
                                        return (
                                          <button
                                            type="button"
                                            disabled={togglingCreditExpenseId === exp.expense_id}
                                            onClick={() => handleToggleCreditMark(exp, true)}
                                            className="px-2  py-1 rounded bg-indigo-500/10 hover:bg-indigo-500/20 text-indigo-700 dark:text-indigo-300 border border-indigo-500/30 text-[11px] font-semibold transition-colors inline-flex items-center gap-1 cursor-pointer shadow-2xs disabled:opacity-50"
                                            title="Mark as Credit Bill (Payable to you at Main Cash Office instead of worker)"
                                          >
                                            {togglingCreditExpenseId === exp.expense_id ? (
                                              <Loader2 className="w-3 h-3 animate-spin" />
                                            ) : (
                                              <MoveHorizontal className="w-3 h-3" />
                                            )}
                                            <span>Credit </span>
                                          </button>
                                        );
                                      }
                                      if (canUnmarkThisCredit) {
                                        return (
                                          <button
                                            type="button"
                                            disabled={togglingCreditExpenseId === exp.expense_id}
                                            onClick={() => handleToggleCreditMark(exp, false)}
                                            className="px-2 py-1 rounded bg-indigo-600 text-white hover:bg-indigo-700 text-[11px] font-semibold transition-colors inline-flex items-center gap-1 cursor-pointer shadow-xs disabled:opacity-50"
                                            title="Marked as Credit Bill (Click to unmark and revert to worker expense)"
                                          >
                                            {togglingCreditExpenseId === exp.expense_id ? (
                                              <Loader2 className="w-3 h-3 animate-spin" />
                                            ) : (
                                              <CreditCard className="w-3 h-3" />
                                            )}
                                            <span>Remove</span>
                                          </button>
                                        );
                                      }
                                      return null;
                                    })()}
                                    <Can permission={canEditExpense ? true : ["finance.add_expense", "finance.change_expense", "maintenance.change_my_expence", "accounts.change_others_expence"] as any}>
                                      <button
                                        type="button"
                                        disabled={updatingExpenseId === exp.expense_id}
                                        onClick={() => {
                                          setLastActiveExpenseId(exp.expense_id);
                                          openEditExpenseModal(exp);
                                        }}
                                        className="px-2.5 py-1 rounded border border-gray-500/20  hover:border-primary text-on-surface text-[11px] font-semibold hover:bg-surface-container-high transition-colors inline-flex items-center gap-1 cursor-pointer shadow-xs disabled:opacity-50"
                                        title={isExpenseApproved ? "Edit (Will move back to Approval)" : isPendingState ? "Edit expense (Pending Approval)" : "Edit & Resubmit"}
                                      >
                                        <Pencil className="w-3 h-3 text-primary" />
                                        <span>Edit</span>
                                      </button>
                                    </Can>
                                  </div>
                                ) : (
                                  <span className="text-[11px] text-amber-600 dark:text-amber-400 font-medium italic">In Review</span>
                                )
                              ) : (
                                <span className="text-[11px] text-on-surface-variant/60 font-medium">In Bundle</span>
                              )}
                            </td>
                            {/* CHECKBOX CELL ON RIGHT */}


                            <td className="w-10 px-2 py-3 text-center" onClick={(e) => e.stopPropagation()}>
                              {isExpensePending && !isRejectedOrRework && canActionExpense ? (
                                <input
                                  type="checkbox"
                                  className="rounded border-outline-variant text-primary focus:ring-primary cursor-pointer h-3.5 w-3.5"
                                  checked={selectedExpenseIdsForBulk.includes(exp.expense_id)}
                                  onChange={() => handleToggleSelectExpense(exp.expense_id)}
                                  title="Select expense for bulk approval"
                                />
                              ) : isExpensePending && !isRejectedOrRework ? (
                                <span className="inline-block text-amber-500/80 font-mono text-[11px] cursor-help" title={`Pending action by: ${approverDetailText || 'previous step approver'}`}>⏳</span>
                              ) : isExpenseApproved ? (
                                <span className="inline-block text-emerald-600 font-bold text-xs" title="Already Approved">✓</span>
                              ) : (
                                <span className="inline-block text-outline text-xs">-</span>
                              )}
                            </td>
                          </tr>

                          {/* MULTI-LINE VIEW SECOND ROW (Pipeline 1-----2-----3-----4 + Quick Approve/Rework) */}
                          {!isPipelineDisabled && isMultiLineView && !isExpanded && (
                            <tr
                              onClick={() => setLastActiveExpenseId(exp.expense_id)}
                              className={`border-b-2 border-outline-variant/80 transition-colors ${isLastActive
                                ? 'bg-blue-50/70 dark:bg-blue-950/30 border-l-4 border-l-blue-600 dark:border-l-blue-400'
                                : isOdd
                                  ? 'bg-slate-100/90 dark:bg-slate-800/45'
                                  : 'bg-white dark:bg-surface-container-lowest'
                                }`}
                            >
                              <td colSpan={12} className="px-4 py-2.5">
                                <div className={`flex flex-col xl:flex-row items-stretch xl:items-center justify-between gap-2.5 p-2.5 rounded border ${isOdd
                                  ? 'bg-white dark:bg-surface-container/70 border-outline-variant/80 shadow-xs'
                                  : 'bg-surface-container-low dark:bg-surface-container-low/70 border-outline-variant/60 shadow-2xs'
                                  }`}>
                                  {/* Left/Main: Compact Horizontal Stepper Pipeline */}
                                  <div className="flex-1 overflow-x-auto min-w-0">
                                    {approvalData?.group ? (
                                      renderApprovalStepper(approvalData.group, true)
                                    ) : (
                                      <div className="text-xs text-on-surface-variant/70 italic px-2 py-1">
                                        No approval workflow required for this expense.
                                      </div>
                                    )}
                                  </div>

                                  {/* Right: Quick Action Controls (Comment Box + Approve + Rework) */}
                                  <div className="shrink-0 flex flex-col items-end gap-1.5 pt-2 xl:pt-0 border-t xl:border-t-0 border-outline-variant/40">
                                    {isExpensePending && !isRejectedOrRework && canActionExpense ? (
                                      <>
                                        <div className="flex items-center gap-2 flex-wrap sm:flex-nowrap w-full xl:w-auto">
                                          <input
                                            type="text"
                                            value={expenseRemarks[exp.expense_id] || ''}
                                            onChange={(e) => {
                                              const val = e.target.value;
                                              setExpenseRemarks(prev => ({ ...prev, [exp.expense_id]: val }));
                                              if (val.trim() && reworkErrors[exp.expense_id]) {
                                                setReworkErrors(prev => {
                                                  const next = { ...prev };
                                                  delete next[exp.expense_id];
                                                  return next;
                                                });
                                              }
                                            }}
                                            placeholder="Comment (Required for Rework)..."
                                            className={`px-2.5 py-1.5 rounded border text-xs text-on-surface focus:outline-none placeholder:text-on-surface-variant/60 w-full sm:w-48 xl:w-56 transition-all ${reworkErrors[exp.expense_id]
                                              ? 'border-rose-500 bg-rose-500/10 focus:border-rose-600 focus:ring-1 focus:ring-rose-500'
                                              : 'border-outline bg-surface-container-low focus:border-primary'
                                              }`}
                                          />
                                          <button
                                            type="button"
                                            disabled={actioningExpenseId === exp.expense_id}
                                            onClick={() => handleInlineExpenseAction(exp, 'APPROVED', false)}
                                            className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50 shrink-0"
                                            title="Approve for Worker reimbursement"
                                          >
                                            {actioningExpenseId === exp.expense_id && actioningActionType === 'APPROVED' ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Approving...</span>
                                              </>
                                            ) : (
                                              <>
                                                <Check className="w-3.5 h-3.5" />
                                                <span>Approve</span>
                                              </>
                                            )}
                                          </button>
                                          {canMarkCredit && (
                                            <button
                                              type="button"
                                              disabled={actioningExpenseId === exp.expense_id}
                                              onClick={() => handleInlineExpenseAction(exp, 'APPROVED', true)}
                                              className="px-3 py-1.5 rounded bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50 shrink-0"
                                              title="Approve & mark as Credit Bill assigned to you (Collectable at Main Cash Office)"
                                            >
                                              {actioningExpenseId === exp.expense_id && actioningActionType === 'APPROVED_CREDIT' ? (
                                                <>
                                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                  <span>Marking Credit...</span>
                                                </>
                                              ) : (
                                                <>
                                                  <CreditCard className="w-3.5 h-3.5" />
                                                  <span>Approve as Credit</span>
                                                </>
                                              )}
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            disabled={actioningExpenseId === exp.expense_id}
                                            onClick={() => handleInlineExpenseAction(exp, 'REWORK')}
                                            className="px-3 py-1.5 rounded bg-gray-400 hover:bg-black text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50 shrink-0"
                                            title="Request rework for this expense"
                                          >
                                            {actioningExpenseId === exp.expense_id && actioningActionType === 'REWORK' ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Reworking...</span>
                                              </>
                                            ) : (
                                              <>
                                                <RotateCcw className="w-3.5 h-3.5" />
                                                <span>Rework</span>
                                              </>
                                            )}
                                          </button>
                                        </div>
                                        {reworkErrors[exp.expense_id] && (
                                          <div className="text-[11px]  text-rose-600 dark:text-rose-400 flex items-center gap-1 animate-pulse self-start sm:self-auto">

                                            <span>{reworkErrors[exp.expense_id]}</span>
                                          </div>
                                        )}
                                      </>
                                    ) : isRejectedOrRework ? (
                                      <div className="flex items-center gap-1.5">
                                        <Can permission={canEditExpense ? true : ["maintenance.change_my_expence", "accounts.change_others_expence", "finance.change_expense", "finance.add_expense"] as any}>
                                          <button
                                            type="button"
                                            disabled={submittingExpenseId === exp.expense_id}
                                            onClick={() => handleSendToApproval(exp)}
                                            className="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                            title="Send to Approval"
                                          >
                                            {submittingExpenseId === exp.expense_id ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Submitting...</span>
                                              </>
                                            ) : (
                                              <>
                                                <Send className="w-3.5 h-3.5" />
                                                <span>Send to Approval</span>
                                              </>
                                            )}
                                          </button>
                                          <button
                                            type="button"
                                            disabled={updatingExpenseId === exp.expense_id}
                                            onClick={() => openEditExpenseModal(exp)}
                                            className={`px-3 py-1.5 rounded text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50 ${isRejected ? 'bg-rose-600 hover:bg-rose-700' : 'bg-purple-600 hover:bg-purple-700'
                                              }`}
                                          >
                                            {updatingExpenseId === exp.expense_id ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Updating...</span>
                                              </>
                                            ) : (
                                              <>
                                                <Pencil className="w-3.5 h-3.5" />
                                                <span>Edit & Resubmit</span>
                                              </>
                                            )}
                                          </button>
                                        </Can>
                                      </div>
                                    ) : isExpenseApproved ? (
                                      <div className="flex items-center gap-2">
                                        <span className="px-2.5 py-1 rounded text-[11px] font-semibold bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20 flex items-center gap-1">
                                          <CheckCircle2 className="w-3.5 h-3.5" /> Approved
                                        </span>
                                        {!exp.claim && (
                                          <Can permission={canEditExpense ? true : ["maintenance.change_my_expence", "accounts.change_others_expence", "finance.change_expense", "finance.add_expense"] as any}>
                                            <button
                                              type="button"
                                              disabled={updatingExpenseId === exp.expense_id}
                                              onClick={() => openEditExpenseModal(exp)}
                                              className="px-2.5 py-1 rounded border border-outline hover:border-primary text-on-surface text-xs font-semibold hover:bg-surface-container-high transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                              title="Edit approved expense (Will move back to Approval)"
                                            >
                                              <Pencil className="w-3.5 h-3.5 text-primary" />
                                              <span>Edit</span>
                                            </button>
                                          </Can>
                                        )}
                                      </div>
                                    ) : null}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          )}

                          {/* EXPANDED ACCORDION VIEW: VISUAL APPROVAL STEPPER PIPELINE */}
                          {isExpanded && (
                            <tr
                              onClick={() => setLastActiveExpenseId(exp.expense_id)}
                              className={`transition-colors ${isLastActive
                                ? 'bg-blue-50/40 dark:bg-blue-950/20 border-l-4 border-l-blue-600 dark:border-l-blue-400'
                                : 'bg-primary/5 dark:bg-primary/10 border-l-4 border-l-primary'
                                }`}
                            >
                              <td colSpan={12} className="px-6 py-4 border-b border-outline-variant space-y-4">
                                {/* Visual Stepper Pipeline */}
                                {!isPipelineDisabled && (approvalData?.group ? (
                                  <div>
                                    <div className="flex items-center justify-between mb-2">
                                      <span className="text-xs font-semibold text-on-surface flex items-center gap-1.5">
                                        Approval Progress Steps
                                      </span>
                                      {approvalData.app && (
                                        <span className="text-[11px] text-on-surface-variant font-medium">
                                          Current Step: <strong className="text-primary">{approvalData.app.step_name}</strong>
                                        </span>
                                      )}
                                    </div>
                                    {renderApprovalStepper(approvalData.group)}
                                  </div>
                                ) : (
                                  <div className="p-3 bg-surface-container-low rounded border border-outline-variant text-xs text-on-surface-variant italic">
                                    No approval workflow required or assigned for this expense item.
                                  </div>
                                ))}

                                {/* Rejected or Rework Banner & Edit Button */}
                                {isRejectedOrRework && (
                                  <div className={`p-3.5 rounded border flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 shadow-2xs ${isRejected ? 'border-rose-500/30 bg-rose-500/10' : 'border-purple-500/30 bg-purple-500/10'
                                    }`}>
                                    <div className="space-y-0.5">
                                      <div className="flex items-center gap-2">
                                        <span className={`px-2 py-0.5 rounded text-[11px] font-semibold text-white shadow-xs ${isRejected ? 'bg-rose-600' : 'bg-purple-600'}`}>
                                          {isRejected ? 'Rejected' : 'Rework'}
                                        </span>
                                        <span className="text-xs font-semibold text-on-surface">
                                          {(reworkInstance?.step_name || rejectedInstance?.step_name || activeApp.step_name) || 'Approval'}
                                        </span>
                                      </div>
                                      <p className="text-[11px] text-on-surface-variant">
                                        {(reworkInstance?.comments || rejectedInstance?.comments || activeApp.comments)
                                          ? `Reason: ${reworkInstance?.comments || rejectedInstance?.comments || activeApp.comments}`
                                          : isRejected
                                            ? 'Rejected. Please edit and resubmit.'
                                            : 'Rework needed. Please edit and resubmit.'}
                                      </p>
                                    </div>

                                    <Can permission={canEditExpense ? true : ["maintenance.change_my_expence", "accounts.change_others_expence", "finance.change_expense", "finance.add_expense"] as any}>
                                      <button
                                        type="button"
                                        disabled={updatingExpenseId === exp.expense_id}
                                        onClick={() => openEditExpenseModal(exp)}
                                        className={`px-3.5 py-1.5 rounded text-white text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs shrink-0 disabled:opacity-50 ${isRejected ? 'bg-rose-600 hover:bg-rose-700' : 'bg-purple-600 hover:bg-purple-700'
                                          }`}
                                      >
                                        {updatingExpenseId === exp.expense_id ? (
                                          <>
                                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                            <span>Updating...</span>
                                          </>
                                        ) : (
                                          <>
                                            <Pencil className="w-3.5 h-3.5" />
                                            <span>Resubmit</span>
                                          </>
                                        )}
                                      </button>
                                    </Can>
                                  </div>
                                )}

                                {/* Action / Review Card if pending, not rework/rejected, and user can action or is administrator */}
                                {isExpensePending && !isRejectedOrRework && canActionExpense && (
                                  <div className="p-3.5 rounded border border-outline-variant bg-surface-container flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3 shadow-2xs">
                                    <div className="space-y-1">
                                      <div className="flex items-center gap-2">
                                        <span className="px-2 py-0.5 rounded text-[11px] font-semibold bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20">
                                          Pending Action
                                        </span>
                                        <span className="text-xs font-semibold text-on-surface">
                                          {activeApp.step_name || 'Expense Approval'} ({activeApp.assigned_role_name || 'Administrator'})
                                        </span>
                                      </div>
                                      {/* <p className="text-[11px] text-on-surface-variant">
                                      {isAdmin
                                        ? 'Administrator permission: You can review and action this approval step directly.'
                                        : (activeApp.can_action
                                          ? 'You are assigned as an authorized approver for this step.'
                                          : `Assigned to ${activeApp.assigned_role_name || 'Administrator'}`)}
                                    </p> */}
                                    </div>

                                    <div className="flex flex-col items-end gap-1.5 w-full md:w-auto">
                                      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 w-full md:w-auto">
                                        <input
                                          type="text"
                                          value={expenseRemarks[exp.expense_id] || ''}
                                          onChange={(e) => {
                                            const val = e.target.value;
                                            setExpenseRemarks(prev => ({ ...prev, [exp.expense_id]: val }));
                                            if (val.trim() && reworkErrors[exp.expense_id]) {
                                              setReworkErrors(prev => {
                                                const next = { ...prev };
                                                delete next[exp.expense_id];
                                                return next;
                                              });
                                            }
                                          }}
                                          placeholder="Add remark (Required for Rework)..."
                                          className={`px-3 py-1.5 rounded border text-xs text-on-surface focus:outline-none placeholder:text-on-surface-variant/60 w-full sm:w-56 transition-all ${reworkErrors[exp.expense_id]
                                            ? 'border-rose-500 bg-rose-500/10 focus:border-rose-600 focus:ring-1 focus:ring-rose-500'
                                            : 'border-outline bg-surface-container-low focus:border-primary'
                                            }`}
                                        />
                                        <div className="flex items-center gap-2 shrink-0">
                                          <button
                                            type="button"
                                            disabled={actioningExpenseId === exp.expense_id}
                                            onClick={() => handleInlineExpenseAction(exp, 'APPROVED', false)}
                                            className="px-3 py-1.5 rounded bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                            title="Approve for Worker reimbursement"
                                          >
                                            {actioningExpenseId === exp.expense_id && actioningActionType === 'APPROVED' ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Approving...</span>
                                              </>
                                            ) : (
                                              <>
                                                <Check className="w-3.5 h-3.5" />
                                                <span>Approve</span>
                                              </>
                                            )}
                                          </button>
                                          {canMarkCredit && (
                                            <button
                                              type="button"
                                              disabled={actioningExpenseId === exp.expense_id}
                                              onClick={() => handleInlineExpenseAction(exp, 'APPROVED', true)}
                                              className="px-3 py-1.5 rounded bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                              title="Approve & mark as Credit Bill assigned to you (Collectable at Main Cash Office)"
                                            >
                                              {actioningExpenseId === exp.expense_id && actioningActionType === 'APPROVED_CREDIT' ? (
                                                <>
                                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                  <span>Marking Credit...</span>
                                                </>
                                              ) : (
                                                <>
                                                  <CreditCard className="w-3.5 h-3.5" />
                                                  <span>Approve as Credit</span>
                                                </>
                                              )}
                                            </button>
                                          )}
                                          <button
                                            type="button"
                                            disabled={actioningExpenseId === exp.expense_id}
                                            onClick={() => handleInlineExpenseAction(exp, 'REWORK')}
                                            className="px-3 py-1.5 rounded bg-gray-400 text-white text-xs font-semibold hover:bg-black transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                          >
                                            {actioningExpenseId === exp.expense_id && actioningActionType === 'REWORK' ? (
                                              <>
                                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                                <span>Reworking...</span>
                                              </>
                                            ) : (
                                              <>
                                                <RotateCcw className="w-3.5 h-3.5" />
                                                <span>Rework</span>
                                              </>
                                            )}
                                          </button>
                                        </div>
                                      </div>
                                      {reworkErrors[exp.expense_id] && (
                                        <div className="text-[11px] text-rose-600 dark:text-rose-400 flex items-center gap-1 animate-pulse self-start sm:self-auto">
                                          <span>{reworkErrors[exp.expense_id]}</span>
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                )}

                                {/* Expense Context Details Card */}
                                <div className="p-3.5 rounded border border-outline-variant bg-surface-container space-y-3">
                                  <div className="flex items-center justify-between pb-1 border-b border-outline-variant/60">
                                    <span className="text-xs font-bold tracking-wider text-on-surface">Expense Information</span>
                                    {!exp.claim && (isRejectedOrRework || isExpenseApproved) && (
                                      <Can permission={canEditExpense ? true : ["maintenance.change_my_expence", "accounts.change_others_expence", "finance.change_expense", "finance.add_expense"] as any}>
                                        <button
                                          type="button"
                                          disabled={updatingExpenseId === exp.expense_id}
                                          onClick={() => openEditExpenseModal(exp)}
                                          className="px-3 py-1.5 rounded border border-outline hover:border-primary text-on-surface text-xs font-semibold hover:bg-surface-container-high transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs disabled:opacity-50"
                                          title={isExpenseApproved ? "Edit approved expense (Will move back to Approval)" : "Edit expense"}
                                        >
                                          <Pencil className="w-3.5 h-3.5 text-primary" />
                                          <span>{isExpenseApproved ? 'Edit' : 'Edit Expense'}</span>
                                        </button>
                                      </Can>
                                    )}
                                  </div>


                                  <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-5 gap-3 text-xs">
                                    <div>
                                      <span className="text-[10px] text-on-surface-variant font-medium block">Expense Category</span>
                                      <span className="text-on-surface font-semibold">{catName}</span>
                                    </div>
                                    <div>
                                      <span className="text-[10px] text-on-surface-variant font-medium block">Technician / Worker</span>
                                      <div className="flex items-center gap-1.5 mt-0.5">
                                        <AvatarCircle user={workerObj} name={workerName} size="xs" />
                                        <span className="text-on-surface font-medium truncate">{workerName}</span>
                                      </div>
                                    </div>
                                    <div>
                                      <span className="text-[10px] text-on-surface-variant font-medium block">Sub Department</span>
                                      <span className="text-on-surface font-medium">{subDeptName || '-'}</span>
                                    </div>
                                    <div>
                                      <span className="text-[10px] text-on-surface-variant font-medium block">Responsible Store</span>
                                      <span className="text-on-surface font-medium">{storeName}</span>
                                    </div>
                                    <div>
                                      <span className="text-[10px] text-on-surface-variant font-medium block">Amount (KD)</span>
                                      <span className="text-emerald-600 font-bold">{parseFloat(exp.amount || '0').toFixed(3)}</span>
                                    </div>
                                  </div>

                                  {exp.is_credit && (() => {
                                    const cObj = exp.credit_assigned_to_detail || (typeof exp.credit_assigned_to === 'object' ? exp.credit_assigned_to : null);
                                    const cName = cObj?.full_name || cObj?.username || (exp.credit_assigned_to ? `Office Staff #${exp.credit_assigned_to}` : 'Office Administrator');
                                    const cEmp = cObj?.employee_no ? ` (${cObj.employee_no})` : '';
                                    const cRole = cObj?.role || 'Office Administrator';
                                    return (
                                      <div className="p-2.5 rounded bg-indigo-500/10 border border-indigo-500/25 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                                        <div className="flex items-center gap-2.5 min-w-0">
                                          <AvatarCircle user={cObj} name={cName} size="xs" />
                                          <div className="min-w-0">
                                            <div className="flex items-center gap-1.5 flex-wrap">
                                              <span className="text-[10px] font-bold uppercase tracking-wider text-indigo-700 dark:text-indigo-300 inline-flex items-center gap-1">
                                                <CreditCard className="w-3 h-3" />
                                                <span>Credit Bill — Linked Office Staff</span>
                                              </span>
                                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-600/15 text-indigo-700 dark:text-indigo-300 font-semibold inline-flex items-center gap-1">
                                                <Building2 className="w-2.5 h-2.5" />
                                                <span>Main Cash Office Only</span>
                                              </span>
                                            </div>
                                            <div className="font-bold text-on-surface truncate mt-0.5">
                                              {cName}{cEmp} <span className="font-normal text-on-surface-variant">• {cRole}</span>
                                            </div>
                                          </div>
                                        </div>
                                        {exp.credit_marked_at && (
                                          <span className="text-[10px] text-on-surface-variant shrink-0">
                                            Marked on {formatToDdMmYyyy(exp.credit_marked_at)}
                                          </span>
                                        )}
                                      </div>
                                    );
                                  })()}

                                  {getCleanRemarks(exp.remarks) && (
                                    <div className="pt-2 border-t border-outline-variant/60">
                                      <span className="text-[10px] text-on-surface-variant font-medium block mb-1">Remarks / Description:</span>
                                      <p className="p-2.5 rounded bg-surface-container-low border border-outline-variant/80 italic text-on-surface text-xs">
                                        "{getCleanRemarks(exp.remarks)}"
                                      </p>
                                    </div>
                                  )}
                                </div>
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                </tbody>
              </table>
            </div>

            {/* Pagination Component */}
            <Pagination
              currentPage={currentPage}
              totalItems={totalItemsCount}
              itemsPerPage={itemsPerPage}
              onPageChange={handlePageChange}
              onItemsPerPageChange={handleItemsPerPageChange}
              itemsPerPageOptions={[25, 50, 100, 200]}
            />
          </>
        )}
      </div>

      {/* MODAL: CREATE NEW EXPENSE */}
      {showCreateExpenseModal && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4 sm:p-6 overflow-y-auto animate-in fade-in duration-150">
          <div className="bg-surface-container rounded border border-outline-variant/80 max-w-xl w-full p-4 sm:p-4 shadow-2xl text-on-surface relative overflow-hidden transition-all h-[85vh] max-h-[720px] min-h-[560px] flex flex-col">
            {/* Modal Header */}
            <div className="flex items-center justify-between border-b border-outline-variant/80 pb-3.5 shrink-0">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded bg-primary/10 border border-primary/20 text-primary flex items-center justify-center shadow-xs shrink-0">
                  <Receipt className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-on-surface tracking-tight">Create New Expense Entry</h3>
                  <p className="text-xs text-on-surface-variant font-normal mt-0.5">Submit maintenance costs, parts, travel, or service bills</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => { resetForm(); setShowCreateExpenseModal(false); }}
                className="p-2 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
                title="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {formError && (
              <div className="p-3.5 rounded bg-rose-500/10 border border-rose-500/25 text-rose-600 dark:text-rose-400 text-xs flex items-start justify-between gap-3 shadow-xs animate-in fade-in slide-in-from-top-1 duration-150 shrink-0 mt-3">
                <div className="flex items-start gap-2.5 min-w-0">
                  <AlertCircle className="w-4 h-4 shrink-0 text-rose-500 mt-0.5" />
                  <span className="whitespace-pre-line leading-relaxed font-medium">{formError}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setFormError(null)}
                  className="text-rose-500 hover:text-rose-700 p-1 rounded hover:bg-rose-500/15 shrink-0 cursor-pointer transition-colors"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {loadingDropdowns ? (
              <div className="flex-1 flex items-center justify-center p-10 text-center text-xs text-on-surface-variant gap-2">
                <Loader2 className="w-4 h-4 animate-spin text-primary" /> Loading options...
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="flex-1 overflow-y-auto flex flex-col justify-between pt-4 pr-1 space-y-4">
                <div className="space-y-4">
                  {/* STEP 1: TICKET SELECTION OPTION (Always visible) */}
                  <div>
                    <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                      <span className="flex items-center gap-1.5">
                        <FileText className="w-3.5 h-3.5 text-primary" />
                        <span>Select Maintenance Ticket </span>
                      </span>
                      {ticketSearching && (
                        <span className="text-[10px] text-primary font-normal flex items-center gap-1">
                          <Loader2 className="w-3 h-3 animate-spin" />
                        </span>
                      )}
                    </label>
                    <SearchableSelect
                      value={selectedTicketId}
                      onChange={(val) => handleTicketChange(val)}
                      onSearchChange={(q) => setTicketSearchQuery(q)}
                      loading={ticketSearching}
                      options={[
                        { value: '', label: 'Select Linked Maintenance Ticket' },
                        ...ticketsList.map(t => ({
                          value: String(t.ticket_id || t.id),
                          label: `Ticket ${t.ticket_id || t.id} ${t.work_order_no ? `(WO: ${t.work_order_no})` : ''} - ${t.title || 'Support Ticket'}`
                        }))
                      ]}
                      placeholder="-- Search Ticket by WO# or Title"
                    />
                  </div>

                  {!selectedTicketId ? (
                    <div className="p-8 rounded bg-surface-container-low border border-dashed border-outline-variant text-center text-xs text-on-surface-variant flex flex-col items-center justify-center gap-2 my-4">
                      <Ticket className="w-8 h-8 text-on-surface-variant/40" />
                      <span>Select a maintenance ticket above to unlock workers, store, and expense details.</span>
                    </div>
                  ) : !isTicketSubDeptInLedgerBatch ? (
                    <div className="p-6 rounded bg-amber-500/10 border border-amber-500/30 text-amber-800 dark:text-amber-300 text-xs flex flex-col items-center justify-center gap-2.5 my-4 text-center animate-in fade-in duration-200">
                      <AlertCircle className="w-7 h-7 text-amber-600 dark:text-amber-400 shrink-0" />
                      <div className="space-y-1">
                        <p className="font-bold text-sm text-amber-900 dark:text-amber-200">Cannot Add Expense for Current Department</p>
                        <p className="text-on-surface-variant text-xs max-w-md">
                          The selected ticket is under <strong>{selectedTicketSubDeptName || selectedTicketDepartment?.departmentName || 'this department'}</strong>, which is not configured in any Ledger Batch. Expenses cannot be created for this department.
                        </p>
                      </div>
                    </div>
                  ) : (
                    <>
                      {/* STEP 2: WORKER, STORE & CATEGORY (Shown after ticket is selected) */}
                      <div className="space-y-4 animate-in fade-in slide-in-from-top-2 duration-200">
                        {/* WORKER  */}
                        <div>
                          <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                            <span className="flex items-center gap-1.5">
                              <User className="w-3.5 h-3.5 text-primary" />
                              <span>Allocated Worker</span>
                            </span>
                            {/* {ticketWorkers.length > 0 && (
                              <span className="text-[10px] px-2 py-0.5 rounded bg-primary/10 text-primary font-medium border border-primary/20">
                                {ticketWorkers.length} assigned to ticket
                              </span>
                            )} */}
                          </label>
                          <SearchableSelect
                            value={selectedWorkerId}
                            onChange={(val) => setSelectedWorkerId(val)}
                            options={workerDropdownOptions}
                            placeholder="-- Select Worker --"
                          />
                        </div>

                        {/* RESPONSIBLE STORE */}
                        <div>
                          <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                            <span className="flex items-center gap-1.5">
                              <Building2 className="w-3.5 h-3.5 text-primary" />
                              <span>Responsible Store</span>
                            </span>

                          </label>
                          <SearchableSelect
                            disabled
                            value={selectedStoreId}
                            onChange={(val) => setSelectedStoreId(val)}
                            options={storeDropdownOptions}
                            placeholder="-- Select Store --"
                          />
                        </div>

                        {/* EXPENSE TYPE CATEGORY */}
                        <div>
                          <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                            <span className="flex items-center gap-1.5">
                              <Receipt className="w-3.5 h-3.5 text-primary" />
                              <span>Expense Category *</span>
                            </span>

                          </label>
                          <SearchableSelect
                            value={selectedExpenseTypeId}
                            onChange={handleExpenseTypeChange}
                            options={expenseTypeDropdownOptions}
                            placeholder="-- Select Expense Category --"
                          />
                        </div>
                      </div>

                      {!selectedExpenseTypeId ? (
                        <div className="p-3.5 rounded bg-surface-container-low border border-dashed border-outline-variant text-center text-xs text-on-surface-variant flex items-center justify-center gap-2">
                          <span>Select an expense category to enter amount and bill details.</span>
                        </div>
                      ) : (
                        <>
                          {/* STEP 3: AMOUNT & EXPENSE DATE (Shown after category is selected) */}
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 animate-in fade-in slide-in-from-top-2 duration-200">
                            <div>
                              <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center gap-1.5">
                                <DollarSign className="w-3.5 h-3.5 text-primary" />
                                <span>Amount *</span>
                              </label>
                              <input
                                type="number"
                                step="0.001"
                                min="0.001"
                                placeholder="0.000"
                                value={amount}
                                onChange={(e) => setAmount(e.target.value)}
                                className="w-full bg-surface-container-low border border-outline-variant text-on-surface text-xs rounded px-3.5 py-2.5 focus:outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 transition-all shadow-2xs hover:border-outline"
                                required
                              />
                            </div>

                            <div>
                              <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                                <span className="flex items-center gap-1.5">
                                  <Calendar className="w-3.5 h-3.5 text-primary" />
                                  <span>Expense Date *</span>
                                </span>
                                {ticketCreatedDateFormatted && (
                                  <span className="text-[10px] text-on-surface-variant font-normal">
                                    Min: {ticketCreatedDateFormatted}
                                  </span>
                                )}
                              </label>
                              <input
                                type="date"
                                min={ticketCreatedDateIso || undefined}
                                value={expenseDate}
                                onChange={(e) => setExpenseDate(e.target.value)}
                                className={`w-full bg-surface-container-low border text-on-surface text-xs rounded px-3.5 py-2.5 focus:outline-none focus:ring-2 transition-all shadow-2xs cursor-pointer ${ticketCreatedDateIso && expenseDate && expenseDate < ticketCreatedDateIso
                                  ? 'border-rose-500 focus:border-rose-500 focus:ring-rose-500/20'
                                  : 'border-outline-variant focus:border-primary focus:ring-primary/20 hover:border-outline'
                                  }`}
                                required
                              />

                              {ticketCreatedDateIso && expenseDate && expenseDate < ticketCreatedDateIso && (
                                <p className="text-[11px] text-rose-500 mt-1 flex items-center gap-1 font-medium">
                                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                                  <span>Must be on or after ticket created date ({ticketCreatedDateFormatted}).</span>
                                </p>
                              )}
                            </div>
                          </div>

                          {(!amount || parseFloat(amount) <= 0) ? (
                            <div className="p-3 rounded bg-surface-container-low border border-dashed border-outline-variant text-center text-xs text-on-surface-variant flex items-center justify-center gap-2">
                              <span>Enter the expense amount above to add remarks and receipts.</span>
                            </div>
                          ) : (
                            <div className="space-y-4 animate-in fade-in slide-in-from-top-2 duration-200">
                              {/* STEP 4: REMARKS / DESCRIPTION */}
                              <div>
                                <div className="flex items-center justify-between mb-1.5">
                                  <label className="block text-xs font-semibold text-on-surface">
                                    Remarks / Description
                                    {isRemarksRequired ? (
                                      <span className="text-red-500 font-bold ml-1">*</span>
                                    ) : (
                                      <span className="text-[10px] text-on-surface-variant font-normal ml-1.5">(optional)</span>
                                    )}
                                  </label>
                                  {isRemarksRequired && (
                                    <span className="text-[10px] font-semibold text-red-500 bg-red-500/10 px-1.5 py-0.5 rounded border border-red-500/20">
                                      Required
                                    </span>
                                  )}
                                </div>
                                <textarea
                                  rows={2}
                                  required={isRemarksRequired}
                                  placeholder={isRemarksRequired ? "Remarks / Description (required for this category)..." : "Optional notes or details about this expense..."}
                                  value={remarks}
                                  onChange={(e) => setRemarks(e.target.value)}
                                  className={`w-full bg-surface-container-low border text-on-surface text-xs rounded p-3 focus:outline-none transition-all shadow-2xs resize-none ${formError && isRemarksRequired && !remarks.trim()
                                    ? 'border-red-500 focus:border-red-500 focus:ring-2 focus:ring-red-500/20'
                                    : 'border-outline-variant focus:border-primary focus:ring-2 focus:ring-primary/20 hover:border-outline'
                                    }`}
                                />
                                {formError && isRemarksRequired && !remarks.trim() && (
                                  <p className="text-xs text-red-500 mt-1 font-medium flex items-center gap-1">
                                    <span>⚠️</span> Remarks are required for this expense category.
                                  </p>
                                )}
                              </div>

                              {/* STEP 5: RECEIPT & MEDIA FILES SELECTION */}
                              {selectedExpenseTypeObj && (
                                <div className="space-y-2 pt-1">
                                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                                    <span className="flex items-center gap-1.5">
                                      <Paperclip className="w-3.5 h-3.5 text-primary" />
                                      <span>Receipt / Attachments</span>
                                      {isReceiptRequired ? (
                                        <span className="text-[10px] px-2 py-0.5 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400 font-semibold border border-amber-500/20 ml-1">
                                          * Required
                                        </span>
                                      ) : (
                                        <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-medium border border-emerald-500/20 ml-1">
                                          Optional
                                        </span>
                                      )}
                                    </span>
                                    {attachedMediaList.length > 0 && (
                                      <span className="text-[10px] px-2 py-0.5 rounded bg-primary/10 text-primary font-semibold border border-primary/20">
                                        {attachedMediaList.length} file(s) attached
                                      </span>
                                    )}
                                  </label>
                                  <div
                                    onClick={() => document.getElementById('expense-receipt-file-input')?.click()}
                                    className="border-2 border-dashed border-outline-variant hover:border-primary hover:bg-primary/5 rounded p-4 sm:p-5 text-center cursor-pointer bg-surface-container-low/70 transition-all group"
                                  >
                                    <input
                                      id="expense-receipt-file-input"
                                      type="file"
                                      multiple
                                      accept="image/*,application/pdf,video/*"
                                      className="hidden"
                                      onChange={handleFilePicked}
                                    />
                                    <div className="flex flex-col items-center gap-1.5 text-on-surface-variant">
                                      <div className="w-10 h-10 rounded bg-primary/10 border border-primary/20 text-primary flex items-center justify-center group-hover:scale-110 group-hover:bg-primary group-hover:text-on-primary transition-all duration-200 shadow-xs">
                                        <Upload className="w-5 h-5" />
                                      </div>
                                      <p className="text-xs font-semibold text-on-surface">Click or drag receipts (Images, PDFs, Videos)</p>
                                      <p className="text-[10px] text-on-surface-variant">
                                        {isReceiptRequired ? 'Receipt files are mandatory for this category' : 'Receipt files are optional for this category'}
                                      </p>
                                    </div>
                                  </div>

                                  {/* ATTACHED MEDIA PREVIEW BADGES */}
                                  {attachedMediaList.length > 0 && (
                                    <div className="mt-2.5 space-y-2 max-h-36 overflow-y-auto scrollbar-thin">
                                      {attachedMediaList.map((item) => (
                                        <div key={item.id} className="flex items-center justify-between p-2.5 rounded bg-surface-container-high border border-outline-variant/80 text-xs shadow-2xs hover:border-outline transition-all">
                                          <div className="flex items-center gap-2.5 min-w-0">
                                            {item.file.type.startsWith('image/') ? (
                                              <div className="w-9 h-9 rounded bg-black/80 border border-outline-variant/60 overflow-hidden flex items-center justify-center shrink-0">
                                                <img
                                                  src={item.previewUrl}
                                                  alt={item.file.name}
                                                  style={{ transform: `rotate(${item.rotation}deg)` }}
                                                  className="w-full h-full object-contain"
                                                />
                                              </div>
                                            ) : (
                                              <div className="w-9 h-9 rounded bg-primary/10 border border-primary/20 flex items-center justify-center shrink-0">
                                                <Paperclip className="w-4 h-4 text-primary" />
                                              </div>
                                            )}
                                            <div className="min-w-0">
                                              <p className="font-semibold text-on-surface truncate text-xs">{item.file.name}</p>
                                              <p className="text-[10px] text-on-surface-variant">
                                                {(item.file.size / 1024).toFixed(1)} KB {item.rotation ? `• Rotated ${item.rotation}°` : ''}
                                              </p>
                                            </div>
                                          </div>
                                          <div className="flex items-center gap-1.5">
                                            <button
                                              type="button"
                                              onClick={() => setPendingUploadQueue([item])}
                                              className="px-2.5 py-1 rounded border border-outline-variant text-[11px] font-medium text-on-surface hover:text-primary hover:border-primary hover:bg-primary/5 transition-colors cursor-pointer"
                                              title="Rotate / Review file"
                                            >
                                              Rotate
                                            </button>
                                            <button
                                              type="button"
                                              onClick={() => handleRemoveAttachedMedia(item.id)}
                                              className="p-1.5 rounded text-on-surface-variant hover:text-rose-500 hover:bg-rose-500/10 transition-colors cursor-pointer"
                                              title="Remove file"
                                            >
                                              <X className="w-4 h-4" />
                                            </button>
                                          </div>
                                        </div>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          )}
                        </>
                      )}
                    </>
                  )}
                </div>

                {/* Modal Footer Actions */}
                <div className="flex items-center justify-end gap-3 pt-4 border-t border-outline-variant/80 shrink-0 mt-auto">
                  <button
                    type="button"
                    onClick={() => { resetForm(); setShowCreateExpenseModal(false); }}
                    className="px-4 py-2 rounded border border-outline-variant text-xs font-semibold text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={submitting || !selectedTicketId || !selectedExpenseTypeId || !amount || !isTicketSubDeptInLedgerBatch}
                    className="px-5 py-2.5 rounded bg-primary text-on-primary text-xs font-bold hover:bg-primary/90 active:scale-[0.98] shadow-md hover:shadow-primary/25 disabled:opacity-50 disabled:pointer-events-none transition-all cursor-pointer inline-flex items-center gap-2"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="w-4 h-4 animate-spin" />
                        <span>Creating...</span>
                      </>
                    ) : (
                      <span>Submit Expense Entry</span>
                    )}
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}

      {/* MODAL: PRE-UPLOAD MEDIA ROTATION & REVIEW */}
      {pendingUploadQueue && (
        <div className="fixed inset-0 z-[120] bg-black/80 backdrop-blur-xs flex items-center justify-center p-4 sm:p-6 animate-in fade-in duration-150">
          <div className="bg-surface-container rounded border border-outline-variant/80 max-w-2xl w-full p-6 space-y-5 shadow-2xl flex flex-col max-h-[90vh]">
            <div className="flex items-center justify-between pb-3.5 border-b border-outline-variant/80">
              <div>
                <h3 className="text-sm font-bold text-on-surface uppercase tracking-wider">Review & Adjust Orientation</h3>
                <p className="text-xs text-on-surface-variant mt-0.5">Rotate image(s) upright before attaching ({pendingUploadQueue.length} selected)</p>
              </div>
              <button
                type="button"
                onClick={handleCancelPendingUpload}
                className="p-2 rounded hover:bg-surface-container-high text-on-surface-variant hover:text-on-surface cursor-pointer transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="py-2 overflow-y-auto max-h-[60vh] space-y-4 my-2 scrollbar-thin">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {pendingUploadQueue.map((item, idx) => (
                  <div key={item.id} className="bg-surface-container-low p-3.5 rounded border border-outline-variant flex flex-col gap-2.5 relative shadow-2xs">
                    <div className="w-full h-44 bg-black/80 rounded overflow-hidden flex items-center justify-center relative p-1 border border-outline-variant/50">
                      {item.file.type.startsWith('image/') ? (
                        <img
                          src={item.previewUrl}
                          alt={item.file.name}
                          style={{
                            transform: `rotate(${item.rotation}deg)`,
                            transition: 'transform 0.25s cubic-bezier(0.4, 0, 0.2, 1)'
                          }}
                          className="max-w-full max-h-full object-contain"
                        />
                      ) : item.file.type.startsWith('video/') ? (
                        <video
                          src={item.previewUrl}
                          controls
                          style={{
                            transform: `rotate(${item.rotation}deg)`,
                            transition: 'transform 0.25s cubic-bezier(0.4, 0, 0.2, 1)'
                          }}
                          className="max-w-full max-h-full object-contain"
                        />
                      ) : (
                        <div className="text-white text-xs font-semibold p-4 text-center">
                          <Paperclip className="w-8 h-8 mx-auto mb-2 text-primary" />
                          <span>{item.file.name}</span>
                        </div>
                      )}
                    </div>

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-xs font-medium text-on-surface truncate max-w-[140px]" title={item.file.name}>
                        {item.file.name}
                      </span>

                      {(item.file.type.startsWith('image/') || item.file.type.startsWith('video/')) && (
                        <div className="flex items-center gap-1 bg-surface-container-high px-2 py-1 rounded border border-outline-variant">
                          <button
                            type="button"
                            onClick={() => {
                              setPendingUploadQueue(prev => prev ? prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation - 90 + 360) % 360 } : it) : null);
                            }}
                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer transition-colors"
                            title="Rotate 90° Left"
                          >
                            <RotateCcw className="w-3.5 h-3.5" />
                          </button>
                          <span className="text-[10px] font-bold text-primary px-1">{item.rotation}°</span>
                          <button
                            type="button"
                            onClick={() => {
                              setPendingUploadQueue(prev => prev ? prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation + 90) % 360 } : it) : null);
                            }}
                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer transition-colors"
                            title="Rotate 90° Right"
                          >
                            <RotateCw className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="flex items-center justify-end gap-3 pt-3.5 border-t border-outline-variant/80">
              <button
                type="button"
                onClick={handleCancelPendingUpload}
                className="px-4 py-2 border border-outline-variant rounded text-xs font-semibold text-on-surface hover:bg-surface-container-high cursor-pointer transition-colors"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmPendingUpload}
                className="px-5 py-2.5 bg-primary text-on-primary text-xs font-bold rounded hover:bg-primary/90 shadow-md hover:shadow-primary/25 transition-all flex items-center gap-2 cursor-pointer active:scale-[0.98]"
              >
                Attach Media ({pendingUploadQueue.length})
              </button>
            </div>
          </div>
        </div>
      )}

      {/* POPUP MODAL: EXPENSE ITEM DETAILS */}
      {previewExpenseItem && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4 sm:p-6 animate-in fade-in duration-150" onClick={() => setPreviewExpenseItem(null)}>
          <div className="bg-surface-container rounded border border-outline-variant/80 max-w-xl w-full p-6 sm:p-7 space-y-4 shadow-2xl max-h-[90vh] overflow-y-auto" onClick={e => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-outline-variant/80 pb-3.5">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded bg-primary/10 border border-primary/20 text-primary flex items-center justify-center shadow-xs shrink-0">
                  <Receipt className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-on-surface tracking-tight">Expense #{previewExpenseItem.expense_id}</h3>
                  <p className="text-xs text-on-surface-variant font-normal">Line item transaction summary</p>
                </div>
              </div>
              <button onClick={() => setPreviewExpenseItem(null)} className="p-2 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"><X className="w-5 h-5" /></button>
            </div>

            {/* Visual Approval Stepper Pipeline in Preview Modal */}
            {!isPipelineDisabled && (() => {
              const modalApprovalData = getExpenseApprovalGroup(previewExpenseItem);
              if (!modalApprovalData?.group) return null;
              return (
                <div className="space-y-1.5">
                  <span className="text-[11px] font-semibold text-on-surface flex items-center gap-1.5">
                    <ShieldCheck className="w-3.5 h-3.5 text-primary" /> Multi-Step Approval Progress
                  </span>
                  {renderApprovalStepper(modalApprovalData.group)}
                </div>
              );
            })()}

            <div className="space-y-2 text-xs">
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Category:</span>
                <span className="font-semibold text-on-surface">
                  {previewExpenseItem.expense_type_detail?.expense_name || 'General'}
                </span>
              </div>
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Amount:</span>
                <span className="font-extrabold text-emerald-600 dark:text-emerald-400">
                  {parseFloat(previewExpenseItem.amount || '0').toFixed(3)} KD
                </span>
              </div>
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Expense Date:</span>
                <span className="font-semibold text-on-surface">{formatToDdMmYyyy(previewExpenseItem.expense_date) || 'N/A'}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Worker:</span>
                <span className="font-semibold text-on-surface">
                  {previewExpenseItem.worker_detail?.full_name || previewExpenseItem.worker_detail?.username || `Worker ${previewExpenseItem.worker}`}
                </span>
              </div>
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Store Location:</span>
                <span className="font-semibold text-on-surface">
                  {typeof previewExpenseItem.responsible_store === 'object' && previewExpenseItem.responsible_store ? previewExpenseItem.responsible_store.store_name : ((previewExpenseItem as any).store_detail?.store_name || 'General')}
                </span>
              </div>
              <div className="flex justify-between py-1 border-b border-outline-variant/50">
                <span className="text-on-surface-variant font-medium">Linked Ticket:</span>
                <span className="font-semibold text-primary font-mono">
                  {(() => {
                    const rawTicket: any = previewExpenseItem.ticket_details || previewExpenseItem.ticket;
                    if (typeof rawTicket === 'object' && rawTicket) {
                      return rawTicket.work_order_no || (rawTicket.ticket_id ? `${rawTicket.ticket_id}` : 'Linked Ticket');
                    }
                    return rawTicket ? `${rawTicket}` : 'None';
                  })()}
                </span>
              </div>
              {getCleanRemarks(previewExpenseItem.remarks) && (
                <div className="pt-2">
                  <span className="text-on-surface-variant font-medium flex items-center gap-1.5 mb-1">
                    Remarks / Description:
                    <AiRemarkBadge expense={previewExpenseItem} />
                  </span>
                  <p className="p-2 rounded bg-surface-container-low border border-outline-variant italic text-on-surface text-xs">
                    {getCleanRemarks(previewExpenseItem.remarks)}
                  </p>
                  <AiOriginalRemark expense={previewExpenseItem} />
                </div>
              )}

              {(() => {
                const modalMedia: any[] = [
                  ...(previewExpenseItem.receipts || []),
                  ...(previewExpenseItem.receipt && !previewExpenseItem.receipts?.some((r: any) => r.media_id === previewExpenseItem.receipt?.media_id) ? [previewExpenseItem.receipt] : [])
                ];
                if (modalMedia.length === 0) return null;
                return (
                  <div className="pt-3 border-t border-outline-variant/60">
                    <span className="text-[11px] font-semibold text-on-surface flex items-center gap-1.5 mb-2">
                      <Paperclip className="w-3.5 h-3.5 text-primary" /> Attached Expense Bill ({modalMedia.length})
                    </span>
                    <div className="grid grid-cols-2 gap-2 max-h-48 overflow-y-auto pr-1">
                      {modalMedia.map((m, mIdx) => {
                        const url = getMediaUrl(m.file_url);
                        const isImg = isImage(m.file_name);
                        return (
                          <button
                            key={m.media_id || mIdx}
                            type="button"
                            onClick={() => setMediaPreviewState({ items: modalMedia, index: mIdx })}
                            className="flex items-center gap-2.5 p-2 rounded bg-surface-container-high border border-outline-variant/80 hover:border-primary text-xs transition-all cursor-pointer text-left group shadow-2xs"
                          >
                            <div className="w-9 h-9 rounded overflow-hidden bg-black/10 shrink-0 flex items-center justify-center relative border border-outline-variant/50">
                              {isImg ? (
                                <img
                                  src={url}
                                  alt={m.file_name}
                                  style={{ transform: `rotate(${m.rotation || 0}deg)` }}
                                  className="w-full h-full object-cover group-hover:scale-105 transition-transform"
                                />
                              ) : isAudio(m.file_name) ? (
                                <Headphones className="w-4 h-4 text-primary" />
                              ) : isVideo(m.file_name) ? (
                                <Video className="w-4 h-4 text-primary" />
                              ) : (
                                <FileText className="w-4 h-4 text-on-surface-variant" />
                              )}
                            </div>
                            <div className="min-w-0 flex-1">
                              <p className="font-medium text-on-surface truncate text-[11px]">{m.file_name || `Receipt ${m.media_id}`}</p>
                              <p className="text-[9px] text-primary font-semibold flex items-center gap-0.5 mt-0.5">
                                <Eye className="w-2.5 h-2.5" /> Preview
                              </p>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })()}
            </div>

            <div className="flex items-center justify-between pt-3 border-t border-outline-variant/80">
              {(() => {
                const previewApprovalData = getExpenseApprovalGroup(previewExpenseItem);
                const isPreviewReworkOrRejected = Boolean(
                  previewExpenseItem.status_display === 'Rework' ||
                  previewExpenseItem.status_display === 'Rejected' ||
                  previewApprovalData?.app?.status === 'Rework' ||
                  previewApprovalData?.app?.status === 'Rejected'
                );
                const canEditPreview = !previewExpenseItem.claim && (previewExpenseItem.approved || isPreviewReworkOrRejected);
                if (!canEditPreview) return <div />;
                return (
                  <button
                    type="button"
                    onClick={() => {
                      const itemToEdit = previewExpenseItem;
                      setPreviewExpenseItem(null);
                      openEditExpenseModal(itemToEdit);
                    }}
                    className="px-3.5 py-2 rounded bg-primary text-on-primary text-xs font-bold hover:bg-primary/90 transition-colors flex items-center gap-1.5 cursor-pointer shadow-xs"
                    title="Edit expense details"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    <span>Edit Expense</span>
                  </button>
                );
              })()}
              <button
                onClick={() => setPreviewExpenseItem(null)}
                className="px-4 py-2 rounded border border-outline-variant text-xs font-semibold text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {/* POPUP MODAL: EDIT & RESUBMIT EXPENSE */}
      {editingExpense && (
        <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4 sm:p-6 overflow-y-auto animate-in fade-in duration-150">
          <div className="bg-surface-container rounded border border-outline-variant/80 max-w-3xl w-full p-6 sm:p-7 space-y-5 shadow-2xl text-on-surface relative overflow-hidden transition-all max-h-[90vh] overflow-y-auto">
            {/* Modal Header */}
            <div className="flex items-center justify-between border-b border-outline-variant/80 pb-3.5">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded bg-purple-500/10 border border-purple-500/20 text-purple-600 dark:text-purple-400 flex items-center justify-center shadow-xs shrink-0">
                  <Pencil className="w-5 h-5" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-on-surface tracking-tight">Edit & Resubmit Expense {editingExpense.expense_id}</h3>
                  <p className="text-xs text-on-surface-variant font-normal mt-0.5">
                    Original Date: {formatToDdMmYyyy(editingExpense.expense_date)} • Saving updates will reset approval to the initial step 1
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => { resetForm(); setEditingExpense(null); }}
                className="p-2 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
                title="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {formError && (
              <div className="p-3.5 rounded bg-rose-500/10 border border-rose-500/25 text-rose-600 dark:text-rose-400 text-xs flex items-start justify-between gap-3 shadow-xs">
                <div className="flex items-start gap-2.5 min-w-0">
                  <AlertCircle className="w-4 h-4 shrink-0 text-rose-500 mt-0.5" />
                  <span className="whitespace-pre-line leading-relaxed font-medium">{formError}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setFormError(null)}
                  className="text-rose-500 hover:text-rose-700 p-1 rounded hover:bg-rose-500/15 shrink-0 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            <form onSubmit={handleUpdateExpenseSubmit} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {/* Linked Maintenance Ticket */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <FileText className="w-3.5 h-3.5 text-primary" />
                      <span>Linked Maintenance Ticket *</span>
                    </span>
                    {ticketSearching && (
                      <span className="text-[10px] text-primary font-normal flex items-center gap-1">
                        <Loader2 className="w-3 h-3 animate-spin" />
                      </span>
                    )}
                  </label>
                  <SearchableSelect
                    value={selectedTicketId}
                    onChange={(val) => handleTicketChange(val)}
                    onSearchChange={(q) => setTicketSearchQuery(q)}
                    loading={ticketSearching}
                    options={[
                      { value: '', label: 'Select Linked Maintenance Ticket' },
                      ...ticketsList.map(t => ({
                        value: String(t.ticket_id || t.id),
                        label: `${t.work_order_no ? `${t.work_order_no}` : ''} - ${t.title || 'Support Ticket'}`
                      }))
                    ]}
                    placeholder="-- Select Linked Maintenance Ticket"
                  />
                </div>

                {/* Worker / Technician */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <User className="w-3.5 h-3.5 text-primary" />
                      <span>Worker</span>
                    </span>
                    {/* {ticketWorkers.length > 0 && (
                      <span className="text-[10px] px-2 py-0.5 rounded bg-primary/10 text-primary font-medium border border-primary/20">
                        {ticketWorkers.length} assigned to ticket
                      </span>
                    )} */}
                  </label>
                  <SearchableSelect
                    value={selectedWorkerId}
                    onChange={(val) => setSelectedWorkerId(val)}
                    options={workerDropdownOptions}
                    placeholder="-- Select Worker --"
                  />
                </div>

                {/* Responsible Store (Disabled by default, bound to ticket) */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <Building2 className="w-3.5 h-3.5 text-primary" />
                      <span>Responsible Store</span>
                    </span>
                    {/* <span className="text-[10px] px-2 py-0.5 rounded bg-surface-container-high text-on-surface-variant font-medium border border-outline-variant">
                      Auto-linked to Ticket
                    </span> */}
                  </label>
                  <input
                    type="text"
                    disabled
                    value={selectedTicketStore ? selectedTicketStore.storeName : (selectedTicketId ? 'No store linked to ticket' : 'Select ticket first')}
                    className="w-full bg-surface-container-high/60 border border-outline-variant text-on-surface-variant text-xs rounded px-3.5 py-2.5 cursor-not-allowed font-medium"
                  />
                </div>

                {/* Expense Category */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <Receipt className="w-3.5 h-3.5 text-primary" />
                      <span>Expense Category *</span>
                    </span>
                    {/* {selectedTicketDepartment && (
                      <span className="text-[10px] px-2 py-0.5 rounded bg-primary/10 text-primary font-medium border border-primary/20">
                        {selectedTicketDepartment.departmentName}
                      </span>
                    )} */}
                  </label>
                  <SearchableSelect
                    value={selectedExpenseTypeId}
                    onChange={(val) => setSelectedExpenseTypeId(val)}
                    options={expenseTypeDropdownOptions}
                    placeholder="-- Select Expense Category --"
                  />
                </div>

                {/* Amount */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center gap-1.5">
                    <DollarSign className="w-3.5 h-3.5 text-primary" />
                    <span>Amount *</span>
                  </label>
                  <input
                    type="number"
                    step="0.001"
                    min="0.001"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    placeholder="0.000"
                    className="w-full px-3.5 py-2.5 rounded border border-outline bg-surface-container-low text-xs text-on-surface focus:outline-none focus:border-primary font-semibold shadow-2xs"
                    required
                  />
                </div>

                {/* Expense Date */}
                <div>
                  <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center justify-between">
                    <span className="flex items-center gap-1.5">
                      <Calendar className="w-3.5 h-3.5 text-primary" />
                      <span>Expense Date *</span>
                    </span>
                    {ticketCreatedDateFormatted && (
                      <span className="text-[10px] text-on-surface-variant font-normal">
                        Min: {ticketCreatedDateFormatted}
                      </span>
                    )}
                  </label>
                  <input
                    type="date"
                    min={ticketCreatedDateIso || undefined}
                    value={expenseDate}
                    onChange={(e) => setExpenseDate(e.target.value)}
                    className={`w-full px-3.5 py-2.5 rounded border text-xs text-on-surface focus:outline-none focus:ring-2 cursor-pointer shadow-2xs ${ticketCreatedDateIso && expenseDate && expenseDate < ticketCreatedDateIso
                      ? 'bg-surface-container-low border-rose-500 focus:border-rose-500 focus:ring-rose-500/20'
                      : 'bg-surface-container-low border-outline focus:border-primary focus:ring-primary/20'
                      }`}
                    required
                  />

                  {ticketCreatedDateIso && expenseDate && expenseDate < ticketCreatedDateIso && (
                    <p className="text-[11px] text-rose-500 mt-1 flex items-center gap-1 font-medium">
                      <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                      <span>Must be on or after ticket created date ({ticketCreatedDateFormatted}).</span>
                    </p>
                  )}
                </div>
              </div>

              {/* Vendor (Credit Bills only) */}
              {editingExpense.is_credit && (
                <div>
                  <label className="text-xs font-semibold text-on-surface mb-1.5 flex items-center gap-1.5">
                    <Building2 className="w-3.5 h-3.5 text-primary" />
                    <span>Vendor <span className="text-error">*</span></span>
                  </label>
                  <VendorPicker
                    API_URL={API_URL}
                    token={token}
                    value={editVendorId}
                    onChange={(id) => setEditVendorId(id)}
                    disabled={Boolean(updatingExpenseId) || submitting}
                    onBusyChange={setEditVendorBusy}
                  />
                </div>
              )}

              {/* Remarks */}
              <div>
                <label className="block text-xs font-semibold text-on-surface mb-1.5 flex items-center gap-1.5">
                  <MessageSquare className="w-3.5 h-3.5 text-primary" />
                  <span>Remarks / Explanation</span>
                </label>
                <textarea
                  value={remarks}
                  onChange={(e) => setRemarks(e.target.value)}
                  rows={2}
                  placeholder="Provide updated information or response to rework request..."
                  className="w-full px-3.5 py-2.5 rounded border border-outline bg-surface-container-low text-xs text-on-surface focus:outline-none focus:border-primary placeholder:text-on-surface-variant/60 resize-none shadow-2xs"
                />
              </div>

              {/* Existing Receipts Component using MediaGrid */}
              <div className="pt-3 border-t border-outline-variant/60 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-on-surface flex items-center gap-1.5">
                    <Paperclip className="w-3.5 h-3.5 text-primary" />
                    <span>Current Attached Receipts ({existingReceipts.length})</span>
                  </span>
                  <span className="text-[10px] text-on-surface-variant">Click receipt to preview / rotate</span>
                </div>

                {existingReceipts.length > 0 ? (
                  <MediaGrid
                    items={existingReceipts}
                    emptyLabel="No receipts attached yet"
                    onDelete={handleDeleteExistingReceipt}
                    token={token}
                  />
                ) : (
                  <div className="p-3 bg-surface-container-low border border-dashed border-outline-variant rounded text-center text-xs text-on-surface-variant">
                    No receipts currently attached.
                  </div>
                )}
              </div>

              {/* Upload New / Additional Receipts */}
              <div className="space-y-2 pt-2 border-t border-outline-variant/60">
                <label className="block text-xs font-semibold text-on-surface mb-1 flex items-center justify-between">
                  <span className="flex items-center gap-1.5">
                    <Upload className="w-3.5 h-3.5 text-primary" />
                    <span>Attach New / Additional Receipts</span>
                    {isReceiptRequired ? (
                      <span className="text-[10px] px-2 py-0.5 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400 font-semibold border border-amber-500/20 ml-1">
                        * Required
                      </span>
                    ) : (
                      <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-medium border border-emerald-500/20 ml-1">
                        Optional
                      </span>
                    )}
                  </span>
                  {attachedMediaList.length > 0 && (
                    <span className="text-[10px] px-2 py-0.5 rounded bg-primary/10 text-primary font-semibold border border-primary/20">
                      {attachedMediaList.length} new file(s) added
                    </span>
                  )}
                </label>

                {isReceiptRequired && existingReceipts.length === 0 && attachedMediaList.length === 0 && (
                  <div className="p-2.5 rounded bg-amber-500/10 border border-amber-500/25 text-amber-700 dark:text-amber-300 text-xs flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0 text-amber-600 dark:text-amber-400" />
                    <span>Receipt attachment is mandatory for category <strong>&quot;{selectedExpenseTypeObj?.expense_name || 'selected category'}&quot;</strong>. Please attach at least one receipt file below.</span>
                  </div>
                )}

                <div
                  onClick={() => document.getElementById('edit-expense-receipt-input')?.click()}
                  className={`border-2 border-dashed rounded p-4 text-center cursor-pointer transition-all group ${isReceiptRequired && existingReceipts.length === 0 && attachedMediaList.length === 0
                    ? 'border-amber-500/50 bg-amber-500/5 hover:border-primary hover:bg-primary/5'
                    : 'border-outline-variant hover:border-primary hover:bg-primary/5 bg-surface-container-low/70'
                    }`}
                >
                  <input
                    id="edit-expense-receipt-input"
                    type="file"
                    multiple
                    accept="image/*,application/pdf,video/*"
                    className="hidden"
                    onChange={handleFilePicked}
                  />
                  <div className="flex flex-col items-center gap-1 text-on-surface-variant">
                    <Upload className="w-5 h-5 text-primary group-hover:scale-110 transition-transform" />
                    <p className="text-xs font-medium text-on-surface">Click to add receipts (Images, PDFs, Videos)</p>
                    <p className="text-[10px] text-on-surface-variant">
                      {isReceiptRequired
                        ? (existingReceipts.length > 0
                          ? `Receipt is mandatory for this category (Currently attached: ${existingReceipts.length})`
                          : 'Receipt files are mandatory for this category')
                        : 'Receipt files are optional for this category'}
                    </p>
                  </div>
                </div>

                {/* Newly Picked Media Preview Badges */}
                {attachedMediaList.length > 0 && (
                  <div className="space-y-2 max-h-36 overflow-y-auto scrollbar-thin">
                    {attachedMediaList.map((item) => (
                      <div key={item.id} className="flex items-center justify-between p-2 rounded bg-surface-container-high border border-outline-variant/80 text-xs shadow-2xs">
                        <div className="flex items-center gap-2 min-w-0">
                          {item.file.type.startsWith('image/') ? (
                            <div className="w-8 h-8 rounded bg-black/80 border border-outline-variant/60 overflow-hidden flex items-center justify-center shrink-0">
                              <img
                                src={item.previewUrl}
                                alt={item.file.name}
                                style={{ transform: `rotate(${item.rotation}deg)` }}
                                className="w-full h-full object-contain"
                              />
                            </div>
                          ) : (
                            <div className="w-8 h-8 rounded bg-primary/10 border border-primary/20 flex items-center justify-center shrink-0">
                              <Paperclip className="w-3.5 h-3.5 text-primary" />
                            </div>
                          )}
                          <div className="min-w-0">
                            <p className="font-semibold text-on-surface truncate text-xs">{item.file.name}</p>
                            <p className="text-[10px] text-on-surface-variant">
                              {(item.file.size / 1024).toFixed(1)} KB {item.rotation ? `• Rotated ${item.rotation}°` : ''}
                            </p>
                          </div>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setPendingUploadQueue([item])}
                            className="px-2 py-1 rounded border border-outline-variant text-[11px] font-medium text-on-surface hover:text-primary hover:border-primary hover:bg-primary/5 transition-colors cursor-pointer"
                            title="Rotate / Review file"
                          >
                            Rotate
                          </button>
                          <button
                            type="button"
                            onClick={() => handleRemoveAttachedMedia(item.id)}
                            className="p-1 rounded text-on-surface-variant hover:text-rose-500 hover:bg-rose-500/10 transition-colors cursor-pointer"
                            title="Remove file"
                          >
                            <X className="w-4 h-4" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Modal Actions */}
              <div className="flex items-center justify-between gap-3 pt-3 border-t border-outline-variant/80">
                <div>
                  {!editingExpense.is_claimed && (
                    <button
                      type="button"
                      onClick={handleDeleteExpense}
                      disabled={Boolean(updatingExpenseId) || deletingExpenseId !== null || submitting}
                      className="px-3.5 py-2 text-xs font-bold text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 border border-rose-500/30 rounded transition-all flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                    >
                      {deletingExpenseId !== null ? (
                        <>
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          <span>Deleting...</span>
                        </>
                      ) : (
                        <>
                          <Trash2 className="w-3.5 h-3.5" />
                          <span>Delete Expense</span>
                        </>
                      )}
                    </button>
                  )}
                </div>

                <div className="flex items-center gap-2.5">
                  <button
                    type="button"
                    onClick={() => { resetForm(); setEditingExpense(null); }}
                    className="px-4 py-2 border border-outline-variant rounded text-xs font-semibold text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={Boolean(updatingExpenseId) || deletingExpenseId !== null || submitting}
                    className="px-5 py-2.5 bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold rounded shadow-md transition-all flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  >
                    {Boolean(updatingExpenseId) || submitting ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        <span>Updating Expense...</span>
                      </>
                    ) : (
                      <>
                        <RotateCcw className="w-3.5 h-3.5" />
                        <span>Save & Resubmit</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* LIGHTBOX MEDIA PREVIEW MODAL */}
      {mediaPreviewState && (
        <MediaPreviewModal
          items={mediaPreviewState.items}
          previewIndex={mediaPreviewState.index}
          onClose={() => setMediaPreviewState(null)}
          token={token}
        />
      )}

      {/* VENDOR PICKER: required before moving an expense to Credit Bills */}
      {vendorPrompt && (
        <VendorSelectModal
          API_URL={API_URL}
          token={token}
          title={vendorPrompt.title}
          description={vendorPrompt.description}
          confirmLabel={vendorPrompt.confirmLabel}
          initialVendorId={vendorPrompt.initialVendorId}
          onCancel={() => closeVendorPrompt(null)}
          onConfirm={vendor => closeVendorPrompt(vendor)}
        />
      )}

      {/* Why a double-clicked cell isn't editable */}
      {inlineBlockedHint && (
        <div
          role="status"
          className="fixed z-90 pointer-events-none max-w-72 px-2.5 py-1.5 rounded bg-inverse-surface text-inverse-on-surface text-[11px] font-medium shadow-lg flex items-center gap-1.5"
          style={{
            left: Math.min(inlineBlockedHint.x + 12, window.innerWidth - 300),
            top: Math.max(8, inlineBlockedHint.y - 40),
          }}
        >
          <AlertCircle className="w-3.5 h-3.5 shrink-0 text-amber-400" />
          <span>{inlineBlockedHint.text}</span>
        </div>
      )}

      {/* INLINE EDIT REFERENCE POPUP: expense details on the side opposite the double-click */}
      {inlineEdit && (() => {
        const exp = inlineEdit.exp;
        const wObj = exp.worker_detail || (typeof exp.worker === 'object' ? exp.worker : null);
        const wName = wObj?.full_name || wObj?.username || (exp.worker ? `Worker ${exp.worker}` : 'N/A');
        const tRaw = exp.ticket_details || exp.ticket;
        const tNo = typeof tRaw === 'object' && tRaw ? (tRaw.work_order_no || `${tRaw.ticket_id || tRaw.id}`) : (tRaw ? `${tRaw}` : 'No Ticket');
        const tTitle = typeof tRaw === 'object' && tRaw ? (tRaw.title || '') : '';
        const store = typeof exp.responsible_store === 'object' && exp.responsible_store ? exp.responsible_store.store_name : (exp.store_detail?.store_name || 'General');
        const cat = exp.expense_type_detail?.expense_name || (typeof exp.expense_type === 'object' ? exp.expense_type?.expense_name : '-');
        const popupMedia: any[] = [
          ...(exp.receipts || []),
          ...(exp.receipt && !exp.receipts?.some((r: any) => r.media_id === exp.receipt?.media_id) ? [exp.receipt] : []),
        ];
        const receiptsCount = popupMedia.length;
        const rows: [string, string][] = [
          ['Status', inlineEdit.statusText],
          ['Category', cat],
          ['Worker', `${wName}${wObj?.employee_no ? ` (${wObj.employee_no})` : ''}`],
          ['Ticket', tTitle ? `${tNo} — ${tTitle}` : tNo],
          ['Store', store],
          ['Date', formatToDdMmYyyy(exp.expense_date) || 'N/A'],
          ['Amount', `KD ${parseFloat(exp.amount || '0').toFixed(3)}`],
          ...(exp.is_credit ? [['Credit Bill', exp.vendor_detail?.vendor_name ? `Vendor: ${exp.vendor_detail.vendor_name}` : 'Yes'] as [string, string]] : []),
          ...(exp.claim ? [['Bundle', `#${typeof exp.claim === 'object' ? exp.claim.claim_id : exp.claim}${inlineEdit.field === 'amount' ? ' (an amount change sends it back to Draft)' : ''}`] as [string, string]] : []),
        ];
        const remarkText = getCleanRemarks(exp.remarks);

        // Images & videos share the free space in a grid sized to fit without scrolling;
        // audio and other files go in a compact strip underneath.
        const visualMedia = popupMedia
          .map((m: any, idx: number) => ({ m, idx }))
          .filter(({ m }) => isImage(m.file_name) || isVideo(m.file_name));
        const otherMedia = popupMedia
          .map((m: any, idx: number) => ({ m, idx }))
          .filter(({ m }) => !isImage(m.file_name) && !isVideo(m.file_name));
        const n = visualMedia.length;
        const gridCols = n <= 1 ? 1 : n <= 4 ? 2 : 3;
        const gridRows = Math.max(1, Math.ceil(n / gridCols));

        // Desktop: the empty half opposite the click, full height. Small screens: a half-height sheet.
        const posCls = [
          'left-2 right-2',
          inlineEdit.vSide === 'top' ? 'top-2 bottom-[calc(50vh+4px)]' : 'top-[calc(50vh+4px)] bottom-2',
          'md:top-4 md:bottom-4',
          inlineEdit.side === 'left' ? 'md:left-4 md:right-[calc(50vw+16px)]' : 'md:right-4 md:left-[calc(50vw+16px)]',
        ].join(' ');
        // A user-chosen size replaces the default half-screen extent on the panel's inner edge
        const sizeStyle: React.CSSProperties = {};
        if (isDesktopViewport && refPanelSize.width) {
          const w = Math.min(refPanelSize.width, window.innerWidth - 32);
          Object.assign(sizeStyle, inlineEdit.side === 'left' ? { right: 'auto', width: w } : { left: 'auto', width: w });
        } else if (!isDesktopViewport && refPanelSize.height) {
          const h = Math.min(refPanelSize.height, window.innerHeight - 16);
          Object.assign(sizeStyle, inlineEdit.vSide === 'top' ? { bottom: 'auto', height: h } : { top: 'auto', height: h });
        }
        const handleCls = isDesktopViewport
          ? `top-0 bottom-0 w-2 cursor-col-resize ${inlineEdit.side === 'left' ? 'right-0' : 'left-0'}`
          : `left-0 right-0 h-3 cursor-row-resize ${inlineEdit.vSide === 'top' ? 'bottom-0' : 'top-0'}`;
        return (
          <div
            data-inline-edit-zone
            className={`fixed z-80 ${posCls} flex flex-col overflow-hidden rounded-lg border border-outline-variant bg-surface dark:bg-dark-surface shadow-2xl`}
            style={sizeStyle}
            onClick={ev => ev.stopPropagation()}
          >
            {/* Resize handle on the inner edge (drag to resize, double-click to reset) */}
            <div
              role="separator"
              aria-orientation={isDesktopViewport ? 'vertical' : 'horizontal'}
              title="Drag to resize · Double-click to reset"
              onPointerDown={ev => startRefPanelResize(ev, inlineEdit.side, inlineEdit.vSide)}
              onDoubleClick={ev => {
                ev.stopPropagation();
                setRefPanelSize(prev => (isDesktopViewport ? { ...prev, width: null } : { ...prev, height: null }));
              }}
              className={`absolute z-10 touch-none group flex items-center justify-center hover:bg-primary/15 active:bg-primary/25 transition-colors ${handleCls}`}
            >
              <span className={`rounded-full bg-outline-variant group-hover:bg-primary ${isDesktopViewport ? 'w-1 h-10' : 'h-1 w-10'}`} />
            </div>
            <div className="shrink-0 flex items-center justify-between px-3 py-2 border-b border-outline-variant bg-surface-container-low">
              <div className="flex items-center gap-2 min-w-0">
                <Receipt className="w-4 h-4 text-primary shrink-0" />
                <span className="text-xs font-bold text-on-surface truncate">Expense {exp.expense_id}</span>
                {/* <span className="text-[10px] px-1.5 py-0.5 rounded bg-primary/10 text-primary font-semibold shrink-0">
                  Editing: {INLINE_EDIT_LABELS[inlineEdit.field]}
                </span> */}
              </div>
              <button type="button" onClick={closeInlineEdit} className="p-1 rounded text-on-surface-variant hover:bg-surface-container-high cursor-pointer" title="Close (Esc)">
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            {/* Compact details strip */}
            <div className="shrink-0 px-3 py-2 border-b border-outline-variant/60 text-[11px]">
              <dl className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-x-3 gap-y-1">
                {rows.map(([label, val]) => (
                  <div key={label} className="min-w-0">
                    <dt className="text-[10px] uppercase tracking-wide text-on-surface-variant font-semibold leading-tight">{label}</dt>
                    <dd className="text-on-surface font-medium truncate" title={val}>{val}</dd>
                  </div>
                ))}
              </dl>
              <div className="mt-1.5 min-w-0">
                <span className="text-[10px] uppercase tracking-wide text-on-surface-variant font-semibold">Remarks </span>
                <span className="text-on-surface line-clamp-2 whitespace-pre-wrap break-words" title={remarkText || undefined}>{remarkText || '-'}</span>
              </div>
              {exp.approved && (
                <div className="mt-1 text-[10px] text-amber-700 dark:text-amber-400">
                  Approved expense: saving a change may send it back for approval.
                </div>
              )}
            </div>

            {/* Expense bill: fills all remaining space, every item fitted, no scrolling */}
            <div className="flex-1 min-h-0 flex flex-col gap-2 p-2">
              <div className="shrink-0 text-[11px] text-on-surface-variant font-semibold flex items-center gap-1 px-1">
                <Paperclip className="w-3 h-3" /> Expense Bill {receiptsCount > 0 ? `(${receiptsCount})` : ''}
                {n > 0 && <span className="font-normal text-on-surface-variant/70 ml-auto">Click an image to enlarge</span>}
              </div>
              {receiptsCount === 0 ? (
                <div className="flex-1 min-h-0 flex items-center justify-center rounded border border-dashed border-outline-variant text-[11px] text-on-surface-variant/60 italic">
                  No bill attached
                </div>
              ) : n > 0 ? (
                <div
                  className="flex-1 min-h-0 grid gap-2"
                  style={{
                    gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))`,
                    gridTemplateRows: `repeat(${gridRows}, minmax(0, 1fr))`,
                  }}
                >
                  {visualMedia.map(({ m, idx }) => {
                    const url = getMediaUrl(m.file_url);
                    const name = m.file_name || `File ${idx + 1}`;
                    if (isVideo(m.file_name)) {
                      return (
                        <div key={m.media_id || idx} className="relative min-h-0 rounded border border-outline-variant bg-black overflow-hidden">
                          <video src={url} controls className="absolute inset-0 w-full h-full object-contain" />
                        </div>
                      );
                    }
                    const rot = ((Number(m.rotation || 0) % 360) + 360) % 360;
                    const sideways = rot === 90 || rot === 270;
                    return (
                      <button
                        key={m.media_id || idx}
                        type="button"
                        onClick={() => setMediaPreviewState({ items: popupMedia, index: idx })}
                        // Size container so a rotated image can swap width/height and still fit (cqw / cqh units)
                        className="relative min-h-0 rounded border border-outline-variant bg-surface-container-low overflow-hidden cursor-zoom-in hover:border-primary transition-colors @container-size"
                        title={`Open ${name}`}
                      >
                        <img
                          src={url}
                          alt={name}
                          className="absolute object-contain"
                          style={sideways ? {
                            top: '50%', left: '50%', width: '100cqh', height: '100cqw',
                            transform: `translate(-50%, -50%) rotate(${rot}deg)`,
                          } : {
                            inset: 0, width: '100%', height: '100%',
                            transform: rot ? `rotate(${rot}deg)` : undefined,
                          }}
                        />
                      </button>
                    );
                  })}
                </div>
              ) : null}
              {otherMedia.length > 0 && (
                <div className={`flex flex-wrap gap-1.5 ${n === 0 ? 'flex-1 min-h-0 content-start' : 'shrink-0'}`}>
                  {otherMedia.map(({ m, idx }) => {
                    const url = getMediaUrl(m.file_url);
                    const name = m.file_name || `File ${idx + 1}`;
                    if (isAudio(m.file_name)) {
                      return <audio key={m.media_id || idx} src={url} controls className="h-8 max-w-full" />;
                    }
                    return (
                      <button
                        key={m.media_id || idx}
                        type="button"
                        onClick={() => setMediaPreviewState({ items: popupMedia, index: idx })}
                        className="max-w-full flex items-center gap-1.5 px-2 py-1 rounded border border-outline-variant hover:border-primary bg-surface-container-low text-[11px] text-on-surface cursor-pointer"
                        title={`Open ${name}`}
                      >
                        <FileText className="w-3.5 h-3.5 text-primary shrink-0" />
                        <span className="truncate">{name}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        );
      })()}
    </div>
  );
};
