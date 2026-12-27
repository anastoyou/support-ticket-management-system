import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import {
  X,
  Banknote,
  Loader2,
  AlertCircle,
  AlertTriangle,
  Package,
  Layers,
  Lock,
  User,
  UserCheck,
  ShieldCheck,
  ZoomIn,
  Calendar,
  Receipt,
  Printer,
  Download,
  Upload,
  Camera,
  CheckCircle2,
  Trash2,
  RotateCcw,
  KeyRound,
  MapPin,
} from 'lucide-react';
import type { RootState } from '../../store';
import Can from '../../hooks/Can';
import { usePermission } from '../../hooks/usePermission';
import { SearchableSelect, type SelectOption } from '../../components/SearchableSelect';
import type {
  ActiveOtpStatus,
  EligibleCollectorOption,
  PaymentItem,
  PaymentSettingsItem,
  WorkerClaimItem,
  LedgerItem,
} from './types';
import { API_URL, formatDateDMY } from './types';
import { getMediaUrl } from '../ticket/TicketsTypesAndComponents';
import { LiveCameraModal } from '@/components/LiveCameraModal';
import { ZoomableLightbox } from '@/components/ZoomableImage';
import {
  buildPaymentSlipDetails,
  downloadPaymentSlipPdf,
  downloadSignedReceiptPdf,
  downloadUploadedReceiptImage,
  printPaymentSlip,
  printSignedReceipt,
} from './PaymentSlip';

interface PaymentModalProps {
  showPaymentModal: PaymentItem | WorkerClaimItem | LedgerItem | null;
  setShowPaymentModal: (item: PaymentItem | WorkerClaimItem | LedgerItem | null) => void;
  paymentRemarks: string;
  setPaymentRemarks: (rem: string) => void;
  paymentRecipient: string;
  setPaymentRecipient: (rec: string) => void;
  handleProcessPayment: (
    receiptFile?: File | null,
    otpCode?: string,
    collectorId?: number | null
  ) => Promise<void>;
  handleUploadSettledReceipt?: (receiptFile: File) => Promise<void>;
  handleDeleteSettledReceipt?: () => Promise<void>;
  handleRevertPayment?: (reason?: string) => Promise<void>;
  submitting: boolean;
  errorMessage?: string | null;
  token?: string | null;
  paymentSettings?: PaymentSettingsItem | null;
  onOtpCreated?: (claimId: number, otpStatus: ActiveOtpStatus, updatedBundle?: WorkerClaimItem | null) => void;
}

const IMAGE_EXT_REGEX = /\.(jpe?g|png|webp|gif|bmp|heic|heif)$/i;

