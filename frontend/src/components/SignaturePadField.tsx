import React, { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Camera,
  Check,
  CheckCircle2,
  Clock,
  ImagePlus,
  Loader2,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { getMediaUrl } from '../utils/media';
import { LiveCameraModal } from './LiveCameraModal';

interface SignaturePadFieldProps {
  label?: string;
  existingSignatureUrl?: string | null;
  hasSignature?: boolean;
  signatureVerified?: boolean;
  signatureVerifiedByName?: string | null;
  disabled?: boolean;
  saving?: boolean;
  compact?: boolean;
  saveButtonLabel?: string;
  onSave?: (payload: { signatureFile: File }) => Promise<void> | void;
  onDelete?: () => Promise<void> | void;
  onFileSelect?: (file: File | null) => void;
}

const VALID_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
]);

/**
 * Signature image upload & preview component.
 * Accepts uploaded signature images (PNG/JPG/WEBP) stored directly on CustomUser.signature.
 * Digital canvas drawing is intentionally disallowed.
 */
export const SignaturePadField: React.FC<SignaturePadFieldProps> = ({
  label = 'Stored Cash Receipt Signature Image',
  existingSignatureUrl,
  hasSignature = false,
  signatureVerified = false,
  signatureVerifiedByName = null,
  disabled = false,
  saving = false,
  compact = false,
  saveButtonLabel = 'Upload Signature Image',
  onSave,
  onDelete,
  onFileSelect,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const cameraInputRef = useRef<HTMLInputElement | null>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [localPreviewUrl, setLocalPreviewUrl] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [isCameraOpen, setIsCameraOpen] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
    };
  }, [localPreviewUrl]);

  const handleFileChosen = (file: File | null | undefined) => {
    if (!file) return;
    const isImage =
      VALID_IMAGE_TYPES.has(file.type.toLowerCase()) ||
      /\.(png|jpe?g|webp)$/i.test(file.name || '');
    if (!isImage) {
      setErrorMsg('Please select a valid image file (PNG, JPG, JPEG, or WEBP).');
      return;
    }
    setErrorMsg(null);
    if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
    const preview = URL.createObjectURL(file);
    setSelectedFile(file);
    setLocalPreviewUrl(preview);
    if (onFileSelect) onFileSelect(file);
  };

  const clearSelectedFile = () => {
    if (localPreviewUrl) URL.revokeObjectURL(localPreviewUrl);
    setSelectedFile(null);
    setLocalPreviewUrl(null);
    setErrorMsg(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (cameraInputRef.current) cameraInputRef.current.value = '';
    if (onFileSelect) onFileSelect(null);
  };

  const handleOpenCamera = () => {
    if (disabled || saving) return;
    if (
      typeof navigator !== 'undefined' &&
      typeof navigator.mediaDevices?.getUserMedia === 'function'
    ) {
      setIsCameraOpen(true);
    } else if (cameraInputRef.current) {
      cameraInputRef.current.click();
    }
  };

  const handleConfirmSave = async () => {
    if (!selectedFile) {
      setErrorMsg('Please select a signature image file first.');
      return;
    }
    setErrorMsg(null);
    if (onSave) {
      await onSave({ signatureFile: selectedFile });
      clearSelectedFile();
    }
  };

  const resolvedServerUrl = existingSignatureUrl ? getMediaUrl(existingSignatureUrl) : null;
  const activePreviewUrl = localPreviewUrl || resolvedServerUrl;

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-on-surface-variant">
          {label}
        </span>

        {hasSignature && resolvedServerUrl ? (
          signatureVerified ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border border-emerald-500/25 text-[10px] font-semibold">
              <CheckCircle2 className="w-3 h-3" />
              Verified{signatureVerifiedByName ? ` by ${signatureVerifiedByName}` : ''}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/10 text-amber-700 dark:text-amber-400 border border-amber-500/25 text-[10px] font-semibold">
              <Clock className="w-3 h-3" />
              Pending Admin Verification
            </span>
          )
        ) : (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-surface-container-high text-on-surface-variant border border-outline-variant text-[10px] font-semibold">
            Not Uploaded
          </span>
        )}
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        disabled={disabled || saving}
        onChange={(e) => handleFileChosen(e.target.files?.[0])}
        className="hidden"
      />
      <input
        ref={cameraInputRef}
        type="file"
        accept="image/*"
        capture="environment"
        disabled={disabled || saving}
        onChange={(e) => handleFileChosen(e.target.files?.[0])}
        className="hidden"
      />

      <div className="rounded border border-outline-variant bg-surface-container p-3 space-y-3">
        {activePreviewUrl ? (
          <div className="space-y-2">
            <div
              className={`${compact ? 'h-24' : 'h-32'} rounded border border-outline-variant bg-white flex items-center justify-center p-3 overflow-hidden relative`}
            >
              <img
                src={activePreviewUrl}
                alt={label}
                className="max-h-full max-w-full object-contain"
              />
            </div>

            {selectedFile && (
              <div className="px-2.5 py-1.5 rounded bg-surface-container-low border border-outline-variant text-[11px] flex items-center justify-between gap-2">
                <span className="truncate font-medium text-on-surface">{selectedFile.name}</span>
                <span className="shrink-0 text-on-surface-variant tabular-nums">
                  {(selectedFile.size / 1024).toFixed(1)} KB
                </span>
              </div>
            )}
          </div>
        ) : (
          <div
            role="button"
            tabIndex={disabled || saving ? -1 : 0}
            onDragOver={(e) => {
              if (disabled || saving) return;
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              if (disabled || saving) return;
              e.preventDefault();
              setIsDragging(false);
              handleFileChosen(e.dataTransfer.files?.[0]);
            }}
            onClick={() => !disabled && !saving && fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (!disabled && !saving && (e.key === 'Enter' || e.key === ' ')) {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            className={`${compact ? 'h-24' : 'h-28'} rounded border border-dashed flex flex-col items-center justify-center gap-1.5 text-center px-3 transition-colors ${
              disabled || saving
                ? 'border-outline-variant bg-surface-container-low opacity-60 cursor-not-allowed'
                : isDragging
                  ? 'border-primary bg-primary/5 cursor-pointer'
                  : 'border-outline-variant bg-surface-container-low/60 hover:bg-surface-container-low hover:border-outline cursor-pointer'
            }`}
          >
            <div className="w-7 h-7 rounded bg-surface-container border border-outline-variant flex items-center justify-center text-primary">
              <ImagePlus className="w-4 h-4" />
            </div>
            <div className="text-xs font-medium text-on-surface">
              Drop signature image or click to browse
            </div>
            <div className="text-[11px] text-on-surface-variant">
              PNG, JPG or WEBP image file
            </div>
          </div>
        )}

        {errorMsg && (
          <div className="px-2.5 py-1.5 rounded bg-error-container text-on-error-container text-[11px] font-medium flex items-center gap-1.5">
            <AlertCircle className="w-3.5 h-3.5 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {!disabled && (
          selectedFile && onSave ? (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={clearSelectedFile}
                  disabled={saving}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface-variant hover:text-on-surface text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                  <span>Clear</span>
                </button>
                <button
                  type="button"
                  onClick={handleOpenCamera}
                  disabled={saving}
                  title="Retake with camera scanner"
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <Camera className="w-3.5 h-3.5 text-on-surface-variant" />
                  <span>Retake</span>
                </button>
              </div>

              <button
                type="button"
                onClick={handleConfirmSave}
                disabled={disabled || saving}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded bg-primary hover:bg-primary-container text-on-primary text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
              >
                {saving ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Check className="w-3.5 h-3.5" />
                )}
                <span>{saving ? 'Uploading...' : saveButtonLabel}</span>
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <button
                type="button"
                onClick={handleOpenCamera}
                disabled={disabled || saving}
                title="Capture live signature photo using scanner frame"
                className={`flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer ${
                  !activePreviewUrl
                    ? 'bg-primary hover:bg-primary-container text-on-primary'
                    : 'border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface'
                }`}
              >
                <Camera className="w-3.5 h-3.5 shrink-0" />
                <span>Camera Scan</span>
              </button>

              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={disabled || saving}
                className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
              >
                {activePreviewUrl ? (
                  <RefreshCw className="w-3.5 h-3.5 shrink-0 text-on-surface-variant" />
                ) : (
                  <Upload className="w-3.5 h-3.5 shrink-0 text-on-surface-variant" />
                )}
                <span>{activePreviewUrl ? 'Replace File' : 'Browse Image'}</span>
              </button>

              {selectedFile && !onSave && (
                <button
                  type="button"
                  onClick={clearSelectedFile}
                  disabled={saving}
                  title="Clear selected file"
                  className="inline-flex items-center justify-center gap-1 px-2.5 py-2 rounded border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface-variant hover:text-on-surface text-xs font-medium whitespace-nowrap transition-colors cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                  <span>Clear</span>
                </button>
              )}

              {onDelete && resolvedServerUrl && !selectedFile && (
                <button
                  type="button"
                  onClick={onDelete}
                  disabled={saving}
                  title="Remove stored signature"
                  className="inline-flex items-center justify-center gap-1 px-2.5 py-2 rounded border border-outline-variant bg-surface-container hover:bg-error-container text-error hover:text-on-error-container hover:border-error-container text-xs font-medium whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Remove</span>
                </button>
              )}
            </div>
          )
        )}
      </div>

      <LiveCameraModal
        isOpen={isCameraOpen}
        initialMode="photo"
        photoOnly={true}
        scannerGuide="signature"
        onNativeFallback={() => cameraInputRef.current?.click()}
        onClose={() => setIsCameraOpen(false)}
        onCapture={(capturedFile) => {
          handleFileChosen(capturedFile);
          setIsCameraOpen(false);
        }}
      />
    </div>
  );
};
