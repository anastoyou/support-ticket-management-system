export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

export interface MediaFileItem {
  media_id: number;
  file_name: string;
  file_url: string;
  uploaded_date?: string;
}

export interface ExpenseItem {
  expense_id: number;
  amount: string;
  expense_date: string;
  remarks?: string;
  /** Only sent to users with finance.can_see_ai_generated_remarks. */
  is_ai_remark?: boolean;
  ref_remark?: string | null;
  ai_remark_at?: string | null;
  is_claimed: boolean;
  is_draft?: boolean;
  worker: any;
  worker_detail?: { id: number; username: string; full_name?: string; employee_no?: string; profile_image?: string | null; sub_departments?: SubDepartmentDetailItem[] };
  added_by?: any;
  added_by_detail?: { id: number; username: string; full_name?: string; employee_no?: string; role?: string; profile_image?: string | null };
  ticket?: number;
  ticket_details?: {
    ticket_id: number;
    work_order_no: string;
    title: string;
    store_id?: string;
    store_name?: string;
    store_type?: string;
    sub_department_id?: number;
    sub_department_name?: string;
    department_name?: string;
    status?: string;
    status_name?: string;
    status_short_code?: string;
  };
  sub_department_id?: number;
  sub_department_name?: string;
  expense_type?: { expense_id: number; expense_name: string; approve_required?: boolean; default_fill?: boolean; default_fill_template?: string };
  expense_type_detail?: { expense_name: string; approve_required?: boolean; default_fill?: boolean; default_fill_template?: string };
  receipts?: MediaFileItem[];
  receipt?: MediaFileItem;
  responsible_store?: { store_id: string; store_name: string; type?: string; store_type?: string };
  store_type?: string;
  approved?: boolean;
  status_display?: string;
  claim?: any;
  is_paid?: boolean;
  paid_at?: string;
  paid_by?: any;
  is_credit?: boolean;
  /** Vendor the Credit Bill is owed to (required when is_credit). */
  vendor?: number | null;
  vendor_detail?: { vendor_id: number; vendor_name: string; phone?: string } | null;
  // Ledger the expense is in, directly or through its claim bundle
  ledger_detail?: { ledger_id: number; status?: string; ledger_group_id?: number | null; group_name?: string | null } | null;
  credit_assigned_to?: any;
  credit_assigned_to_detail?: {
    id: number;
    user_id?: number;
    username: string;
    full_name?: string;
    employee_no?: string;
    role?: string;
    profile_image?: string | null;
    phone?: string | null;
    whatsapp_number?: string | null;
  } | null;
  credit_marked_by?: any;
  credit_marked_by_detail?: {
    id: number;
    username: string;
    full_name?: string;
    role?: string;
  } | null;
  credit_marked_at?: string | null;
  effective_payee_detail?: {
    id: number;
    user_id?: number;
    username: string;
    full_name?: string;
    employee_no?: string;
    role?: string;
    profile_image?: string | null;
  } | null;
}

export interface ApprovalStepInfo {
  step_id: number;
  step_order: number;
  step_name: string;
  assigned_role_name: string;
  assigned_users_ids?: number[];
  assigned_users_names?: string[];
  assigned_users_usernames?: string[];
  is_final_step?: boolean;
}

export interface TargetExpenseItem {
  expense_id: number;
  amount: string;
  expense_date?: string;
  expense_type_name?: string;
  remarks?: string;
  worker?: string;
  store_name?: string;
  ticket?: {
    ticket_id: number;
    work_order_no: string;
    title: string;
  };
  receipts?: MediaFileItem[];
}

export interface TargetSummaryItem {
  type: 'Bundle' | 'Ledger' | 'Expense';
  id: number;
  label: string;
  worker?: string;
  amount?: string;
  store_name?: string;
  expense_date?: string;
  expense_type_name?: string;
  remarks?: string;
  period_from?: string;
  period_to?: string;
  ticket?: {
    ticket_id: number;
    work_order_no: string;
    title: string;
  };
  tickets?: Array<{
    ticket_id: number;
    work_order_no: string;
    title: string;
  }>;
  receipts?: MediaFileItem[];
  ticket_attachments?: MediaFileItem[];
  expenses?: TargetExpenseItem[];
  bundles?: any[];
}

export interface ApprovalHistoryItem {
  instance_id: number;
  step_id?: number;
  step_order?: number;
  step_name: string;
  assigned_role_name?: string;
  action_by_username?: string;
  action_by_full_name?: string;
  status: 'Pending' | 'Approved' | 'Rejected' | 'Rework';
  comments?: string;
  actioned_at?: string;
  created_at?: string;
}

