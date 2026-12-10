import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Film,
  Upload,
  X,
} from 'lucide-react';
import type { RootState } from '../store';
import { setCredentials } from '../store/authSlice';
import { SignaturePadField } from './SignaturePadField';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const isOlderThan60Days = (dateStr?: string | null) => {
  if (!dateStr) return true;
  const updatedTime = new Date(dateStr).getTime();
  if (isNaN(updatedTime)) return true;
  return Date.now() - updatedTime > 60 * 24 * 60 * 60 * 1000;
};

/**
 * Dismissible priority signature upload modal when missing, and a minimal
 * warning toast while uploaded signature is pending Administrator approval.
 */
export const SignatureCompletionModal: React.FC = () => {
  const dispatch = useDispatch();
  const { token, user, permissions, accessibleStores } = useSelector(
    (state: RootState) => state.auth
  );

  const [dismissed, setDismissed] = useState(false);
  const [toastDismissed, setToastDismissed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [demoGifFailed, setDemoGifFailed] = useState(false);
  const lastFocusSyncRef = useRef<number>(0);

  // Reset session dismissal on account change / fresh sign-in
  useEffect(() => {
    setDismissed(false);
    setToastDismissed(false);
    setDemoGifFailed(false);
  }, [token, user?.user_id]);

  const rawRole = (
    typeof user?.role === 'string'
      ? user.role
      : ((user?.role as any)?.role_name || '')
  )
    .toLowerCase()
    .trim();

  const isAdminUser = Boolean(
    user?.is_superuser || rawRole === 'administrator' || rawRole === 'admin'
  );

  const isWorkerRole =
    rawRole.includes('technician') ||
    rawRole.includes('worker') ||
    rawRole.includes('office admin') ||
    permissions.some((p) => p.toLowerCase().endsWith('can_view_worker_payments'));

  const isCashOfficerRole =
    rawRole.includes('cash office') ||
    rawRole.includes('cash officer') ||
    rawRole.includes('cashier') ||
    permissions.some((p) => p.toLowerCase().endsWith('single_payment_process'));

  const requiresVerifiedSignature = Boolean(
    token && user && user.active && !isAdminUser && (isWorkerRole || isCashOfficerRole)
  );

  const isProfileBlocking = Boolean(
    user &&
    (!user.employee_no ||
      !user.full_name ||
      !user.phone ||
      !user.whatsapp_number ||
      !user.profile_image ||
      isOlderThan60Days((user as any).profile_updated_at))
  );
  const managedStore = user?.managed_store;
  const isStoreBlocking = Boolean(
    managedStore &&
    (!managedStore.phone ||
      !managedStore.whatsapp_number ||
      !managedStore.address ||
      !managedStore.longitude ||
      !managedStore.latitude ||
      isOlderThan60Days((managedStore as any).store_updated_at))
  );

  const hasSig = Boolean(user?.has_signature && user?.signature);
  const isSigVerified = Boolean(hasSig && user?.signature_verified);

  const canPrompt =
    requiresVerifiedSignature &&
    !isSigVerified &&
    !isProfileBlocking &&
    !isStoreBlocking;

  // Full modal only when no signature has been uploaded yet
  const shouldShowUploadModal = canPrompt && !hasSig && !dismissed;
  // Minimal warning toast while uploaded signature awaits Admin approval
  const shouldShowPendingToast = canPrompt && hasSig && !toastDismissed;

  useEffect(() => {
    setErrorMsg(null);
    setInfoMsg(null);
  }, [user?.signature_verified, user?.has_signature]);

  useEffect(() => {
    if (!shouldShowUploadModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !saving) setDismissed(true);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [shouldShowUploadModal, saving]);

  const syncApprovalStatus = useCallback(async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/accounts/profile/`, {
        headers: { Authorization: `Token ${token}` },
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data?.user) {
        dispatch(
          setCredentials({
            token,
            user: data.user,
            permissions: data.permissions || permissions,
            accessibleStores: data.accessible_stores || accessibleStores,
          })
        );
      }
    } catch {
      // Ignore silent background sync errors
    }
  }, [token, dispatch, permissions, accessibleStores]);

  // Quietly clear toast on tab focus/resume once an Admin approves the signature
  useEffect(() => {
    if (!canPrompt || !hasSig) return;
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - lastFocusSyncRef.current < 30000) return;
      lastFocusSyncRef.current = now;
      syncApprovalStatus();
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    return () => {
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
    };
  }, [canPrompt, hasSig, syncApprovalStatus]);

  if ((!shouldShowUploadModal && !shouldShowPendingToast) || !user) return null;

  const handleClose = () => {
    if (!saving) setDismissed(true);
  };

  const handleUploadSignature = async ({ signatureFile }: { signatureFile: File }) => {
    if (!token) return;
    setSaving(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      const fd = new FormData();
      fd.append('signature', signatureFile);
      const res = await fetch(`${API_URL}/accounts/profile/signature/`, {
        method: 'POST',
        headers: { Authorization: `Token ${token}` },
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || 'Failed to upload signature image.');
      }
      dispatch(
        setCredentials({
          token,
          user: data.user
            ? data.user
            : {
              ...user,
              has_signature: Boolean(data.has_signature),
              signature: data.signature || null,
              signature_verified: Boolean(data.signature_verified),
              signature_status: data.signature_status || 'pending_verification',
            },
          permissions,
          accessibleStores,
        })
      );
      setToastDismissed(false);
    } catch (err: any) {
      setErrorMsg(err?.message || 'Error uploading signature image.');
    } finally {
      setSaving(false);
    }
  };

  if (shouldShowPendingToast) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="fixed top-14 inset-x-3 sm:top-auto sm:bottom-4 sm:left-auto sm:right-4 sm:max-w-sm z-[55]"
      >
        <div className="mt-3 animate-bounce bg-surface-container border border-outline-variant border-l-4 border-l-amber-500 rounded shadow-lg px-3 py-2.5 flex items-center justify-between gap-2.5 text-xs">
          <div className="flex items-center gap-2 min-w-0">
            <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0" />
            <span className="font-medium text-on-surface truncate">
              Signature pending Admin verification
            </span>
          </div>
          <button
            type="button"
            onClick={() => setToastDismissed(true)}
            aria-label="Dismiss warning"
            className="p-0.5 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high cursor-pointer shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4 overflow-y-auto">
      <div
        className="fixed inset-0 bg-black/60 backdrop-blur-xs"
        onClick={handleClose}
      />

      <div
        className="relative w-full max-w-md bg-surface-container border border-outline-variant rounded shadow-2xl overflow-hidden z-10 my-auto flex flex-col max-h-[92dvh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Minimal Header */}
        <div className="shrink-0 px-4 py-3 border-b border-outline-variant bg-surface flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Upload className="w-4 h-4 text-primary shrink-0" />
            <h3 className="text-sm font-bold text-on-surface truncate">
              Upload Signature Image
            </h3>
          </div>
          <button
            type="button"
            onClick={handleClose}
            disabled={saving}
            aria-label="Close popup"
            className="p-1 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high cursor-pointer disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3 text-xs flex-1 overflow-y-auto">
          {/* Signature Demo GIF (tight center crop trims top/bottom dark bars for compact, high-visibility view) */}
          {!demoGifFailed ? (
            <div className="mx-auto w-full max-w-[264px] sm:max-w-[282px] aspect-[6/5] rounded border border-outline-variant bg-surface overflow-hidden shadow-xs">
              <img
                src={`${import.meta.env.BASE_URL}sig.gif`}
                alt="Signature capture guide"
                onError={(e) => {
                  const target = e.currentTarget;
                  if (
                    target.getAttribute('data-fallback-tried') !== '1' &&
                    import.meta.env.BASE_URL !== '/'
                  ) {
                    target.setAttribute('data-fallback-tried', '1');
                    target.src = '/sig.gif';
                    return;
                  }
                  setDemoGifFailed(true);
                }}
                className="w-full h-full object-cover object-[50%_51.5%]"
              />
            </div>
          ) : (
            <div className="h-24 rounded border border-dashed border-outline-variant bg-surface flex flex-col items-center justify-center gap-1 text-center px-3">
              <Film className="w-5 h-5 text-primary opacity-75" />
              <span className="text-[11px] font-semibold text-on-surface">
                Demo GIF Placeholder
              </span>
              <span className="text-[10px] text-on-surface-variant">
                Add <code>public/sig.gif</code>
              </span>
            </div>
          )}

          {errorMsg && (
            <div className="p-2 rounded border border-error/30 bg-error/10 text-error flex items-center gap-1.5 font-medium">
              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          {infoMsg && (
            <div className="p-2 rounded border border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 flex items-center gap-1.5 font-medium">
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              <span>{infoMsg}</span>
            </div>
          )}

          <SignaturePadField
            label="Signature Image"
            existingSignatureUrl={user.signature || null}
            hasSignature={hasSig}
            signatureVerified={isSigVerified}
            saving={saving}
            compact
            saveButtonLabel={hasSig ? 'Replace Image' : 'Upload Signature'}
            onSave={handleUploadSignature}
          />
        </div>


      </div>
    </div>
  );
};