export const PaymentModal: React.FC<PaymentModalProps> = ({
  showPaymentModal,
  setShowPaymentModal,
  paymentRemarks,
  setPaymentRemarks,
  paymentRecipient,
  setPaymentRecipient,
  handleProcessPayment,
  handleUploadSettledReceipt,
  handleDeleteSettledReceipt,
  handleRevertPayment,
  submitting,
  errorMessage,
  token,
  paymentSettings,
  onOtpCreated,
}) => {
  const { user: currentUser } = useSelector((state: RootState) => state.auth);
  const { hasPermission } = usePermission();
  const canSinglePaymentProcess = hasPermission('finance.single_payment_process');
  const canRevertBundlePayment = hasPermission('finance.revert_bundle_payment');
  const isAdmin = useMemo(() => {
    if (!currentUser) return false;
    const roleName = (
      (currentUser?.role as any)?.role_name ||
      (typeof currentUser?.role === 'string' ? currentUser.role : '') ||
      (currentUser as any)?.role_name ||
      ''
    )
      .toLowerCase()
      .trim();
    return Boolean(
      currentUser?.is_superuser ||
      roleName === 'administrator' ||
      roleName === 'admin'
    );
  }, [currentUser]);

  const [showPhotoZoom, setShowPhotoZoom] = useState(false);
  const [imgError, setImgError] = useState(false);
  const [receiptImgLoading, setReceiptImgLoading] = useState(false);

  const [printingSlip, setPrintingSlip] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [downloadingSignedReceipt, setDownloadingSignedReceipt] = useState(false);
  const [printingSignedReceipt, setPrintingSignedReceipt] = useState(false);
  const [signedReceiptError, setSignedReceiptError] = useState<string | null>(null);
  const [slipActionError, setSlipActionError] = useState<string | null>(null);

  const [receiptFile, setReceiptFile] = useState<File | null>(null);
  const [receiptError, setReceiptError] = useState<string | null>(null);
  const [isDraggingFile, setIsDraggingFile] = useState(false);
  const [showReceiptZoom, setShowReceiptZoom] = useState(false);
  const [isCameraModalOpen, setIsCameraModalOpen] = useState(false);
  const [confirmDeleteReceipt, setConfirmDeleteReceipt] = useState(false);
  const [confirmRevertPayment, setConfirmRevertPayment] = useState(false);
  const [revertReason, setRevertReason] = useState('');
  const [revertError, setRevertError] = useState<string | null>(null);

  const [otpCode, setOtpCode] = useState('');
  const [otpStatus, setOtpStatus] = useState<ActiveOtpStatus | null>(null);
  const [creatingOtp, setCreatingOtp] = useState(false);
  const [otpError, setOtpError] = useState<string | null>(null);
  const [otpCountdownSec, setOtpCountdownSec] = useState<number>(0);

  const [useAlternateCollector, setUseAlternateCollector] = useState(false);
  const [selectedCollectorId, setSelectedCollectorId] = useState<string>('');
  const [eligibleCollectors, setEligibleCollectors] = useState<EligibleCollectorOption[]>([]);
  const [loadingCollectors, setLoadingCollectors] = useState(false);
  const lastClaimIdRef = useRef<number | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);

  const receiptPreviewUrl = useMemo(() => {
    if (!receiptFile) return null;
    return URL.createObjectURL(receiptFile);
  }, [receiptFile]);

  useEffect(() => {
    return () => {
      if (receiptPreviewUrl) {
        URL.revokeObjectURL(receiptPreviewUrl);
      }
    };
  }, [receiptPreviewUrl]);

  const rawReceiptCandidate =
    (showPaymentModal as any)?.payment_receipt_image ||
    (showPaymentModal as any)?.receipt_image ||
    '';
  const existingReceiptRaw: string | null =
    typeof rawReceiptCandidate === 'string' && rawReceiptCandidate.trim()
      ? rawReceiptCandidate.trim()
      : null;

  const existingReceiptUrl = existingReceiptRaw ? getMediaUrl(existingReceiptRaw) : null;
  const activeReceiptPreviewUrl = receiptPreviewUrl || existingReceiptUrl;

  useEffect(() => {
    setReceiptImgLoading(Boolean(activeReceiptPreviewUrl));
  }, [activeReceiptPreviewUrl]);

  // Reset local state when target modal changes
  useEffect(() => {
    setImgError(false);
    setShowPhotoZoom(false);
    setReceiptFile(null);
    setReceiptError(null);
    setShowReceiptZoom(false);
    setSlipActionError(null);
    setSignedReceiptError(null);
    setIsCameraModalOpen(false);
    setConfirmDeleteReceipt(false);
    setConfirmRevertPayment(false);
    setRevertReason('');
    setRevertError(null);
    setOtpCode('');
    setOtpError(null);
    const existingOtp = (showPaymentModal as WorkerClaimItem | null)?.active_otp_status;
    setOtpStatus(existingOtp?.has_active_otp ? existingOtp : null);
    if (existingOtp?.has_active_otp && existingOtp.expires_at) {
      const rem = Math.max(0, Math.floor((new Date(existingOtp.expires_at).getTime() - Date.now()) / 1000));
      setOtpCountdownSec(rem);
    } else {
      setOtpCountdownSec(0);
    }
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (cameraInputRef.current) cameraInputRef.current.value = '';
  }, [showPaymentModal]);

  useEffect(() => {
    if (!otpStatus?.has_active_otp || !otpStatus.expires_at) {
      setOtpCountdownSec(0);
      return;
    }
    const updateTick = () => {
      const rem = Math.max(0, Math.floor((new Date(otpStatus.expires_at!).getTime() - Date.now()) / 1000));
      setOtpCountdownSec(rem);
    };
    updateTick();
    const id = window.setInterval(updateTick, 1000);
    return () => window.clearInterval(id);
  }, [otpStatus]);

  const isClaim = Boolean(showPaymentModal && 'claim_id' in showPaymentModal);
  const isLedger = Boolean(showPaymentModal && 'ledger_id' in showPaymentModal && !isClaim);

  const claimItem = isClaim ? (showPaymentModal as WorkerClaimItem) : null;
  const ledgerItem = isLedger ? (showPaymentModal as LedgerItem) : null;

  useEffect(() => {
    const cid = claimItem?.claim_id ?? null;
    if (!showPaymentModal || cid === null) {
      lastClaimIdRef.current = null;
      setUseAlternateCollector(false);
      setSelectedCollectorId('');
      setEligibleCollectors([]);
      return;
    }
    const existingOtp = claimItem?.active_otp_status;
    if (lastClaimIdRef.current !== cid) {
      lastClaimIdRef.current = cid;
      if (existingOtp?.has_active_otp && existingOtp?.is_alternate_collector && existingOtp?.collector_id) {
        setUseAlternateCollector(true);
        setSelectedCollectorId(String(existingOtp.collector_id));
      } else {
        setUseAlternateCollector(false);
        setSelectedCollectorId('');
      }
    }
  }, [showPaymentModal, claimItem?.claim_id, claimItem?.active_otp_status]);

  const claimIsPaid = Boolean((claimItem as any)?.is_paid);

  useEffect(() => {
    if (!isClaim || !claimItem?.claim_id || !token) return;
    const isSettled = Boolean(claimItem.status === 'Paid' || claimIsPaid);
    if (isSettled) return;

    let cancelled = false;
    setLoadingCollectors(true);
    fetch(`${API_URL}/finance/claim/${claimItem.claim_id}/eligible-collectors/`, {
      headers: { Authorization: `Token ${token}` },
    })
      .then((res) => (res.ok ? res.json() : []))
      .then((list) => {
        if (!cancelled) {
          setEligibleCollectors(Array.isArray(list) ? list : []);
        }
      })
      .catch(() => {
        if (!cancelled) setEligibleCollectors([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingCollectors(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isClaim, claimItem?.claim_id, claimItem?.status, claimIsPaid, token]);

  const selectedCollector = useMemo(
    () =>
      useAlternateCollector
        ? eligibleCollectors.find((c) => String(c.user_id) === String(selectedCollectorId)) || null
        : null,
    [useAlternateCollector, eligibleCollectors, selectedCollectorId]
  );

  const collectorOptions: SelectOption[] = useMemo(
    () =>
      eligibleCollectors.map((col) => {
        const name = col.full_name || col.username;
        const empPart = col.employee_no ? ` (${col.employee_no})` : '';
        const deptPart =
          col.department_names && col.department_names.length > 0
            ? ` • ${col.department_names.join(', ')}`
            : '';
        const sigPart = col.signature_verified
          ? ' • Sig Verified'
          : col.has_signature
            ? ' • Sig Pending'
            : ' • No Signature';
        return {
          value: String(col.user_id),
          label: `${name}${empPart}${deptPart}${sigPart}`,
        };
      }),
    [eligibleCollectors]
  );

  // Automatically initialize default recipient whenever target or collector changes
  useEffect(() => {
    if (!showPaymentModal) return;
    if ('claim_id' in showPaymentModal) {
      const claim = showPaymentModal as WorkerClaimItem;
      const origName =
        claim.worker_detail?.full_name ||
        claim.worker_detail?.username ||
        (claim as any).worker_name ||
        '';
      if (useAlternateCollector && selectedCollector) {
        const colName = selectedCollector.full_name || selectedCollector.username;
        setPaymentRecipient(`${colName} (On behalf of ${origName})`);
      } else {
        setPaymentRecipient(origName);
      }
    } else if ('ledger_id' in showPaymentModal) {
      const ledger = showPaymentModal as LedgerItem;
      const defaultName =
        ledger.ledger_group_detail?.recipient_name ||
        (ledger as any).created_by_detail?.full_name ||
        (ledger as any).created_by_detail?.username ||
        (ledger as any).created_by_name ||
        '';
      setPaymentRecipient(defaultName);
    }
  }, [showPaymentModal, setPaymentRecipient, useAlternateCollector, selectedCollector]);

  const slipDetails = useMemo(() => {
    if (!showPaymentModal) return null;
    return buildPaymentSlipDetails({
      item: showPaymentModal,
      paymentRecipient,
      paymentRemarks,
    });
  }, [showPaymentModal, paymentRecipient, paymentRemarks]);

  if (!showPaymentModal || !slipDetails) return null;

  const targetAmount = parseFloat(
    (isClaim
      ? claimItem?.total_claimed_amount
      : isLedger
        ? ledgerItem?.total_amount
        : (showPaymentModal as PaymentItem)?.amount_paid) || '0'
  );

  // Extract worker object and details for identity verification
  const workerObj =
    claimItem?.worker_detail ||
    (typeof (claimItem as any)?.worker === 'object' ? (claimItem as any)?.worker : null) ||
    (claimItem?.expenses && claimItem.expenses[0]?.worker_detail) ||
    null;

  const rawWorkerImage =
    workerObj?.profile_image ||
    (claimItem as any)?.profile_image ||
    (claimItem as any)?.worker_profile_image ||
    (claimItem?.expenses && (claimItem.expenses[0] as any)?.profile_image) ||
    null;

  const workerImage = rawWorkerImage && !imgError ? getMediaUrl(rawWorkerImage) : null;

  const workerName =
    workerObj?.full_name ||
    workerObj?.username ||
    (claimItem as any)?.worker_name ||
    'Worker';

  const workerEmpNo =
    workerObj?.employee_no ||
    (claimItem as any)?.employee_no ||
    '';

  const workerSubDept =
    workerObj?.sub_departments?.[0]?.sub_department_name ||
    (workerObj?.sub_departments?.[0] as any)?.name ||
    (claimItem as any)?.ticket_details?.sub_department_name ||
    '';

  const handleClose = () => {
    if (submitting) return;
    setPaymentRemarks('');
    setPaymentRecipient('');
    setReceiptFile(null);
    setReceiptError(null);
    setIsCameraModalOpen(false);
    setShowPaymentModal(null);
  };

  const handleReceiptSelected = (file: File | null | undefined) => {
    if (!file) return;
    const isImageFile =
      (file.type && file.type.startsWith('image/')) ||
      IMAGE_EXT_REGEX.test(file.name || '');

    if (!isImageFile) {
      setReceiptError('Please upload a valid image file (JPG, PNG, WEBP, etc.).');
      return;
    }
    setReceiptError(null);
    setReceiptFile(file);
  };

  const handleClearReceipt = () => {
    setReceiptFile(null);
    setReceiptError(null);
    setShowReceiptZoom(false);
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (cameraInputRef.current) cameraInputRef.current.value = '';
  };

  const handleOpenLiveCamera = () => {
    // Prefer in-browser LiveCameraModal on mobile & desktop so mobile OS does not
    // suspend/reload the browser tab when handing off to an external camera app.
    if (
      typeof navigator !== 'undefined' &&
      typeof navigator.mediaDevices?.getUserMedia === 'function'
    ) {
      setIsCameraModalOpen(true);
    } else if (cameraInputRef.current) {
      cameraInputRef.current.click();
    }
  };

  const handleSubmitSettledReceiptUpload = async () => {
    if (!receiptFile || !handleUploadSettledReceipt) return;
    setReceiptError(null);
    try {
      await handleUploadSettledReceipt(receiptFile);
      handleClearReceipt();
    } catch (err: any) {
      setReceiptError(err?.message || 'Failed to upload receipt.');
    }
  };

  const handleConfirmDeleteReceipt = async () => {
    if (!handleDeleteSettledReceipt) return;
    setReceiptError(null);
    try {
      await handleDeleteSettledReceipt();
      setConfirmDeleteReceipt(false);
    } catch (err: any) {
      setReceiptError(err?.message || 'Failed to delete receipt.');
    }
  };

  const handleConfirmRevertPayment = async () => {
    if (!handleRevertPayment || !isAdmin) return;
    setRevertError(null);
    try {
      await handleRevertPayment(revertReason);
      setConfirmRevertPayment(false);
      setRevertReason('');
    } catch (err: any) {
      setRevertError(err?.message || 'Failed to revert settlement back to Waiting in CO.');
    }
  };

  const isAlreadySettled = Boolean(
    (showPaymentModal as any)?.status === 'Paid' ||
    (showPaymentModal as any)?.is_paid
  );

  const handlePrintSlip = async () => {
    setSlipActionError(null);
    setSignedReceiptError(null);
    setPrintingSlip(true);
    try {
      await printPaymentSlip(slipDetails);
    } catch (err: any) {
      setSlipActionError(err?.message || 'Failed to open print dialog for the payment slip.');
    } finally {
      setPrintingSlip(false);
    }
  };

  const handleDownloadSlipPdf = async () => {
    setSlipActionError(null);
    setSignedReceiptError(null);
    setDownloadingPdf(true);
    try {
      await downloadPaymentSlipPdf(slipDetails);
    } catch (err: any) {
      setSlipActionError(err?.message || 'Failed to generate 1/2 A4 Payment Slip PDF.');
    } finally {
      setDownloadingPdf(false);
    }
  };

  const handleDownloadSignedReceiptPdf = async () => {
    if (!existingReceiptRaw) return;
    setSignedReceiptError(null);
    setDownloadingSignedReceipt(true);
    try {
      await downloadSignedReceiptPdf(existingReceiptRaw, slipDetails.fileTag);
    } catch (err: any) {
      setSignedReceiptError(err?.message || 'Failed to download digital signed receipt PDF.');
    } finally {
      setDownloadingSignedReceipt(false);
    }
  };

  const handleDownloadSignedReceiptImage = async () => {
    if (!existingReceiptRaw) return;
    setSignedReceiptError(null);
    setDownloadingSignedReceipt(true);
    try {
      await downloadUploadedReceiptImage(existingReceiptRaw, slipDetails.fileTag);
    } catch (err: any) {
      setSignedReceiptError(err?.message || 'Failed to download digital signed receipt image.');
    } finally {
      setDownloadingSignedReceipt(false);
    }
  };

  const handlePrintSignedReceipt = async () => {
    if (!existingReceiptRaw) return;
    setSignedReceiptError(null);
    setPrintingSignedReceipt(true);
    try {
      await printSignedReceipt(existingReceiptRaw, slipDetails.fileTag);
    } catch (err: any) {
      setSignedReceiptError(err?.message || 'Failed to open print dialog for the digital signed receipt.');
    } finally {
      setPrintingSignedReceipt(false);
    }
  };

  const useOtpFlow = isClaim && (paymentSettings ? paymentSettings.require_otp_for_single_payment : true);
  const enableManualUpload = isClaim
    ? Boolean(paymentSettings?.enable_manual_receipt_upload)
    : true;
  const canPayThisClaim = !isClaim || claimItem?.can_current_user_pay !== false;
  const requireSignatures =
    isClaim &&
    !enableManualUpload &&
    (paymentSettings ? Boolean(paymentSettings.auto_generate_receipt) : true) &&
    (paymentSettings ? Boolean(paymentSettings.require_signatures_for_auto_receipt) : true);

  const effectiveCollectorId =
    isClaim && useAlternateCollector && selectedCollector
      ? selectedCollector.user_id
      : null;

  const collectorSignatureValid = !requireSignatures
    ? true
    : useAlternateCollector
      ? Boolean(selectedCollector?.signature_verified)
      : Boolean(claimItem?.worker_detail?.signature_verified);

  const otpMatchesSelectedCollector =
    !otpStatus?.has_active_otp ||
    !isClaim ||
    (useAlternateCollector
      ? Boolean(selectedCollector && Number(otpStatus.collector_id) === Number(selectedCollector.user_id))
      : !otpStatus.is_alternate_collector);

  const handleCreateOtp = async () => {
    if (!isClaim || !claimItem || !token) return;
    if (useAlternateCollector && !selectedCollector) {
      setOtpError('Please select a Technician or Office Admin from the same department first.');
      return;
    }
    setOtpError(null);
    setCreatingOtp(true);
    try {
      const res = await fetch(`${API_URL}/finance/claim/${claimItem.claim_id}/create-otp/`, {
        method: 'POST',
        headers: {
          Authorization: `Token ${token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(
          effectiveCollectorId ? { collector_id: effectiveCollectorId } : {}
        ),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || 'Failed to generate payment OTP.');
      }
      if (data?.otp_status) {
        setOtpStatus(data.otp_status);
        if (onOtpCreated) {
          onOtpCreated(claimItem.claim_id, data.otp_status, data.bundle || null);
        }
      }
    } catch (err: any) {
      setOtpError(err?.message || 'Unable to generate payment OTP.');
    } finally {
      setCreatingOtp(false);
    }
  };

  const minOtpLen = Math.max(4, Number(paymentSettings?.otp_length || 6));
  const cleanOtpDigits = otpCode.trim();
  const otpSatisfied =
    !useOtpFlow ||
    (cleanOtpDigits.length >= Math.min(4, minOtpLen) && otpMatchesSelectedCollector);
  const receiptFileSatisfied = useOtpFlow || !enableManualUpload || Boolean(receiptFile);
  const collectorSatisfied = !isClaim || !useAlternateCollector || Boolean(selectedCollector);

  const canConfirmSettlement =
    !isAlreadySettled &&
    Boolean(
      !submitting &&
      canPayThisClaim &&
      paymentRecipient.trim() &&
      collectorSatisfied &&
      collectorSignatureValid &&
      otpSatisfied &&
      receiptFileSatisfied
    );

  const hasUploadedBillSide = Boolean(activeReceiptPreviewUrl);
  const showPendingClaimControls = Boolean(isClaim && !isAlreadySettled);
  const showPaymentSlipBlock = Boolean(enableManualUpload && canSinglePaymentProcess);
  const showManualReceiptBlock = Boolean(
    canSinglePaymentProcess &&
    (isAlreadySettled ? (isAdmin || !existingReceiptUrl) : enableManualUpload)
  );
  const showRevertPaymentBlock = Boolean(
    isAlreadySettled && isClaim && handleRevertPayment && canRevertBundlePayment
  );
  const hasSecondaryColumn = Boolean(
    showPendingClaimControls ||
    showPaymentSlipBlock ||
    showManualReceiptBlock ||
    showRevertPaymentBlock
  );
  const modalMaxWidthClass =
    hasUploadedBillSide && hasSecondaryColumn
      ? 'max-w-6xl'
      : hasUploadedBillSide || hasSecondaryColumn
        ? 'max-w-5xl'
        : 'max-w-2xl';
  const modalBodyGridClass =
    hasUploadedBillSide && hasSecondaryColumn
      ? 'grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_280px] xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_310px] gap-3 sm:gap-4 items-start'
      : hasUploadedBillSide
        ? 'grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_320px] xl:grid-cols-[minmax(0,1fr)_340px] gap-3 sm:gap-4 items-start'
        : hasSecondaryColumn
          ? 'grid grid-cols-1 lg:grid-cols-2 gap-3 sm:gap-4 items-start'
          : 'space-y-3 sm:space-y-4';

  return (
    <>
      {submitting && !isAlreadySettled && (
        <div className="fixed inset-0 z-[65] bg-black/55 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-surface-container border border-outline-variant rounded-lg shadow-2xl px-6 py-5 flex flex-col items-center gap-3 max-w-xs w-full text-center">
            <Loader2 className="w-8 h-8 animate-spin text-teal-600 dark:text-teal-400" />
            <div className="text-xs font-bold text-on-surface">
              Processing Cash Settlement...
            </div>
            <div className="text-[11px] text-on-surface-variant">
              Preparing digital signed receipt
            </div>
          </div>
        </div>
      )}

      <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-end sm:items-center justify-center p-0 sm:p-4 overflow-y-auto">
        <div
          className={`bg-surface-container rounded border border-outline-variant w-full p-3 sm:p-4 space-y-2.5 sm:space-y-3 shadow-2xl animate-in fade-in-50 zoom-in-95 duration-150 sm:my-auto max-h-[92dvh] overflow-y-auto scrollbar-thin ${modalMaxWidthClass}`}
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-2 border-b border-outline-variant pb-2.5 sm:pb-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="p-2 rounded bg-teal-500/15 text-teal-600 dark:text-teal-400 border border-teal-500/25 shrink-0">
                <Banknote className="w-4 h-4 sm:w-5 sm:h-5" />
              </div>
              <div className="min-w-0">
                <h3 className="text-sm font-bold text-on-surface truncate">
                  {isClaim
                    ? `Cash Settlement • Bundle #${claimItem?.claim_id}`
                    : isLedger
                      ? `Cash Settlement • Ledger #${ledgerItem?.ledger_id}`
                      : `Cash Settlement`}
                </h3>
                <p className="text-[11px] text-on-surface-variant font-medium hidden sm:block">
                  {isClaim
                    ? 'Disburse full cash settlement for this approved worker claim bundle'
                    : isLedger
                      ? 'Disburse full cash settlement for this approved ledger and its attached bundles'
                      : 'Record cash settlement'}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={handleClose}
              disabled={submitting}
              className="p-2 sm:p-1.5 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer disabled:opacity-50 shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className={modalBodyGridClass}>
            <div className="space-y-3 sm:space-y-3.5 min-w-0">
              {/* 1. WORKER VERIFICATION & AMOUNT SUMMARY */}
              {isClaim && (
                <div className="p-3 sm:p-4 rounded bg-gradient-to-br from-teal-500/10 via-surface-container-low to-surface-container-low border border-teal-500/40 dark:border-teal-400/30 space-y-2.5 sm:space-y-3 shadow-xs">
                  <div className="hidden sm:flex items-center justify-between pb-2 border-b border-teal-500/20">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-teal-700 dark:text-teal-300">
                      <ShieldCheck className="w-4 h-4 text-teal-600 dark:text-teal-400 shrink-0" />
                      <span className="uppercase tracking-wider text-[11px]">
                        {claimItem?.is_credit_bundle ? 'Office Staff Verification (Credit Bill)' : 'Worker Verification'}
                      </span>
                    </div>
                    {claimItem?.is_credit_bundle && (
                      <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-500/30 text-[10px] font-bold">
                        Main Cash Office Only
                      </span>
                    )}
                  </div>

                  <div className="flex flex-row items-center sm:items-start gap-3 sm:gap-4">
                    {/* WORKER PHOTO */}
                    <div className="relative group shrink-0">
                      {workerImage ? (
                        <div
                          onClick={() => setShowPhotoZoom(true)}
                          className="relative w-16 h-16 sm:w-28 sm:h-28 rounded overflow-hidden border-2 border-teal-500 dark:border-teal-400 shadow-sm cursor-pointer group bg-surface-container-high transition-transform duration-150 hover:scale-[1.02]"
                          title="Click to inspect large photo"
                        >
                          <img
                            src={workerImage}
                            alt={workerName}
                            className="w-full h-full object-cover"
                            onError={() => setImgError(true)}
                          />
                          <div className="absolute inset-0 bg-black/45 opacity-0 group-hover:opacity-100 transition-opacity flex flex-col items-center justify-center text-white text-[10px] font-semibold gap-1">
                            <ZoomIn className="w-5 h-5" />
                            <span className="hidden sm:inline">Enlarge Photo</span>
                          </div>
                        </div>
                      ) : (
                        <div className="w-16 h-16 sm:w-28 sm:h-28 rounded bg-surface-container border-2 border-dashed border-outline-variant flex flex-col items-center justify-center text-on-surface-variant gap-1 p-1.5 text-center shadow-xs">
                          <User className="w-6 h-6 sm:w-9 sm:h-9 opacity-40 text-on-surface-variant" />
                          <span className="text-[9px] sm:text-[10px] font-medium leading-tight">No Photo</span>
                        </div>
                      )}
                    </div>

                    {/* Worker Identity Details */}
                    <div className="flex-1 min-w-0 text-left space-y-1 sm:space-y-1.5">
                      <div className="flex items-start justify-between gap-2">
                        <h4 className="text-sm sm:text-lg font-bold sm:font-black text-on-surface truncate" title={workerName}>
                          {workerName}
                        </h4>
                      </div>

                      <div className="flex items-center gap-1.5 flex-wrap">
                        {workerEmpNo && (
                          <span className="inline-flex items-center gap-1 text-[10px] sm:text-[11px] font-bold px-1.5 sm:px-2 py-0.5 rounded bg-surface-container-high border border-outline-variant text-on-surface font-mono">
                            <span>ID:</span>
                            <span className="text-primary">{workerEmpNo}</span>
                          </span>
                        )}
                        {workerSubDept && (
                          <span className="inline-flex items-center text-[10px] sm:text-[11px] font-medium px-1.5 sm:px-2 py-0.5 rounded bg-surface-container border border-outline-variant text-on-surface-variant truncate max-w-[160px]">
                            {workerSubDept}
                          </span>
                        )}
                        <span className="sm:hidden text-[10px] text-on-surface-variant font-medium">
                          {claimItem?.expenses?.length || 0} exp • {formatDateDMY(claimItem?.claim_date) || slipDetails.dateStr}
                        </span>
                        <span className="hidden sm:inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded bg-primary/10 text-primary border border-primary/20">
                          <Package className="w-3 h-3" />
                          <span>Bundle #{claimItem?.claim_id}</span>
                        </span>
                      </div>

                      <div className="pt-1.5 sm:pt-2 border-t border-teal-500/20 flex items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-on-surface-variant">
                          Handover Cash
                        </span>
                        <span className="text-base sm:text-lg font-black text-teal-600 dark:text-teal-400">
                          KD {targetAmount.toFixed(3)}
                        </span>
                      </div>
                      {isAlreadySettled && (claimItem?.paid_by_detail || ledgerItem?.paid_by_detail) && (
                        <div className="pt-1 text-[11px] font-semibold text-teal-700 dark:text-teal-300 flex items-center gap-1.5 flex-wrap">
                          <UserCheck className="w-3.5 h-3.5 shrink-0" />
                          <span>
                            Settled by:{' '}
                            {(claimItem?.paid_by_detail || ledgerItem?.paid_by_detail)?.full_name ||
                              (claimItem?.paid_by_detail || ledgerItem?.paid_by_detail)?.username}
                          </span>
                          {(claimItem?.paid_at || ledgerItem?.paid_at) && (
                            <span className="text-[10px] font-normal text-teal-600/80 dark:text-teal-400/80">
                              ({new Date((claimItem?.paid_at || ledgerItem?.paid_at) as string).toLocaleString()})
                            </span>
                          )}
                        </div>
                      )}
                      {isAlreadySettled &&
                        claimItem?.collected_by_detail &&
                        claimItem.collected_by_detail.id !== claimItem.worker_detail?.id && (
                          <div className="pt-1 text-[11px] font-semibold text-amber-700 dark:text-amber-300 flex items-center gap-1.5">
                            <UserCheck className="w-3.5 h-3.5 shrink-0" />
                            <span>
                              Received by:{' '}
                              {claimItem.collected_by_detail.full_name ||
                                claimItem.collected_by_detail.username}
                            </span>
                          </div>
                        )}
                    </div>
                  </div>
                </div>
              )}

              {/* Cash Settlement Flow (Bundle -> Auto Location -> Manual / Override -> Cash Officer) */}
              {isClaim && (
                <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2 text-xs">
                  <div className="text-[10px] font-bold uppercase tracking-wider text-on-surface-variant">
                    Settlement Flow
                  </div>
                  {(() => {
                    const transfers = claimItem?.transfer_history || [];
                    const isManualTransfer =
                      claimItem?.cash_office_assignment_mode === 'manual_transfer' ||
                      Boolean(claimItem?.last_transferred_at) ||
                      Boolean(claimItem?.assigned_cash_officer) ||
                      transfers.length > 0;
                    const firstTransfer = transfers[0];
                    const lastTransfer = transfers[transfers.length - 1];
                    const autoOffice =
                      (isManualTransfer && firstTransfer?.from_cash_office_detail) ||
                      claimItem?.assigned_cash_office_detail;
                    const autoOfficeLabel = autoOffice
                      ? autoOffice.store_id || autoOffice.store_name
                      : 'Default CO';

                    const manualPerson =
                      lastTransfer?.to_cash_officer_detail?.full_name ||
                      lastTransfer?.to_cash_officer_detail?.username ||
                      claimItem?.assigned_cash_officer_detail?.full_name ||
                      claimItem?.assigned_cash_officer_detail?.username;

                    const settledOfficer =
                      claimItem?.paid_by_detail?.full_name ||
                      claimItem?.paid_by_detail?.username;
                    const paidOffice = claimItem?.paid_cash_office_detail;
                    const paidOfficeLabel = paidOffice
                      ? paidOffice.store_id || paidOffice.store_name
                      : null;

                    const isOfficeOverride =
                      Boolean(isAlreadySettled && paidOffice?.store_id && autoOffice?.store_id) &&
                      paidOffice?.store_id !== autoOffice?.store_id;
                    const isOfficerOverride =
                      Boolean(isAlreadySettled && settledOfficer) &&
                      Boolean(claimItem?.assigned_cash_officer_detail) &&
                      claimItem?.paid_by_detail?.id !== claimItem?.assigned_cash_officer_detail?.id;
                    const isOverride = isOfficeOverride || isOfficerOverride;

                    const steps: { label: string; sub?: string; done?: boolean }[] = [
                      { label: `Bundle #${claimItem?.claim_id}`, done: true },
                      { label: `Auto (${autoOfficeLabel})`, done: true },
                    ];

                    if (isManualTransfer) {
                      steps.push({
                        label: manualPerson ? `Manual (${manualPerson})` : 'Manual',
                        done: true,
                      });
                    } else if (isOverride) {
                      steps.push({
                        label: paidOfficeLabel ? `Override (${paidOfficeLabel})` : 'Override Cash Office',
                        done: true,
                      });
                    }

                    if (isAlreadySettled) {
                      steps.push({
                        label: settledOfficer ? `Cash Officer (${settledOfficer})` : 'Settled',
                        done: true,
                      });
                    } else if (claimItem?.assigned_cash_officer_detail) {
                      steps.push({
                        label: `Cash Officer (${claimItem.assigned_cash_officer_detail.full_name ||
                          claimItem.assigned_cash_officer_detail.username
                          })`,
                        done: false,
                      });
                    } else {
                      steps.push({
                        label: 'Cash Officer',
                        done: false,
                      });
                    }

                    return (
                      <div className="flex items-center flex-wrap gap-1.5">
                        {steps.map((step, idx) => (
                          <React.Fragment key={idx}>
                            <span
                              className={`px-2 py-0.5 rounded text-[11px] font-semibold border ${step.done
                                ? 'bg-teal-500/10 text-teal-700 dark:text-teal-300 border-teal-500/30'
                                : 'bg-surface-container-high text-on-surface-variant border-outline-variant'
                                }`}
                            >
                              {step.label}
                            </span>
                            {idx < steps.length - 1 && (
                              <span className="text-on-surface-variant font-bold">→</span>
                            )}
                          </React.Fragment>
                        ))}
                      </div>
                    );
                  })()}
                </div>
              )}

              {/* Target Details Summary Box (Always shown for Ledger/Payment; desktop-only for Claim to keep mobile compact) */}
              <div className={`${isClaim ? 'hidden sm:block' : 'block'} p-3 sm:p-3.5 rounded bg-surface-container-low border border-outline-variant/80 space-y-2.5`}>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    {isClaim ? (
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
                        <Package className="w-3.5 h-3.5" />
                        <span>Bundle {claimItem?.claim_id}</span>
                      </div>
                    ) : isLedger ? (
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-600 dark:text-indigo-400 min-w-0">
                        <Layers className="w-3.5 h-3.5 shrink-0" />
                        <span className="truncate">{ledgerItem?.ledger_group_detail?.group_name || `Ledger #${ledgerItem?.ledger_id}`}</span>
                      </div>
                    ) : null}
                  </div>
                  <div className="text-right shrink-0">
                    <span className="text-[10px] text-on-surface-variant uppercase font-medium hidden sm:inline">Settlement Amount: </span>
                    <span className="text-sm font-extrabold text-teal-600 dark:text-teal-400">
                      KD {targetAmount.toFixed(3)}
                    </span>
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 pt-2 border-t border-outline-variant/60 text-xs">
                  {isClaim && (
                    <>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Worker</div>
                        <div className="text-xs font-bold text-on-surface truncate">
                          {workerName}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Claim Date</div>
                        <div className="text-xs font-semibold text-on-surface flex items-center gap-1">
                          <Calendar className="w-3 h-3 text-on-surface-variant opacity-70" />
                          <span>{formatDateDMY(claimItem?.claim_date) || slipDetails.dateStr}</span>
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Expenses</div>
                        <div className="text-xs font-semibold text-on-surface flex items-center gap-1">
                          <Receipt className="w-3 h-3 text-on-surface-variant opacity-70" />
                          <span>{claimItem?.expenses?.length || 0} exp</span>
                        </div>
                      </div>
                    </>
                  )}

                  {isLedger && (
                    <>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Group</div>
                        <div className="text-xs font-bold text-on-surface truncate">
                          {ledgerItem?.ledger_group_detail?.group_name || 'Independent'}
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Bundles</div>
                        <div className="text-xs font-semibold text-on-surface">
                          {ledgerItem?.bundles?.length || 0} bundles
                        </div>
                      </div>
                      <div>
                        <div className="text-[10px] text-on-surface-variant font-medium">Expenses</div>
                        <div className="text-xs font-semibold text-on-surface">
                          {ledgerItem?.expenses?.length || 0} exp
                        </div>
                      </div>
                    </>
                  )}
                </div>
              </div>

              {/* Form Inputs */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 sm:gap-3 text-xs">
                <div className={isClaim ? 'hidden sm:block' : 'block'}>
                  <div className="flex items-center justify-between mb-1">
                    <label className="font-semibold text-on-surface">
                      Recipient Name <span className="text-rose-500">*</span>
                    </label>
                    <span className="text-[10px] text-on-surface-variant">Must match official ID</span>
                  </div>
                  <input
                    type="text"
                    disabled
                    required
                    placeholder="Enter receiver / technician / site engineer name..."
                    value={paymentRecipient}
                    onChange={(e) => setPaymentRecipient(e.target.value)}
                    className="w-full bg-surface-container-low border border-outline text-on-surface rounded p-2.5 text-sm sm:text-xs focus:ring-1 focus:ring-teal-500 focus:border-teal-500 outline-none"
                  />
                </div>

                <div className="hidden sm:block">
                  <label className="block font-semibold text-on-surface mb-1">
                    Amount to Hand Over
                  </label>
                  <div className="flex items-center justify-between p-2.5 rounded bg-surface-container-low border border-outline text-xs select-none">
                    <span className="font-extrabold text-teal-600 dark:text-teal-400 text-sm">
                      KD {targetAmount.toFixed(3)}
                    </span>
                    <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded bg-slate-500/10 text-on-surface-variant font-semibold border border-outline-variant">
                      <Lock className="w-2.5 h-2.5" />
                      <span>Fixed Settlement</span>
                    </span>
                  </div>
                </div>

                <div className="sm:col-span-2">
                  <label className="block font-semibold text-on-surface mb-1">
                    Remarks <span className="text-[10px] font-normal text-on-surface-variant">(Optional)</span>
                  </label>
                  <textarea
                    value={paymentRemarks}
                    onChange={(e) => setPaymentRemarks(e.target.value)}
                    disabled={submitting || isAlreadySettled}
                    placeholder="Handover remarks (optional)..."
                    className="w-full bg-surface-container-low border border-outline text-on-surface rounded p-2.5 text-sm sm:text-xs focus:ring-1 focus:ring-teal-500 focus:border-teal-500 outline-none h-11 sm:h-14 resize-none disabled:opacity-75"
                  />
                </div>
              </div>
            </div>

            {hasSecondaryColumn && (
              <div className="space-y-3 min-w-0">
                {/* 1.5 SINGLE BUNDLE CASH OFFICE, DIGITAL SIGNATURES & LIVE OTP VERIFICATION */}
                {showPendingClaimControls && (
                  <div className="space-y-3">
                    {/* Assigned Cash Office / Ownership Banner */}
                    <div className="p-3 rounded border border-outline-variant bg-surface-container-low flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-2 min-w-0">
                        <MapPin className="w-4 h-4 text-primary shrink-0" />
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="text-[10px] font-bold uppercase tracking-wider text-on-surface-variant">
                              Assigned Cash Office
                            </span>
                            {(() => {
                              const isManualTransfer =
                                claimItem?.cash_office_assignment_mode === 'manual_transfer' ||
                                Boolean(claimItem?.last_transferred_at) ||
                                Boolean(claimItem?.assigned_cash_officer) ||
                                Boolean(claimItem?.transfer_history && claimItem.transfer_history.length > 0);
                              const label =
                                claimItem?.cash_office_assignment_label ||
                                (isManualTransfer ? 'Manual' : 'Auto');
                              return (
                                <span
                                  className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border ${isManualTransfer
                                    ? 'bg-primary/10 text-primary border-primary/25'
                                    : 'bg-surface-container-high text-on-surface-variant border-outline-variant'
                                    }`}
                                >
                                  {label}
                                </span>
                              );
                            })()}
                          </div>
                          <div className="font-semibold text-on-surface truncate">
                            {claimItem?.assigned_cash_office_detail
                              ? `${claimItem.assigned_cash_office_detail.store_id} — ${claimItem.assigned_cash_office_detail.store_name}`
                              : 'Default Cash Office'}
                          </div>
                        </div>
                      </div>
                      {(isAlreadySettled && claimItem?.paid_by_detail) || claimItem?.assigned_cash_officer_detail ? (
                        <div className="text-right">
                          <div className="text-[10px] font-bold uppercase tracking-wider text-on-surface-variant">
                            {isAlreadySettled && claimItem?.paid_by_detail ? 'Settled By Officer' : 'Assigned Officer'}
                          </div>
                          <div className="font-semibold text-on-surface">
                            {isAlreadySettled && claimItem?.paid_by_detail
                              ? claimItem.paid_by_detail.full_name || claimItem.paid_by_detail.username
                              : claimItem?.assigned_cash_officer_detail?.full_name ||
                              claimItem?.assigned_cash_officer_detail?.username}
                          </div>
                        </div>
                      ) : null}
                    </div>

                    {!canPayThisClaim && (
                      <div className="p-3 rounded border border-error/30 bg-error/10 text-error text-xs flex items-center gap-2 font-medium">
                        <Lock className="w-4 h-4 shrink-0" />
                        <span>
                          {claimItem?.payment_access_reason ||
                            'This bundle is assigned to another Cash Office or Officer.'}
                        </span>
                      </div>
                    )}

                    {/* Receiving Technician (Original Worker vs Another Technician in Same Department) */}
                    <Can permission="finance.single_payment_process">
                      <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2.5 text-xs">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <label className="font-semibold text-on-surface flex items-center gap-1.5">
                            <UserCheck className="w-3.5 h-3.5 text-primary shrink-0" />
                            <span>Receiving Staff</span>
                          </label>
                          <div className="inline-flex rounded border border-outline-variant bg-surface p-0.5 gap-0.5">
                            <button
                              type="button"
                              disabled={submitting}
                              onClick={() => {
                                setUseAlternateCollector(false);
                                setSelectedCollectorId('');
                                setOtpCode('');
                                setOtpError(null);
                              }}
                              className={`px-2.5 py-1 rounded text-[11px] font-semibold transition-colors cursor-pointer ${!useAlternateCollector
                                ? 'bg-primary text-on-primary shadow-2xs'
                                : 'text-on-surface-variant hover:text-on-surface'
                                }`}
                            >
                              Original Worker
                            </button>
                            <button
                              type="button"
                              disabled={submitting}
                              onClick={() => {
                                setUseAlternateCollector(true);
                                setOtpCode('');
                                setOtpError(null);
                              }}
                              className={`px-2.5 py-1 rounded text-[11px] font-semibold transition-colors cursor-pointer ${useAlternateCollector
                                ? 'bg-amber-600 text-white shadow-2xs'
                                : 'text-on-surface-variant hover:text-on-surface'
                                }`}
                            >
                              Other Staff (Same Dept)
                            </button>
                          </div>
                        </div>

                        {useAlternateCollector && (
                          <div className="space-y-2">
                            <SearchableSelect
                              value={selectedCollectorId}
                              onChange={(val) => {
                                setSelectedCollectorId(val);
                                setOtpCode('');
                                setOtpError(null);
                              }}
                              options={collectorOptions}
                              loading={loadingCollectors}
                              placeholder={
                                loadingCollectors
                                  ? 'Loading same-department staff...'
                                  : eligibleCollectors.length === 0
                                    ? 'No other active Technicians or Office Admins found in same department'
                                    : 'Select Technician / Office Admin (same department)...'
                              }
                              className="w-full bg-surface-container border border-outline-variant rounded px-2.5 py-2 text-xs text-on-surface focus:outline-none focus:border-primary"
                            />

                            <div className="p-2.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-200 text-[11px] flex items-start gap-2">
                              <AlertTriangle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5" />
                              <span>
                                <strong>Warning:</strong> You are handing over cash to{' '}
                                <strong>
                                  {selectedCollector
                                    ? selectedCollector.full_name || selectedCollector.username
                                    : 'another technician'}
                                </strong>{' '}
                                instead of the original worker (<strong>{workerName}</strong>). The OTP will be
                                sent to their Payment page and their verified digital signature will be
                                used on the receipt.
                              </span>
                            </div>

                            {selectedCollector && requireSignatures && !selectedCollector.signature_verified && (
                              <div className="p-2.5 rounded border border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300 text-[11px] flex items-start gap-2 font-medium">
                                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                                <span>
                                  Digital signature for{' '}
                                  <strong>{selectedCollector.full_name || selectedCollector.username}</strong> is{' '}
                                  {selectedCollector.signature_status === 'pending_verification'
                                    ? 'awaiting Administrator verification in Workforce'
                                    : 'missing'}. Verified digital signature is required before settlement.
                                </span>
                              </div>
                            )}
                          </div>
                        )}

                        {!useAlternateCollector &&
                          requireSignatures &&
                          claimItem?.worker_detail &&
                          !claimItem.worker_detail.signature_verified && (
                            <div className="p-2.5 rounded border border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300 text-[11px] flex items-start gap-2 font-medium">
                              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                              <span>
                                Worker digital signature for <strong>{workerName}</strong> is{' '}
                                {claimItem.worker_detail.signature_status === 'pending_verification'
                                  ? 'awaiting Administrator verification in Workforce'
                                  : 'missing'}. If the worker is unavailable, select{' '}
                                <strong>Other Staff (Same Dept)</strong> above.
                              </span>
                            </div>
                          )}
                      </div>
                    </Can>

                    {/* Minimal Worker OTP Verification */}
                    {useOtpFlow && (
                      <Can permission="finance.single_payment_process">
                        <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2.5 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <label className="font-semibold text-on-surface flex items-center gap-1.5">
                              <KeyRound className="w-3.5 h-3.5 text-primary shrink-0" />
                              <span>
                                {useAlternateCollector && selectedCollector
                                  ? `OTP (${selectedCollector.full_name || selectedCollector.username})`
                                  : 'Worker OTP'}
                              </span>
                              <span className="text-error">*</span>
                              {otpStatus?.has_active_otp && otpMatchesSelectedCollector && (
                                <span className="ml-1 font-mono text-[11px] font-semibold text-amber-600 dark:text-amber-400 tabular-nums">
                                  {otpCountdownSec > 0
                                    ? `${String(Math.floor(otpCountdownSec / 60)).padStart(2, '0')}:${String(otpCountdownSec % 60).padStart(2, '0')}`
                                    : 'Expired'}
                                </span>
                              )}
                            </label>
                            <button
                              type="button"
                              onClick={handleCreateOtp}
                              disabled={
                                !canPayThisClaim ||
                                creatingOtp ||
                                submitting ||
                                (useAlternateCollector && !selectedCollector)
                              }
                              className="px-2.5 py-1 rounded bg-primary hover:bg-primary-container text-on-primary text-xs font-medium inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer shrink-0 transition-colors"
                            >
                              {creatingOtp ? (
                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              ) : (
                                <KeyRound className="w-3.5 h-3.5" />
                              )}
                              <span>
                                {otpStatus?.has_active_otp &&
                                  otpMatchesSelectedCollector &&
                                  otpCountdownSec > 0
                                  ? 'Regenerate OTP'
                                  : 'Generate OTP'}
                              </span>
                            </button>
                          </div>

                          {otpStatus?.has_active_otp && !otpMatchesSelectedCollector && (
                            <div className="px-2.5 py-1.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-700 dark:text-amber-300 text-[11px] flex items-center gap-1.5">
                              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                              <span>
                                Existing OTP was generated for{' '}
                                <strong>{otpStatus.collector_name || workerName}</strong>. Click{' '}
                                <strong>Generate OTP</strong> to send a new OTP to{' '}
                                <strong>
                                  {useAlternateCollector && selectedCollector
                                    ? selectedCollector.full_name || selectedCollector.username
                                    : workerName}
                                </strong>.
                              </span>
                            </div>
                          )}

                          {otpError && (
                            <div className="px-2.5 py-1.5 rounded bg-error-container text-on-error-container text-[11px] flex items-center gap-1.5">
                              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                              <span>{otpError}</span>
                            </div>
                          )}

                          <input
                            type="text"
                            inputMode="numeric"
                            maxLength={paymentSettings?.otp_length || 6}
                            value={otpCode}
                            onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ''))}
                            disabled={!canPayThisClaim || submitting}
                            placeholder={`${paymentSettings?.otp_length || 6}-digit OTP`}
                            className="w-full bg-surface-container border border-outline text-on-surface rounded px-3 py-2 font-mono text-sm tracking-[0.25em] text-center font-bold focus:outline-none focus:border-primary"
                          />
                        </div>
                      </Can>
                    )}
                  </div>
                )}

                {/* 2. PAYMENT SLIP (1/2 A4) — only shown when manual receipt upload / print flow is enabled */}
                {showPaymentSlipBlock && (
                  <Can permission="finance.single_payment_process">
                    <div className="p-3 rounded border border-outline-variant bg-surface-container-low flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
                      <div className="flex items-center justify-between sm:block">
                        <div className="flex items-center gap-1.5 text-xs font-bold text-on-surface">
                          <Receipt className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0" />
                          <span>Payment Slip</span>
                        </div>
                        <p className="text-[10px] text-on-surface-variant sm:mt-0.5">
                          1/2 A4 • Signatures blank
                        </p>
                      </div>

                      <div className="grid grid-cols-2 sm:flex items-center gap-2 w-full sm:w-auto">
                        <button
                          type="button"
                          onClick={handleDownloadSlipPdf}
                          disabled={downloadingPdf || printingSlip}
                          className="h-10 sm:h-auto px-3 sm:py-1.5 rounded bg-rose-700 hover:bg-rose-800 text-white text-xs font-semibold inline-flex items-center justify-center gap-1.5 shadow-xs cursor-pointer transition-colors disabled:opacity-50"
                          title="Download 1/2 A4 Payment Slip as PDF"
                        >
                          {downloadingPdf ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Download className="w-3.5 h-3.5" />
                          )}
                          <span>{downloadingPdf ? 'Saving...' : 'PDF'}</span>
                        </button>

                        <button
                          type="button"
                          onClick={handlePrintSlip}
                          disabled={printingSlip || downloadingPdf}
                          className="h-10 sm:h-auto px-3 sm:py-1.5 rounded bg-primary hover:bg-primary/90 text-on-primary text-xs font-semibold inline-flex items-center justify-center gap-1.5 shadow-xs cursor-pointer transition-colors disabled:opacity-50"
                          title="Print 1/2 A4 Payment Slip"
                        >
                          {printingSlip ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <Printer className="w-3.5 h-3.5" />
                          )}
                          <span>{printingSlip ? 'Printing...' : 'Print Slip'}</span>
                        </button>
                      </div>

                      {slipActionError && (
                        <div className="w-full p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-[11px] flex items-center gap-1.5">
                          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                          <span>{slipActionError}</span>
                        </div>
                      )}
                    </div>
                  </Can>
                )}

                {/* 3. MANUAL UPLOAD SIGNED RECEIPT IMAGE (disabled on single claims when auto receipt + OTP mode is active) */}
                {showManualReceiptBlock && (
                  <Can permission="finance.single_payment_process">
                    <div className="p-3 rounded border border-outline-variant bg-surface-container-low space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <label className="text-xs font-bold text-on-surface flex items-center gap-1">
                          <span>Signed Receipt Photo</span>
                          {!isAlreadySettled && <span className="text-rose-500">*</span>}
                        </label>

                        {receiptFile ? (
                          <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-500/30 font-semibold inline-flex items-center gap-1">
                            <CheckCircle2 className="w-3 h-3" />
                            <span>{isAlreadySettled ? 'Ready to Save' : 'Attached'}</span>
                          </span>
                        ) : isAlreadySettled && existingReceiptUrl ? (
                          <span className="text-[10px] px-2 py-0.5 rounded bg-teal-500/15 text-teal-700 dark:text-teal-300 border border-teal-500/30 font-semibold inline-flex items-center gap-1">
                            <CheckCircle2 className="w-3 h-3" />
                            <span>Uploaded</span>
                          </span>
                        ) : isAlreadySettled ? (
                          <span className="text-[10px] px-2 py-0.5 rounded bg-surface-container-high text-on-surface-variant border border-outline-variant font-semibold">
                            Not Uploaded
                          </span>
                        ) : (
                          <span className="text-[10px] text-amber-600 dark:text-amber-400 font-semibold">
                            Required
                          </span>
                        )}
                      </div>

                      {/* Hidden File + Mobile Camera Inputs */}
                      <input
                        ref={fileInputRef}
                        id="payment-receipt-upload-input"
                        type="file"
                        accept="image/*"
                        className="hidden"
                        onChange={(e) => {
                          handleReceiptSelected(e.target.files?.[0]);
                          setConfirmDeleteReceipt(false);
                          e.target.value = '';
                        }}
                      />
                      <input
                        ref={cameraInputRef}
                        id="payment-receipt-camera-input"
                        type="file"
                        accept="image/*"
                        capture="environment"
                        className="hidden"
                        onChange={(e) => {
                          handleReceiptSelected(e.target.files?.[0]);
                          setConfirmDeleteReceipt(false);
                          e.target.value = '';
                        }}
                      />

                      {!receiptFile ? (
                        isAlreadySettled && !isAdmin ? (
                          <div className="p-2.5 rounded border border-dashed border-outline-variant bg-surface-container text-[11px] text-on-surface-variant">
                            No signed receipt image was uploaded when this earlier settlement was recorded.
                          </div>
                        ) : isAlreadySettled && existingReceiptUrl ? (
                          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 p-2.5 rounded border border-outline-variant bg-surface-container">
                            <span className="text-[11px] text-on-surface-variant">
                              Signed settlement receipt is attached.
                            </span>
                            {!confirmDeleteReceipt ? (
                              <div className="flex items-center gap-1.5 flex-wrap shrink-0">
                                {handleUploadSettledReceipt && (
                                  <>
                                    <button
                                      type="button"
                                      onClick={() => fileInputRef.current?.click()}
                                      disabled={submitting}
                                      className="h-9 sm:h-auto px-2.5 sm:py-1 rounded border border-outline bg-surface-container-low hover:bg-surface-container-high text-[11px] font-semibold text-on-surface inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                                      title="Upload replacement receipt image"
                                    >
                                      <Upload className="w-3.5 h-3.5 text-primary" />
                                      <span>Upload</span>
                                    </button>
                                    <button
                                      type="button"
                                      onClick={handleOpenLiveCamera}
                                      disabled={submitting}
                                      className="h-9 sm:h-auto px-2.5 sm:py-1 rounded border border-emerald-500/30 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 text-[11px] font-semibold inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                                      title="Replace with live camera photo"
                                    >
                                      <Camera className="w-3.5 h-3.5" />
                                      <span>Camera</span>
                                    </button>
                                  </>
                                )}
                                {handleDeleteSettledReceipt && (
                                  <button
                                    type="button"
                                    onClick={() => setConfirmDeleteReceipt(true)}
                                    disabled={submitting}
                                    className="h-9 sm:h-auto px-2.5 sm:py-1 rounded border border-rose-500/35 bg-rose-500/10 hover:bg-rose-500/20 text-rose-600 dark:text-rose-400 text-[11px] font-semibold inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                                    title="Delete uploaded settlement receipt (Administrator only)"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                    <span>Delete</span>
                                  </button>
                                )}
                              </div>
                            ) : (
                              <div className="flex items-center gap-1.5 shrink-0">
                                <button
                                  type="button"
                                  onClick={handleConfirmDeleteReceipt}
                                  disabled={submitting}
                                  className="h-9 sm:h-auto px-2.5 sm:py-1 rounded bg-rose-600 hover:bg-rose-700 text-white text-[11px] font-semibold inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                                >
                                  {submitting ? (
                                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                  ) : (
                                    <Trash2 className="w-3.5 h-3.5" />
                                  )}
                                  <span>Confirm Delete</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmDeleteReceipt(false)}
                                  disabled={submitting}
                                  className="h-9 sm:h-auto px-2.5 sm:py-1 rounded border border-outline bg-surface-container-low hover:bg-surface-container-high text-[11px] font-semibold text-on-surface cursor-pointer transition-colors disabled:opacity-50"
                                >
                                  Cancel
                                </button>
                              </div>
                            )}
                          </div>
                        ) : (
                          <div
                            onDragOver={(e) => {
                              e.preventDefault();
                              setIsDraggingFile(true);
                            }}
                            onDragLeave={() => setIsDraggingFile(false)}
                            onDrop={(e) => {
                              e.preventDefault();
                              setIsDraggingFile(false);
                              handleReceiptSelected(e.dataTransfer.files?.[0]);
                            }}
                            className={`flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 p-2.5 rounded border border-dashed transition-colors ${isDraggingFile
                              ? 'border-teal-500 bg-teal-500/10'
                              : 'border-outline bg-surface-container'
                              }`}
                          >
                            <span className="text-[11px] text-on-surface-variant hidden sm:inline">
                              Select an image or capture with live camera
                            </span>
                            <div className="grid grid-cols-2 sm:flex items-center gap-2 w-full sm:w-auto shrink-0">
                              <button
                                type="button"
                                onClick={() => fileInputRef.current?.click()}
                                disabled={submitting}
                                className="h-10 sm:h-auto px-3 sm:px-2.5 sm:py-1.5 rounded border border-outline bg-surface-container-low hover:bg-surface-container-high text-xs font-semibold text-on-surface inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50"
                              >
                                <Upload className="w-3.5 h-3.5 text-primary" />
                                <span>Select Image</span>
                              </button>
                              <button
                                type="button"
                                onClick={handleOpenLiveCamera}
                                disabled={submitting}
                                className="h-10 sm:h-auto px-3 sm:px-2.5 sm:py-1.5 rounded border border-emerald-500/35 bg-emerald-500/10 hover:bg-emerald-500/20 text-xs font-semibold text-emerald-700 dark:text-emerald-300 inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50"
                              >
                                <Camera className="w-3.5 h-3.5" />
                                <span>Camera</span>
                              </button>
                            </div>
                          </div>
                        )
                      ) : (
                        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 p-2.5 sm:p-2 rounded bg-surface-container border border-emerald-500/40">
                          <div className="min-w-0">
                            <p
                              className="text-xs font-semibold text-on-surface truncate"
                              title={receiptFile.name}
                            >
                              {receiptFile.name}
                            </p>
                            <p className="text-[10px] text-on-surface-variant">
                              {(receiptFile.size / 1024).toFixed(1)} KB
                            </p>
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
                            {isAlreadySettled && isAdmin && handleUploadSettledReceipt && (
                              <button
                                type="button"
                                onClick={handleSubmitSettledReceiptUpload}
                                disabled={submitting}
                                className="flex-1 sm:flex-none h-9 sm:h-auto px-3 sm:px-2.5 sm:py-1 rounded bg-teal-600 hover:bg-teal-700 text-white text-[11px] font-semibold inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                              >
                                {submitting ? (
                                  <Loader2 className="w-3.5 h-3.5 sm:w-3 sm:h-3 animate-spin" />
                                ) : (
                                  <Upload className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                                )}
                                <span>Save Receipt</span>
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={handleOpenLiveCamera}
                              disabled={submitting}
                              className="flex-1 sm:flex-none h-9 sm:h-auto px-2.5 sm:px-2 sm:py-1 rounded border border-emerald-500/30 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 text-[11px] font-semibold inline-flex items-center justify-center gap-1 cursor-pointer transition-colors disabled:opacity-50"
                              title="Retake with camera"
                            >
                              <Camera className="w-3.5 h-3.5 sm:w-3 sm:h-3" />
                              <span>Camera</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => fileInputRef.current?.click()}
                              disabled={submitting}
                              className="flex-1 sm:flex-none h-9 sm:h-auto px-2.5 sm:px-2 sm:py-1 rounded border border-outline bg-surface-container-low hover:bg-surface-container-high text-[11px] font-semibold text-on-surface cursor-pointer transition-colors disabled:opacity-50"
                            >
                              Change
                            </button>
                            <button
                              type="button"
                              onClick={handleClearReceipt}
                              disabled={submitting}
                              className="h-9 w-9 sm:h-auto sm:w-auto sm:p-1 rounded border border-rose-500/30 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 inline-flex items-center justify-center cursor-pointer transition-colors disabled:opacity-50"
                              title="Clear selected receipt image"
                            >
                              <Trash2 className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                            </button>
                          </div>
                        </div>
                      )}

                      {receiptError && (
                        <div className="p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-[11px] flex items-center gap-1.5">
                          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                          <span>{receiptError}</span>
                        </div>
                      )}
                    </div>
                  </Can>
                )}

                {/* 4. ADMINISTRATOR REVERT PAYMENT (RETURN TO WAITING IN CO) */}
                {showRevertPaymentBlock && (
                  <Can permission="finance.revert_bundle_payment">
                    <div className="p-3 rounded border border-amber-500/35 bg-amber-500/5 space-y-2">
                      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                        <div>
                          <div className="text-xs font-bold text-on-surface flex items-center gap-1.5">
                            <RotateCcw className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                            <span>Revert Settlement Status</span>
                          </div>

                        </div>
                        {!confirmRevertPayment && (
                          <button
                            type="button"
                            onClick={() => {
                              setConfirmRevertPayment(true);
                              setRevertError(null);
                            }}
                            disabled={submitting}
                            className="h-9 sm:h-auto px-3 sm:py-1.5 rounded border border-amber-500/45 bg-amber-500/15 hover:bg-amber-500/25 text-amber-800 dark:text-amber-300 text-xs font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50 shrink-0"
                          >
                            <RotateCcw className="w-3.5 h-3.5" />
                            <span>Revert to Waiting in CO</span>
                          </button>
                        )}
                      </div>

                      {confirmRevertPayment && (
                        <div className="pt-2 border-t border-amber-500/25 space-y-2">
                          <input
                            type="text"
                            value={revertReason}
                            onChange={(e) => setRevertReason(e.target.value)}
                            disabled={submitting}
                            placeholder="Reason for reverting (optional)..."
                            className="w-full bg-surface-container border border-outline text-on-surface rounded px-2.5 py-1.5 text-xs focus:ring-1 focus:ring-amber-500 focus:border-amber-500 outline-none"
                          />
                          <div className="flex items-center justify-end gap-2">
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmRevertPayment(false);
                                setRevertReason('');
                                setRevertError(null);
                              }}
                              disabled={submitting}
                              className="h-9 sm:h-auto px-3 sm:py-1 rounded border border-outline bg-surface-container-low hover:bg-surface-container-high text-[11px] font-semibold text-on-surface cursor-pointer transition-colors disabled:opacity-50"
                            >
                              Cancel
                            </button>
                            <button
                              type="button"
                              onClick={handleConfirmRevertPayment}
                              disabled={submitting}
                              className="h-9 sm:h-auto px-3 sm:py-1 rounded bg-rose-600 hover:bg-rose-700 text-white text-[11px] font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50"
                            >
                              {submitting ? (
                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              ) : (
                                <RotateCcw className="w-3.5 h-3.5" />
                              )}
                              <span>Confirm Revert to Waiting in CO</span>
                            </button>
                          </div>
                        </div>
                      )}

                      {revertError && (
                        <div className="p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-[11px] flex items-center gap-1.5">
                          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                          <span>{revertError}</span>
                        </div>
                      )}
                    </div>
                  </Can>
                )}
              </div>
            )}

            {hasUploadedBillSide && activeReceiptPreviewUrl && (
              <div className="space-y-2.5 md:sticky md:top-0">
                <div className="relative rounded border border-outline-variant bg-surface overflow-hidden">
                  {receiptImgLoading && (
                    <div className="h-52 flex flex-col items-center justify-center gap-2 text-on-surface-variant text-xs">
                      <Loader2 className="w-6 h-6 animate-spin text-teal-600 dark:text-teal-400" />
                      <span>Loading signed receipt...</span>
                    </div>
                  )}
                  <img
                    src={activeReceiptPreviewUrl}
                    alt="Signed receipt"
                    onLoad={() => setReceiptImgLoading(false)}
                    onError={() => setReceiptImgLoading(false)}
                    onClick={() => setShowReceiptZoom(true)}
                    title="Click to zoom / print"
                    className={`w-full max-h-[420px] object-contain cursor-pointer ${receiptImgLoading ? 'hidden' : 'block'}`}
                  />
                </div>
                {!enableManualUpload && isAlreadySettled && existingReceiptUrl && (
                  <div className="p-3 rounded border border-teal-500/30 bg-teal-500/5 space-y-2">
                    <div className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        onClick={handleDownloadSignedReceiptPdf}
                        disabled={downloadingSignedReceipt || printingSignedReceipt}
                        className="h-9 px-3 rounded bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold inline-flex items-center justify-center gap-1.5 shadow-xs cursor-pointer transition-colors disabled:opacity-50"
                        title="Download Digital Signed Receipt as PDF (top half of A4)"
                      >
                        {downloadingSignedReceipt ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Download className="w-3.5 h-3.5" />
                        )}
                        <span>{downloadingSignedReceipt ? 'Saving...' : 'Download PDF'}</span>
                      </button>
                      <button
                        type="button"
                        onClick={handlePrintSignedReceipt}
                        disabled={printingSignedReceipt || downloadingSignedReceipt}
                        className="h-9 px-3 rounded bg-primary hover:bg-primary/90 text-on-primary text-xs font-semibold inline-flex items-center justify-center gap-1.5 shadow-xs cursor-pointer transition-colors disabled:opacity-50"
                        title="Print Digital Signed Receipt (top half of A4)"
                      >
                        {printingSignedReceipt ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Printer className="w-3.5 h-3.5" />
                        )}
                        <span>{printingSignedReceipt ? 'Printing...' : 'Print'}</span>
                      </button>
                    </div>
                    {/* <button
                      type="button"
                      onClick={handleDownloadSignedReceiptImage}
                      disabled={downloadingSignedReceipt || printingSignedReceipt}
                      className="w-full h-8 px-3 rounded border border-teal-500/40 bg-teal-500/10 hover:bg-teal-500/20 text-teal-700 dark:text-teal-300 text-[11px] font-semibold inline-flex items-center justify-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50"
                      title="Download Original Signed Receipt Image"
                    >
                      <Download className="w-3 h-3" />
                      <span>Download Image</span>
                    </button> */}
                    {signedReceiptError && (
                      <div className="w-full p-2 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-[11px] flex items-center gap-1.5">
                        <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                        <span>{signedReceiptError}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Error message */}
          {errorMessage && (
            <div className="p-3 rounded bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-xs flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{errorMessage}</span>
            </div>
          )}

          {/* Actions (Sticky bottom bar on mobile for single-thumb confirmation) */}
          <div className="sticky -bottom-4 sm:static bg-surface-container -mx-4 px-4 py-3 sm:mx-0 sm:px-0 sm:pt-3 sm:pb-0 border-t border-outline-variant flex items-center justify-end gap-2 sm:gap-2.5">
            <button
              type="button"
              onClick={handleClose}
              disabled={submitting}
              className="px-4 h-11 sm:h-auto sm:py-2 rounded border border-outline text-xs font-semibold text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer disabled:opacity-50 shrink-0"
            >
              {isAlreadySettled ? 'Close' : 'Cancel'}
            </button>
            {isAlreadySettled ? (
              isAdmin && receiptFile && handleUploadSettledReceipt ? (
                <Can permission="finance.single_payment_process">
                  <button
                    type="button"
                    onClick={handleSubmitSettledReceiptUpload}
                    disabled={submitting}
                    className="flex-1 sm:flex-none px-4 h-11 sm:h-auto sm:py-2 rounded bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold flex items-center justify-center gap-1.5 transition-all shadow-sm hover:shadow cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {submitting ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        <span>Uploading...</span>
                      </>
                    ) : (
                      <>
                        <Upload className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                        <span>Upload Receipt</span>
                      </>
                    )}
                  </button>
                </Can>
              ) : (
                <span className="px-4 h-11 sm:h-auto sm:py-2 rounded bg-teal-500/15 text-teal-700 dark:text-teal-300 border border-teal-500/30 text-xs font-semibold inline-flex items-center justify-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                  <span>Settled (KD {targetAmount.toFixed(3)})</span>
                </span>
              )
            ) : (
              <Can permission="finance.single_payment_process">
                <button
                  type="button"
                  onClick={() => {
                    if (!canConfirmSettlement) return;
                    handleProcessPayment(
                      receiptFile,
                      useOtpFlow ? cleanOtpDigits : undefined,
                      effectiveCollectorId
                    );
                  }}
                  disabled={!canConfirmSettlement}
                  title={
                    !canPayThisClaim
                      ? claimItem?.payment_access_reason || 'Assigned to another Cash Office'
                      : !collectorSatisfied
                        ? 'Please select a receiving Technician or Office Admin from the same department'
                        : !collectorSignatureValid
                          ? 'Selected technician must have a verified digital signature'
                          : !otpSatisfied
                            ? 'Enter the live OTP shown on the technician Payment page'
                            : !receiptFileSatisfied
                              ? 'Please upload the signed payment receipt image first'
                              : 'Confirm Cash Settlement'
                  }
                  className="flex-1 sm:flex-none px-4 h-11 sm:h-auto sm:py-2 rounded bg-teal-600 hover:bg-teal-700 text-white text-xs font-semibold flex items-center justify-center gap-1.5 transition-all shadow-sm hover:shadow cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {submitting ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Settling...</span>
                    </>
                  ) : (
                    <>
                      <Banknote className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                      <span>Confirm Settlement (KD {targetAmount.toFixed(3)})</span>
                    </>
                  )}
                </button>
              </Can>
            )}
          </div>
        </div>
      </div>

      {/* LIVE CAMERA MODAL (In-tab live camera on mobile & desktop, with device fallback) */}
      <LiveCameraModal
        isOpen={isCameraModalOpen}
        initialMode="photo"
        photoOnly={true}
        onNativeFallback={() => cameraInputRef.current?.click()}
        onClose={() => setIsCameraModalOpen(false)}
        onCapture={(capturedFile) => {
          handleReceiptSelected(capturedFile);
          setIsCameraModalOpen(false);
        }}
      />

      {/* ENLARGED WORKER PHOTO LIGHTBOX MODAL */}
      {showPhotoZoom && workerImage && (
        <div
          className="fixed inset-0 z-60 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 animate-in fade-in-50 duration-150"
          onClick={() => setShowPhotoZoom(false)}
        >
          <div
            className="bg-surface-container rounded border border-outline-variant max-w-sm w-full p-4 space-y-3 shadow-2xl relative animate-in zoom-in-95 duration-150"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between pb-2 border-b border-outline-variant">
              <div className="flex items-center gap-2">
                <UserCheck className="w-4 h-4 text-teal-600 dark:text-teal-400" />
                <span className="text-xs font-bold text-on-surface">{workerName}</span>
              </div>
              <button
                type="button"
                onClick={() => setShowPhotoZoom(false)}
                className="p-1 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="w-full aspect-square rounded overflow-hidden bg-black/20 border border-outline-variant flex items-center justify-center">
              <img
                src={workerImage}
                alt={workerName}
                className="w-full h-full object-cover"
              />
            </div>

            <div className="text-center pt-1 space-y-0.5">
              <p className="text-xs font-bold text-on-surface">{workerName}</p>
              <p className="text-[11px] text-teal-600 dark:text-teal-400 font-bold pt-1">
                Cash Settlement: KD {targetAmount.toFixed(3)}
              </p>
            </div>

            <button
              type="button"
              onClick={() => setShowPhotoZoom(false)}
              className="w-full py-2 rounded bg-surface-container-high hover:bg-surface-container-highest text-xs font-semibold text-on-surface transition-colors cursor-pointer"
            >
              Close Preview
            </button>
          </div>
        </div>
      )}

      {/* ENLARGED UPLOADED RECEIPT LIGHTBOX */}
      <ZoomableLightbox
        media={
          showReceiptZoom && activeReceiptPreviewUrl
            ? {
              url: activeReceiptPreviewUrl,
              title: receiptFile?.name || `Signed Settlement Receipt • ${slipDetails.serialNo}`,
            }
            : null
        }
        onClose={() => setShowReceiptZoom(false)}
        zIndexClass="z-[70]"
      />
    </>
  );
};