export interface ApprovalInstanceItem {
  instance_id: number;
  step_name: string;
  step_order?: number;
  assigned_role_name: string;
  assigned_users_ids?: number[];
  assigned_users_names?: string[];
  assigned_users_usernames?: string[];
  claim?: number;
  ledger?: number;
  expense?: number;
  action_by_username?: string;
  action_by_full_name?: string;
  status: 'Pending' | 'Approved' | 'Rejected' | 'Rework';
  comments?: string;
  created_at: string;
  actioned_at?: string;
  can_action?: boolean;
  claim_id?: number;
  ledger_id?: number;
  expense_id?: number;
  workflow_entity_type?: string;
  workflow_steps?: ApprovalStepInfo[];
  approval_history?: ApprovalHistoryItem[];
  target_summary?: TargetSummaryItem;
}

export interface SubDepartmentDetailItem {
  sub_department_id: number;
  sub_department_name: string;
  department?: number;
  department_name?: string;
}

export interface LedgerBatchItem {
  batch_id?: number;
  ledger_batch_id?: number;
  id?: number;
  batch_name: string;
  description?: string;
  sub_departments?: number[];
  sub_departments_detail?: SubDepartmentDetailItem[];
  active?: boolean;
  created_at?: string;
}

export interface StoreBriefItem {
  store_id: string;
  store_name: string;
  type?: string | null;
  store_type?: string | null;
  area_name?: string | null;
  address?: string | null;
  phone?: string | null;
  whatsapp_number?: string | null;
}

export interface PaymentSettingsItem {
  settings_id: number;
  default_collection_store: string | null;
  default_collection_store_detail?: StoreBriefItem | null;
  otp_expiry_minutes: number;
  otp_length: number;
  max_otp_attempts: number;
  worker_poll_interval_seconds: number;
  require_otp_for_single_payment: boolean;
  auto_generate_receipt: boolean;
  require_signatures_for_auto_receipt: boolean;
  enable_manual_receipt_upload: boolean;
  cash_officer_visibility_mode: 'SHOW_DISABLED' | 'ONLY_ASSIGNED';
  strict_cash_officer_assignment: boolean;
  allow_main_cash_office_override?: boolean;
  allow_self_signature_setup: boolean;
  enable_print_all_unsigned_slips?: boolean;
  enable_download_all_signed_slips?: boolean;
  updated_at?: string;
}

export interface BundleTransferLogItem {
  transfer_id: number;
  claim: number;
  from_cash_office?: string | null;
  from_cash_office_detail?: StoreBriefItem | null;
  from_cash_officer?: number | null;
  from_cash_officer_detail?: { id: number; username: string; full_name?: string } | null;
  to_cash_office?: string | null;
  to_cash_office_detail?: StoreBriefItem | null;
  to_cash_officer?: number | null;
  to_cash_officer_detail?: { id: number; username: string; full_name?: string } | null;
  transferred_by?: number | null;
  transferred_by_detail?: { id: number; username: string; full_name?: string } | null;
  reason?: string | null;
  transferred_at?: string | null;
}

export interface ActiveOtpStatus {
  has_active_otp: boolean;
  otp_id?: number;
  otp_code?: string;
  expires_at?: string;
  remaining_seconds?: number;
  cash_office?: StoreBriefItem | null;
  cash_officer_id?: number | null;
  cash_officer_name?: string | null;
  collector_id?: number | null;
  collector_name?: string | null;
  is_alternate_collector?: boolean;
  failed_attempts?: number;
  created_at?: string | null;
}

export interface EligibleCollectorOption {
  user_id: number;
  id: number;
  username: string;
  full_name: string;
  employee_no?: string;
  role?: string;
  department_names?: string[];
  has_signature?: boolean;
  signature_verified?: boolean;
  signature_status?: 'verified' | 'pending_verification' | 'missing';
}

export interface CashOfficerOption {
  user_id: number;
  id: number;
  username: string;
  full_name: string;
  employee_no?: string;
  role?: string;
  has_signature?: boolean;
  signature_verified?: boolean;
  signature_status?: 'verified' | 'pending_verification' | 'missing';
  accessible_stores: StoreBriefItem[];
}

export interface WorkerWaitingBundle {
  claim_id: number;
  is_credit_bundle?: boolean;
  status: string;
  status_label: string;
  total_claimed_amount: string;
  claim_date?: string | null;
  period_from?: string | null;
  period_to?: string | null;
  remarks?: string | null;
  ticket_work_order_no?: string | null;
  ticket_store_name?: string | null;
  collecting_point?: StoreBriefItem | null;
  assigned_cash_officer?: {
    id: number;
    username: string;
    full_name?: string;
    role?: string;
    phone?: string | null;
    whatsapp_number?: string | null;
  } | null;
  cash_officer_name?: string | null;
  cash_officer_phone?: string | null;
  cash_officer_whatsapp?: string | null;
  expenses_count?: number;
  is_alternate_collector?: boolean;
  original_worker_name?: string | null;
  original_worker_employee_no?: string | null;
  active_otp?: {
    otp_id: number;
    otp_code: string;
    expires_at: string;
    remaining_seconds: number;
    created_at?: string | null;
    cash_office?: StoreBriefItem | null;
    cash_officer_name?: string | null;
    is_alternate_collector?: boolean;
    original_worker_name?: string | null;
  } | null;
  transfer_history?: BundleTransferLogItem[];
}

export interface WorkerPaidHistoryItem {
  claim_id: number;
  is_credit_bundle?: boolean;
  payment_id?: number | null;
  status: string;
  total_claimed_amount: string;
  amount_paid: string;
  paid_at?: string | null;
  paid_by_name?: string | null;
  original_worker_name?: string | null;
  original_worker_employee_no?: string | null;
  collected_by_name?: string | null;
  collected_by_employee_no?: string | null;
  is_collected_by_other?: boolean;
  is_collected_for_other?: boolean;
  cash_office?: StoreBriefItem | null;
  payment_method?: string;
  receipt_image?: string | null;
  otp_verified?: boolean;
  remarks?: string | null;
  ticket_work_order_no?: string | null;
  claim_date?: string | null;
  expenses_count?: number;
}

export interface WorkerPaymentsPayload {
  server_time: string;
  settings: Partial<PaymentSettingsItem>;
  worker: {
    user_id: number;
    full_name: string;
    employee_no?: string;
    has_signature: boolean;
    signature?: string | null;
    signature_verified?: boolean;
    signature_status?: 'verified' | 'pending_verification' | 'missing';
    signature_verified_at?: string | null;
    preferred_collection_store_detail?: StoreBriefItem | null;
    secondary_collection_store_detail?: StoreBriefItem | null;
    effective_collection_store_detail?: StoreBriefItem | null;
    collectable_cash_offices?: StoreBriefItem[];
  };
  waiting_bundles: WorkerWaitingBundle[];
  paid_history: WorkerPaidHistoryItem[];
}

export interface WorkerClaimItem {
  claim_id: number;
  is_credit_bundle?: boolean;
  ledger_id?: number;
  worker?: number;
  worker_detail?: {
    id: number;
    username: string;
    full_name?: string;
    employee_no?: string;
    profile_image?: string | null;
    signature?: string | null;
    has_signature?: boolean;
    signature_verified?: boolean;
    signature_status?: 'verified' | 'pending_verification' | 'missing';
    preferred_collection_store?: string | null;
    preferred_collection_store_detail?: StoreBriefItem | null;
    secondary_collection_store?: string | null;
    secondary_collection_store_detail?: StoreBriefItem | null;
    effective_collection_store_detail?: StoreBriefItem | null;
    sub_departments?: SubDepartmentDetailItem[];
  };
  ticket_details?: {
    ticket_id: number;
    work_order_no: string;
    title: string;
    store_name?: string;
    sub_department_id?: number;
    sub_department_name?: string;
    department_name?: string;
    status?: string;
    status_name?: string;
    status_short_code?: string;
  };
  total_claimed_amount: string;
  status: 'Draft' | 'Submitted' | 'In Review' | 'Approved' | 'Rejected' | 'Rework' | 'Paid';
  claim_date: string;
  period_from?: string;
  period_to?: string;
  reject_reason?: string;
  remarks?: string;
  expenses?: ExpenseItem[];
  approval_history?: ApprovalInstanceItem[];
  approval_instances?: ApprovalInstanceItem[];
  ledger_batches?: Array<{ batchId?: number; batchName: string; count: number; amount: number }>;
  payment_receipt_image?: string | null;
  assigned_cash_office?: string | null;
  assigned_cash_office_detail?: StoreBriefItem | null;
  assigned_cash_officer?: number | null;
  assigned_cash_officer_detail?: { id: number; username: string; full_name?: string; has_signature?: boolean } | null;
  cash_office_assignment_mode?: 'auto_selected' | 'manual_transfer' | 'main_cash_office_only';
  cash_office_assignment_label?: string;
  last_transferred_at?: string | null;
  last_transferred_by_detail?: { id: number; username: string; full_name?: string } | null;
  transfer_history?: BundleTransferLogItem[];
  active_otp_status?: ActiveOtpStatus;
  collected_by_detail?: {
    id: number;
    username: string;
    full_name?: string;
    employee_no?: string;
  } | null;
  can_current_user_pay?: boolean;
  payment_access_reason?: string | null;
  can_current_user_transfer?: boolean;
  transfer_access_reason?: string | null;
  ledger_details?: {
    ledger_id: number;
    ledger_group_id?: number;
    group_name: string;
    status: string;
    is_completed?: boolean;
    created_at?: string;
  } | null;
  paid_at?: string;
  paid_by_detail?: { id: number; username: string; full_name?: string } | null;
  paid_cash_office_detail?: StoreBriefItem | null;
}

export interface LedgerGroupItem {
  ledger_group_id: number;
  group_name: string;
  total_amount: string;
  created_at: string;
  is_completed?: boolean;
  completed_at?: string;
  completed_by?: number;
  completed_by_detail?: { id: number; username: string; full_name?: string };
  is_paid?: boolean;
  paid_at?: string;
  paid_by?: number;
  paid_by_detail?: { id: number; username: string; full_name?: string };
  payment_method?: string;
  payment_reference?: string;
  payment_remarks?: string;
  recipient_name?: string;
  ledgers_count?: number;
  status?: string;
}

export interface StoreDetailItem {
  store_id: string;
  store_name: string;
  short_code?: string;
  type?: string;
  area?: { area_id: number; area_name: string };
  address?: string;
}

export interface LedgerItem {
  ledger_id: number;
  ledger_group?: number;
  ledger_group_id?: number;
  ledger_group_detail?: LedgerGroupItem;
  ledger_batch?: number;
  ledger_batch_detail?: LedgerBatchItem;
  store_detail?: StoreDetailItem;
  created_by_detail?: { username: string; full_name?: string };
  total_amount: string;
  status: 'Draft' | 'Submitted' | 'In Review' | 'Approved' | 'Rejected' | 'Rework' | 'Paid';
  created_at: string;
  bundles: WorkerClaimItem[];
  expenses?: ExpenseItem[];
  payment_receipt_image?: string | null;
  paid_at?: string;
  paid_by_detail?: { id: number; username: string; full_name?: string } | null;
  remarks?: string;
}

export interface AuditEventItem {
  event_id: number;
  entity_name: string;
  entity_id: string;
  action: string;
  actor_username?: string;
  actor_full_name?: string | null;
  actor_role?: string | null;
  step_names?: { step_id?: string; next_step_id?: string };
  timestamp: string;
  payload?: any;
  ip_address?: string | null;
}

export interface PaymentItem {
  payment_id: number;
  amount_paid: string;
  payment_method: string;
  transaction_reference?: string;
  claim?: number;
  ledger?: number;
  cash_office?: string | null;
  cash_office_detail?: StoreBriefItem | null;
  verified_otp?: number | null;
  paid_by_username?: string;
  paid_by_detail?: { id: number; username: string; full_name?: string } | null;
  collected_by_detail?: { id: number; username: string; full_name?: string } | null;
  expense?: number | null;
  paid_at: string;
  recipient_name?: string;
  receipt_image?: string | null;
  remarks?: string;
}

export const getUserId = (userObj: any): number | null => {
  if (!userObj) return null;
  if (typeof userObj === 'number') return userObj;
  if (typeof userObj === 'string') {
    const parsed = parseInt(userObj, 10);
    return isNaN(parsed) ? null : parsed;
  }
  if (typeof userObj === 'object') {
    const val = userObj.user_id ?? userObj.id ?? userObj.pk;
    if (val !== undefined && val !== null) {
      const parsed = parseInt(val, 10);
      return isNaN(parsed) ? null : parsed;
    }
  }
  return null;
};

export const formatDateDMY = (dateStr?: string | null): string => {
  if (!dateStr) return '';
  const str = String(dateStr).trim();
  if (!str) return '';

  const dateOnly = str.split('T')[0].split(' ')[0];
  const parts = dateOnly.split('-');
  if (parts.length === 3 && parts[0].length === 4) {
    const year = parts[0];
    const month = parts[1].padStart(2, '0');
    const day = parts[2].padStart(2, '0');
    return `${day}-${month}-${year}`;
  }

  if (/^\d{2}[-/]\d{2}[-/]\d{4}$/.test(dateOnly)) {
    return dateOnly.replace(/\//g, '-');
  }

  const d = new Date(str);
  if (!isNaN(d.getTime())) {
    const day = String(d.getDate()).padStart(2, '0');
    const month = String(d.getMonth() + 1).padStart(2, '0');
    const year = d.getFullYear();
    return `${day}-${month}-${year}`;
  }

  return str;
};

/**
 * The official Ledger Batch name for an expense (matched by its ticket's sub-department),
 * falling back to the sub-department name. Shared by the Worker-wise Bundle report and
 * the bundle expense list so both group and order expenses the same way.
 */
export const resolveExpenseBatchName = (exp: any, batches: any[] | null | undefined, ticketDetails?: any): string => {
  const tDetails = ticketDetails || exp?.ticket_details || (typeof exp?.ticket === 'object' ? exp.ticket : null) || {};
  const subDeptId = exp?.sub_department_id || tDetails.sub_department_id || tDetails.sub_department;
  const subDeptName = exp?.sub_department_name || tDetails.sub_department_name || tDetails.department_name;

  if (batches && batches.length > 0) {
    if (subDeptId != null) {
      const numId = Number(subDeptId);
      const matched = batches.find(b =>
        (Array.isArray(b.sub_departments) && b.sub_departments.some((sid: any) => Number(sid) === numId)) ||
        (Array.isArray(b.sub_departments_detail) && b.sub_departments_detail.some((sd: any) => Number(sd.sub_department_id) === numId))
      );
      if (matched?.batch_name) return matched.batch_name;
    }
    if (subDeptName) {
      const lowerName = String(subDeptName).toLowerCase().trim();
      const matched = batches.find(b =>
        (Array.isArray(b.sub_departments_detail) && b.sub_departments_detail.some((sd: any) => String(sd.sub_department_name || '').toLowerCase().trim() === lowerName)) ||
        String(b.batch_name || '').toLowerCase().trim() === lowerName
      );
      if (matched?.batch_name) return matched.batch_name;
    }
  }

  return subDeptName || 'General Maintenance';
};

/** Store name as the Worker-wise Bundle report shows it. */
export const expenseReportStoreName = (exp: any): string => {
  const tDetails = exp?.ticket_details || (typeof exp?.ticket === 'object' ? exp.ticket : null) || {};
  return exp?.responsible_store?.store_name || tDetails.store_name || 'N/A';
};

/**
 * Worker-wise Bundle report order: ledger batch (A-Z), then store (natural: "Store 2" < "Store 10"),
 * then date (oldest first), then ticket no.
 */
export const compareExpensesReportOrder = (a: any, b: any, batches: any[] | null | undefined): number => {
  const batchCompare = resolveExpenseBatchName(a, batches).localeCompare(resolveExpenseBatchName(b, batches));
  if (batchCompare !== 0) return batchCompare;
  const locCompare = expenseReportStoreName(a).trim().localeCompare(expenseReportStoreName(b).trim(), undefined, { numeric: true, sensitivity: 'base' });
  if (locCompare !== 0) return locCompare;
  const d1 = String(a?.expense_date || '').split('T')[0];
  const d2 = String(b?.expense_date || '').split('T')[0];
  if (d1 !== d2) return d1.localeCompare(d2);
  const ticketNo = (e: any) => {
    const t = e?.ticket_details || (typeof e?.ticket === 'object' ? e.ticket : null) || {};
    return String(t.work_order_no || (t.ticket_id ? t.ticket_id : (e?.ticket ?? '')));
  };
  return ticketNo(a).localeCompare(ticketNo(b));
};

export const isCashOfficeRoleUser =(user: any): boolean => {
  if (!user || user.is_superuser || user.is_staff) return false;
  const roleName = (
    (typeof user.role === 'string' ? user.role : user.role?.role_name) ||
    user.role_name ||
    ''
  )
    .toLowerCase()
    .trim();
  return roleName === 'cash office' || roleName === 'cash officer' || roleName === 'cashier';
};

export const isOfficeAdminOrAdminUser = (user: any): boolean => {
  if (!user) return false;
  if (user.is_superuser) return true;
  const roleName = (
    (typeof user.role === 'string' ? user.role : user.role?.role_name) ||
    user.role_name ||
    ''
  )
    .toLowerCase()
    .trim();
  return (
    roleName === 'administrator' ||
    roleName === 'admin' ||
    roleName === 'office administrator' ||
    roleName === 'office admin'
  );
};


