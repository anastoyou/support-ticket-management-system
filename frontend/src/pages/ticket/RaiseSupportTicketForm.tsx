import React, { useState, useMemo, useRef, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { FileText, Plus, Loader2, X, Upload, Trash2, Image as ImageIcon, AlertCircle, Headphones, Camera, Video, RotateCcw, RotateCw, RefreshCw, Siren } from 'lucide-react';
import { API_URL, RotatableVideoPlayer, rotateImageFile } from './TicketsTypesAndComponents';
import { VoiceRecorder } from '@/components/VoiceRecorder';
import { LiveCameraModal } from '@/components/LiveCameraModal';
import { SearchableSelect } from '@/components/SearchableSelect';
import { shrinkImage } from '@/utils/shrinkImage';
import { uploadTicketMedia, type MediaUpload } from '@/utils/offlineUploadQueue';
import Can from '@/hooks/Can';
import { usePermission } from '@/hooks/usePermission';

/** Current local time as a value for <input type="datetime-local">. */
const nowLocalInputValue = () => {
    const d = new Date();
    d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    return d.toISOString().slice(0, 16);
};

/**
 * Copies a picked file into memory. Phones can withdraw access to a picked photo or video at any
 * time; finding that out before the ticket is created lets the user pick it again.
 */
const readPickedFile = async (file: File): Promise<File> => {
    try {
        return new File([await file.arrayBuffer()], file.name, { type: file.type, lastModified: file.lastModified });
    } catch (err) {
        console.error('Could not read picked file:', file.name, err);
        throw new Error(`"${file.name}" can no longer be read from this device. Remove it, attach it again, then submit.`);
    }
};

const inputCls ="w-full bg-surface-container border border-outline-variant text-on-surface text-xs rounded px-3 py-2 focus:outline-none focus:border-primary disabled:opacity-50 disabled:cursor-not-allowed transition-colors placeholder:text-on-surface-variant/60";

interface CreateTicketAttachment {
    id: string;
    file: File;
    rotation: number;
    previewUrl: string;
    isImg: boolean;
    isVid: boolean;
    isAudio: boolean;
}

interface CreateTicketModalProps {
    isOpen: boolean;
    onClose: () => void;
    /** `mediaWarning` is set when the ticket was created but some of its media is not uploaded yet. */
    onSuccess: (mediaWarning?: string) => void;
    token: string | null;
    user: any;
    stores: any[];
    departments: any[];
    availableDepartments: any[];
    natures: any[];
    canCreateAllDepts: boolean;
}

export const CreateTicketModal: React.FC<CreateTicketModalProps> = ({
    isOpen,
    onClose,
    onSuccess,
    token,
    user,
    stores,
    availableDepartments,
    natures,
    canCreateAllDepts
}) => {
    const userRoleName = useMemo(() => {
        return (
            (user?.role as any)?.role_name ||
            (user?.role as any)?.name ||
            (user?.role as string) ||
            (user as any)?.role_name ||
            (user as any)?.role_title ||
            ''
        ).toLowerCase().trim();
    }, [user]);

    const isTechnician = userRoleName.includes('technician');
    const [typeChoiceOpen, setTypeChoiceOpen] = useState(false);

    // Super admins (or users given the permission) may set the ticket created date.
    const { hasStrictPermission } = usePermission();
    const canChangeCreatedDate = hasStrictPermission('maintenance.can_change_ticket_created_date');
    const [createdDate, setCreatedDate] = useState(''); // '' = now

    const isAdminOrOfficeAdmin = useMemo(() => {
        return Boolean(
            (user as any)?.is_superuser ||
            (user as any)?.is_staff ||
            userRoleName.includes('admin') ||
            userRoleName.includes('administrator') ||
            userRoleName.includes('office admin') ||
            userRoleName.includes('office administrator')
        );
    }, [user, userRoleName]);

    const [createForm, setCreateForm] = useState({
        store_id: '',
        department_id: '',
        nature_id: '',
        title: '',
        description: ''
    });
    const [attachmentItems, setAttachmentItems] = useState<CreateTicketAttachment[]>([]);
    const [pendingOrientationQueue, setPendingOrientationQueue] = useState<CreateTicketAttachment[] | null>(null);
    const [isDragging, setIsDragging] = useState(false);
    const [actionLoading, setActionLoading] = useState(false);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);
    const [isRecordingPending, setIsRecordingPending] = useState(false);

    const [isCameraModalOpen, setIsCameraModalOpen] = useState(false);
    const [cameraModalMode, setCameraModalMode] = useState<'photo' | 'video'>('photo');

    const fileInputRef = useRef<HTMLInputElement>(null);
    const cameraPhotoInputRef = useRef<HTMLInputElement>(null);
    const cameraVideoInputRef = useRef<HTMLInputElement>(null);
    /** Goes up when the form is closed, so a submit still uploading does not clear the next ticket's form. */
    const formSession = useRef(0);

    // Prevent background page scrolling while modal is open
    React.useEffect(() => {
        if (!isOpen) return;
        const originalOverflow = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        return () => {
            document.body.style.overflow = (originalOverflow && originalOverflow !== 'hidden') ? originalOverflow : '';
        };
    }, [isOpen]);

    // Reset the form when the modal opens, and only then: the store and department lists can
    // arrive later, and must not clear what the user has already typed or attached.
    React.useEffect(() => {
        if (isOpen) {
            setCreateForm({
                store_id: '',
                department_id: '',
                nature_id: '',
                title: '',
                description: ''
            });
            attachmentItems.forEach(i => { try { URL.revokeObjectURL(i.previewUrl); } catch (_) { } });
            setAttachmentItems([]);
            setErrorMessage(null);
            setThrottleStatus(null);
            setCreatedDate('');
        }
    }, [isOpen]);

    // Preselect the store and department when there is only one to choose from
    React.useEffect(() => {
        if (!isOpen) return;
        setCreateForm(prev => ({
            ...prev,
            store_id: prev.store_id || (stores.length === 1 ? String(stores[0].store_id) : ''),
            department_id: prev.department_id || (availableDepartments.length === 1 ? String(availableDepartments[0].department_id) : ''),
        }));
    }, [isOpen, stores, availableDepartments]);

    const [localNatures, setLocalNatures] = useState<any[]>([]);
    const [loadingNatures, setLoadingNatures] = useState(false);
    const [throttleStatus, setThrottleStatus] = useState<{
        is_throttled: boolean;
        count: number;
        limit: number | null;
        store_name: string;
        department_name: string;
        pending_tickets: any[];
    } | null>(null);
    const [checkingThrottle, setCheckingThrottle] = useState(false);

    // Dynamic throttle check when store or department changes, or manually on refresh
    const fetchThrottleStatus = useCallback(async (storeId?: string, deptId?: string) => {
        const targetStore = storeId !== undefined ? storeId : createForm.store_id;
        const targetDept = deptId !== undefined ? deptId : createForm.department_id;

        if (!targetStore || !targetDept) {
            setThrottleStatus(null);
            setCheckingThrottle(false);
            return;
        }

        setCheckingThrottle(true);
        try {
            const res = await fetch(`${API_URL}/maintenance/ticket/check-throttle/?store_id=${targetStore}&department_id=${targetDept}`, {
                headers: token ? { Authorization: `Token ${token}` } : {}
            });
            if (res.ok) {
                const data = await res.json();
                if (data && typeof data.is_throttled === 'boolean') {
                    setThrottleStatus(data);
                }
            }
        } catch (err) {
            console.error('Failed to check throttle status:', err);
        } finally {
            setCheckingThrottle(false);
        }
    }, [createForm.store_id, createForm.department_id, token]);

    React.useEffect(() => {
        if (!createForm.store_id || !createForm.department_id) {
            setThrottleStatus(null);
            return;
        }
        fetchThrottleStatus(createForm.store_id, createForm.department_id);
    }, [createForm.store_id, createForm.department_id, fetchThrottleStatus]);

    // Fetch natures dynamically from API when department changes
    React.useEffect(() => {
        if (!createForm.department_id) {
            setLocalNatures([]);
            return;
        }
        setLoadingNatures(true);
        fetch(`${API_URL}/maintenance/worknature/?department=${createForm.department_id}&exclude_office=true`, {
            headers: token ? { Authorization: `Token ${token}` } : {}
        })
            .then(res => res.json())
            .then(data => {
                if (Array.isArray(data)) setLocalNatures(data);
                else if (data.results && Array.isArray(data.results)) setLocalNatures(data.results);
                else setLocalNatures([]);
            })
            .catch(err => {
                console.error(err);
                setLocalNatures([]);
            })
            .finally(() => setLoadingNatures(false));
    }, [createForm.department_id, token]);

    const isOfficeNature = useCallback((n: any): boolean => {
        if (!n) return false;
        const subDeptName = (
            n.sub_department?.sub_department_name ||
            n.sub_department_name ||
            (typeof n.sub_department === 'string' ? n.sub_department : '') ||
            ''
        ).toLowerCase().trim();
        if (subDeptName === 'office') return true;
        const natureName = (n.nature_name || '').toLowerCase().trim();
        if (natureName === 'office related' || natureName === 'office') return true;
        return false;
    }, []);

    const filteredNatures = useMemo(() => {
        return (localNatures || []).filter(n => !isOfficeNature(n));
    }, [localNatures, isOfficeNature]);

    const selectedNature = useMemo(() => {
        return filteredNatures.find(n => Number(n.nature_id) === Number(createForm.nature_id)) ||
            (natures || []).filter(n => !isOfficeNature(n)).find(n => Number(n.nature_id) === Number(createForm.nature_id));
    }, [filteredNatures, natures, createForm.nature_id, isOfficeNature]);

    const isMediaRequired = selectedNature ? (selectedNature.media_required !== false) : false;

    const handleFileSelect = (files: FileList | File[]) => {
        const newFiles = Array.from(files);
        if (newFiles.length === 0) return;

        const queueItems: CreateTicketAttachment[] = newFiles.map((file, idx) => {
            const mime = file.type || '';
            const ext = file.name.split('.').pop()?.toLowerCase() || '';
            const isImg = mime.startsWith('image/') || ['jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'bmp'].includes(ext);
            // .webm can be a camera video or a voice note: only the type tells them apart
            const isVid = mime.startsWith('video/') || (!mime.startsWith('audio/') && ['mp4', 'mov', 'avi', 'mkv', 'm4v', '3gp'].includes(ext));
            const isAudio = !isVid && (mime.startsWith('audio/') || ['webm', 'ogg', 'wav', 'mp3', 'm4a', 'aac'].includes(ext));
            return {
                id: `${file.name}-${Date.now()}-${idx}`,
                file,
                rotation: 0,
                previewUrl: URL.createObjectURL(file),
                isImg,
                isVid,
                isAudio
            };
        });

        // Always store items immediately in attachmentItems so selected media is never lost
        setAttachmentItems(prev => [...prev, ...queueItems]);

        const hasVisualMedia = queueItems.some(i => i.isImg || i.isVid);
        if (hasVisualMedia) {
            setPendingOrientationQueue(queueItems);
        }
        setErrorMessage(null);
    };

    const handleConfirmOrientationQueue = () => {
        if (!pendingOrientationQueue) return;
        setAttachmentItems(prev => {
            return prev.map(item => {
                const queued = pendingOrientationQueue.find(q => q.id === item.id);
                return queued ? { ...item, rotation: queued.rotation } : item;
            });
        });
        setPendingOrientationQueue(null);
    };

    const handleCancelOrientationQueue = () => {
        setPendingOrientationQueue(null);
    };

    const handleRemoveFile = (index: number) => {
        setAttachmentItems(prev => {
            const itemToRemove = prev[index];
            if (itemToRemove?.previewUrl) {
                try { URL.revokeObjectURL(itemToRemove.previewUrl); } catch (_) { }
            }
            return prev.filter((_, i) => i !== index);
        });
    };

    const resetForm = () => {
        setCreateForm({
            store_id: stores.length === 1 ? String(stores[0].store_id) : '',
            department_id: availableDepartments.length === 1 ? String(availableDepartments[0].department_id) : '',
            nature_id: '',
            title: '',
            description: ''
        });
        if (pendingOrientationQueue) {
            pendingOrientationQueue.forEach(i => { try { URL.revokeObjectURL(i.previewUrl); } catch (_) { } });
            setPendingOrientationQueue(null);
        }
        attachmentItems.forEach(i => {
            try { URL.revokeObjectURL(i.previewUrl); } catch (_) { }
        });
        setAttachmentItems([]);
        setErrorMessage(null);
        setCreatedDate('');
    };

    const handleClose = () => {
        formSession.current += 1;
        resetForm();
        onClose();
    };

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();

        const visualMediaCount = attachmentItems.filter(item => item.isImg || item.isVid).length;
        if (visualMediaCount < 1) {
            setErrorMessage('Please attach at least 1 photo or video showing the issue (audio recording alone is not sufficient).');
            return;
        }

        if (isTechnician) {
            setTypeChoiceOpen(true);
            return;
        }
        submitTicket(false);
    };

    /** Id of the chosen department's "Before Repair" media category, if it can be loaded. */
    const findBeforeRepairCategory = async (): Promise<string | undefined> => {
        try {
            const res = await fetch(`${API_URL}/common/mediacategory/`, {
                headers: { Authorization: `Token ${token}` }
            });
            if (!res.ok) return undefined;
            const beforeRepair = (await res.json()).filter((c: any) => c.category_name.toLowerCase() === 'before repair');
            const ticketDeptId = Number(createForm.department_id);
            const match = beforeRepair.find((c: any) => {
                const deptId = Number(c.department?.department_id ?? c.department);
                return !deptId || deptId === ticketDeptId;
            }) || beforeRepair[0];
            return match ? String(match.category_id) : undefined;
        } catch (err) {
            console.error('Failed to load media categories:', err);
            return undefined;
        }
    };

    const submitTicket = async (emergency: boolean) => {
        setTypeChoiceOpen(false);
        setActionLoading(true);
        setErrorMessage(null);

        const detectDeviceInfo = () => {
            const ua = navigator.userAgent || '';
            let os = 'Unknown OS';
            if (/iPhone|iPad|iPod/i.test(ua)) os = 'iOS';
            else if (/Android/i.test(ua)) os = 'Android';
            else if (/Win/i.test(ua)) os = 'Windows';
            else if (/Mac/i.test(ua)) os = 'macOS';
            else if (/Linux/i.test(ua)) os = 'Linux';

            let browser = '';
            if (/Chrome/i.test(ua) && !/Edg/i.test(ua)) browser = 'Chrome';
            else if (/Safari/i.test(ua) && !/Chrome/i.test(ua)) browser = 'Safari';
            else if (/Edg/i.test(ua)) browser = 'Edge';
            else if (/Firefox/i.test(ua)) browser = 'Firefox';

            return browser ? `${os} (${browser})` : os;
        };

        const session = formSession.current;
        try {
            // Everything slow or likely to fail happens before the ticket exists, so a problem
            // with a file never leaves a ticket without its media.
            const prepared: { file: File; rotation: number }[] = [];
            for (const item of attachmentItems) {
                let file = await readPickedFile(item.file);
                let rotation = item.rotation % 360;
                if (rotation !== 0 && item.isImg) {
                    file = await rotateImageFile(file, rotation);
                    rotation = 0;
                }
                prepared.push({ file: await shrinkImage(file), rotation });
            }
            const categoryId = await findBeforeRepairCategory();

            const response = await fetch(`${API_URL}/maintenance/ticket/`, {
                method: 'POST',
                headers: {
                    Authorization: `Token ${token}`,
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    store: createForm.store_id,
                    department: createForm.department_id,
                    nature: createForm.nature_id,
                    title: createForm.title,
                    description: createForm.description,
                    device_info: detectDeviceInfo(),
                    emergency,
                    ...(canChangeCreatedDate && createdDate
                        ? { created_date: new Date(createdDate).toISOString() }
                        : {})
                })
            });

            if (!response.ok) {
                const errData = await response.json().catch(() => null);
                let errText = 'Failed to create ticket.';
                if (errData) {
                    if (typeof errData === 'string') errText = errData;
                    else if (errData.detail) errText = errData.detail;
                    else if (errData.message) errText = errData.message;
                    else if (errData.store) errText = Array.isArray(errData.store) ? errData.store.join(', ') : String(errData.store);
                    else if (errData.non_field_errors) errText = Array.isArray(errData.non_field_errors) ? errData.non_field_errors.join(', ') : String(errData.non_field_errors);
                    else if (typeof errData === 'object') {
                        const vals = Object.values(errData).flat();
                        if (vals.length > 0) errText = vals.map(v => typeof v === 'object' ? JSON.stringify(v) : String(v)).join(', ');
                    }
                }
                throw new Error(errText);
            }

            const createdTicket = await response.json();

            const uid = user?.user_id || user?.id;
            const uploads: MediaUpload[] = prepared.map(({ file, rotation }) => {
                const fields: Record<string, string> = {
                    ticket: String(createdTicket.ticket_id),
                    file_name: file.name,
                };
                if (categoryId) fields.category = categoryId;
                if (uid) fields.uploaded_by = String(uid);
                if (rotation !== 0) fields.rotation = String(rotation);
                return { label: `Before Repair: ${file.name}`, fields, file };
            });
            const { waiting, failed } = await uploadTicketMedia(createdTicket.ticket_id, uploads);

            const warnings: string[] = [];
            if (waiting > 0) warnings.push(`${waiting} file(s) are saved on this device and will upload automatically. Keep the app open until they finish.`);
            if (failed.length > 0) warnings.push(`Not uploaded: ${failed.join('; ')}`);

            onSuccess(warnings.length > 0 ? `Ticket created. ${warnings.join(' ')}` : undefined);
            if (session === formSession.current) {
                resetForm();
                onClose();
            }
        } catch (err: any) {
            setErrorMessage(err.message || 'Connection issue. Please try again.');
        } finally {
            setActionLoading(false);
        }
    };

    const MAX_WORDS = 8;
    const MAX_CHARS = 40;

    return (
        <>
            <AnimatePresence>
                {isOpen && (
                    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
                        {/* Backdrop */}
                        <motion.div
                            initial={{ opacity: 0 }}
                            animate={{ opacity: 0.6 }}
                            exit={{ opacity: 0 }}
                            className="fixed inset-0 bg-black/60 backdrop-blur-xs touch-manipulation"
                        />

                        {/* Modal Content */}
                        <motion.div
                            initial={{ opacity: 0, scale: 0.96, y: 16 }}
                            animate={{ opacity: 1, scale: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.96, y: 16 }}
                            className="relative bg-surface-container border border-outline-variant w-full max-w-xl max-h-[90vh] flex flex-col rounded shadow-2xl overflow-hidden z-10"
                        >
                            {/* Modal Header */}
                            <div className="flex items-center justify-between px-5 py-4 border-b border-outline-variant bg-surface-container-low">
                                <div className="flex items-center gap-3">
                                    <div className="p-2 bg-primary-container text-on-primary-container rounded flex items-center justify-center">
                                        <FileText className="w-4 h-4" />
                                    </div>
                                    <div>
                                        <h3 className="text-sm font-semibold text-on-surface">Raise Support Ticket</h3>
                                        <p className="text-xs text-on-surface-variant">Submit a new maintenance request</p>
                                    </div>
                                </div>
                                <button
                                    type="button"
                                    onClick={handleClose}
                                    className="p-1.5 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
                                    aria-label="Close"
                                >
                                    <X className="w-4 h-4" />
                                </button>
                            </div>

                            {/* Modal Body / Form */}
                            <form onSubmit={handleSubmit} className="flex-1 overflow-y-auto p-5 space-y-4">
                                {/* Error Banner */}
                                {errorMessage && (
                                    <div className="flex items-center gap-2.5 p-3 rounded bg-error-container text-on-error-container text-xs border border-error/20">
                                        <AlertCircle className="w-4 h-4 shrink-0 text-error" />
                                        <span className="flex-1">{errorMessage}</span>
                                        <button type="button" onClick={() => setErrorMessage(null)}>
                                            <X className="w-3.5 h-3.5 opacity-70 hover:opacity-100" />
                                        </button>
                                    </div>
                                )}

                                {/* Store & Department Grid */}
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                    <div>
                                        <label className="block text-xs font-medium text-on-surface mb-1.5">
                                            Store <span className="text-error">*</span>
                                        </label>
                                        <SearchableSelect
                                            required
                                            value={createForm.store_id}
                                            onChange={val => setCreateForm({ ...createForm, store_id: val })}
                                            placeholder="Select Store"
                                            options={stores.map(s => ({
                                                value: s.store_id,
                                                label: `${s.store_id} - ${s.store_name}`
                                            }))}
                                        />
                                    </div>

                                    <div>
                                        <label className="block text-xs font-medium text-on-surface mb-1.5">
                                            Department <span className="text-error">*</span>
                                        </label>
                                        <SearchableSelect
                                            required
                                            disabled={!canCreateAllDepts && availableDepartments.length <= 1}
                                            value={createForm.department_id}
                                            onChange={val => setCreateForm({ ...createForm, department_id: val, nature_id: '' })}
                                            placeholder="Select Department"
                                            options={availableDepartments.map(d => ({
                                                value: d.department_id,
                                                label: d.department_name
                                            }))}
                                        />
                                    </div>
                                </div>

                                {/* Location Approval Throttle Warning Alert Banner */}
                                {Boolean(createForm.store_id && createForm.department_id && throttleStatus?.is_throttled) && (
                                    isAdminOrOfficeAdmin ? (
                                        <div className="p-3.5 rounded bg-amber-500/10 dark:bg-amber-500/15 text-amber-900 dark:text-amber-200 border border-amber-500/30 space-y-3">
                                            <div className="flex items-start justify-between gap-2.5">
                                                <div className="flex items-start gap-2.5">
                                                    <AlertCircle className="w-5 h-5 shrink-0 text-amber-600 dark:text-amber-400 mt-0.5" />
                                                    <div className="space-y-1 text-xs">

                                                        <p className="text-[11px] text-amber-700 dark:text-amber-300/90 leading-relaxed">
                                                            Store <span className="font-semibold">{throttleStatus?.store_name}</span> has reached the Location Approval limit for <span className="font-semibold">{throttleStatus?.department_name}</span>. As an Administrator / Office Administrator, you have permission to bypass this limit and create new tickets.
                                                        </p>
                                                    </div>
                                                </div>
                                                <button
                                                    type="button"
                                                    onClick={() => fetchThrottleStatus()}
                                                    disabled={checkingThrottle}
                                                    className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-amber-500/15 hover:bg-amber-500/25 text-amber-800 dark:text-amber-300 text-xs font-semibold transition-colors disabled:opacity-50 shrink-0 border border-amber-500/20 cursor-pointer"
                                                    title="Refresh throttle status"
                                                >
                                                    <RefreshCw className={`w-3.5 h-3.5 ${checkingThrottle ? 'animate-spin' : ''}`} />
                                                    <span>Refresh</span>
                                                </button>
                                            </div>
                                            {throttleStatus?.pending_tickets && throttleStatus.pending_tickets.length > 0 && (
                                                <div className="pt-2 border-t border-amber-500/20">
                                                    <div className="flex items-center justify-between mb-1.5">
                                                        <p className="text-[11px] font-bold text-amber-900 dark:text-amber-200 tracking-wider">
                                                            Tickets Requiring Location Approval ({throttleStatus.pending_tickets.length}):
                                                        </p>
                                                    </div>
                                                    <div className="max-h-40 overflow-y-auto space-y-1.5 pr-1">
                                                        {throttleStatus.pending_tickets.map((t: any) => (
                                                            <div key={t.ticket_id} className="flex items-center justify-between p-2 rounded bg-surface text-on-surface border border-outline-variant text-xs shadow-2xs">
                                                                <div className="truncate mr-2">
                                                                    <span className="font-bold text-primary mr-1.5">{t.work_order_no}</span>
                                                                    {t.title && <span className="text-on-surface-variant truncate">{t.title}</span>}
                                                                </div>
                                                                <a
                                                                    href={`/tickets/all?ticket_id=${t.ticket_id}`}
                                                                    target="_blank"
                                                                    rel="noreferrer"
                                                                    className="px-2.5 animate-pulse py-1 rounded bg-primary text-white text-[11px] font-semibold hover:bg-primary-hover shrink-0 transition-colors shadow-2xs inline-flex items-center gap-1"
                                                                >
                                                                    Set Location Approval
                                                                </a>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}
                                        </div>
                                    ) : (
                                        <div className="p-3.5 rounded bg-error-container text-on-error-container border border-error/30 space-y-3">
                                            <div className="flex items-start justify-between gap-2.5">
                                                <div className="flex items-start gap-2.5">
                                                    <AlertCircle className="w-5 h-5 shrink-0 text-error mt-0.5" />
                                                    <div className="space-y-1 text-xs">
                                                        <p className="text-[11px] font-medium text-error">
                                                            🚫 You cannot create new tickets until existing tickets in <span className="font-semibold">{throttleStatus?.department_name}</span> Location Approval status are approved or completed.
                                                        </p>
                                                    </div>
                                                </div>
                                                <button
                                                    type="button"
                                                    onClick={() => fetchThrottleStatus()}
                                                    disabled={checkingThrottle}
                                                    className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-error/15 hover:bg-error/25 text-error text-xs font-semibold transition-colors disabled:opacity-50 shrink-0 border border-error/20 cursor-pointer"
                                                    title="Refresh throttle status"
                                                >
                                                    <RefreshCw className={`w-3.5 h-3.5 ${checkingThrottle ? 'animate-spin' : ''}`} />
                                                    <span>Refresh</span>
                                                </button>
                                            </div>
                                            {throttleStatus?.pending_tickets && throttleStatus.pending_tickets.length > 0 && (
                                                <div className="pt-2 border-t border-error/20">
                                                    <div className="flex items-center justify-between mb-1.5">
                                                        <p className="text-[11px] font-bold text-on-error-container tracking-wider">
                                                            Tickets Requiring Location Approval ({throttleStatus.pending_tickets.length}):
                                                        </p>
                                                    </div>
                                                    <div className="max-h-40 overflow-y-auto space-y-1.5 pr-1">
                                                        {throttleStatus.pending_tickets.map((t: any) => (
                                                            <div key={t.ticket_id} className="flex items-center justify-between p-2 rounded bg-surface text-on-surface border border-outline-variant text-xs shadow-2xs">
                                                                <div className="truncate mr-2">
                                                                    <span className="font-bold text-primary mr-1.5">{t.work_order_no}</span>
                                                                    {t.title && <span className="text-on-surface-variant truncate">{t.title}</span>}
                                                                </div>
                                                                <a
                                                                    href={`/tickets/all?ticket_id=${t.ticket_id}`}
                                                                    target="_blank"
                                                                    rel="noreferrer"
                                                                    className="px-2.5 animate-pulse py-1 rounded bg-primary text-white text-[11px] font-semibold hover:bg-primary-hover shrink-0 transition-colors shadow-2xs inline-flex items-center gap-1"
                                                                >
                                                                    Set Location Approval
                                                                </a>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}
                                        </div>
                                    )
                                )}

                                {/* Bottom Section: Rendered when not throttled or when user is Admin/Office Admin */}
                                {(!createForm.store_id || !createForm.department_id || !throttleStatus?.is_throttled || isAdminOrOfficeAdmin) ? (
                                    <>
                                        {/* Work Nature */}
                                        <div>
                                            <label className="block text-xs font-medium text-on-surface mb-1.5">
                                                Nature of Work <span className="text-error">*</span>
                                            </label>
                                            <SearchableSelect
                                                required
                                                disabled={!createForm.department_id || loadingNatures}
                                                value={createForm.nature_id}
                                                onChange={val => setCreateForm({ ...createForm, nature_id: val })}
                                                placeholder={
                                                    loadingNatures
                                                        ? 'Loading Natures of Work...'
                                                        : createForm.department_id
                                                            ? 'Select Nature of Work'
                                                            : 'Select Department first'
                                                }
                                                options={filteredNatures.map(n => ({
                                                    value: n.nature_id,
                                                    label: n.nature_name
                                                }))}
                                            />
                                        </div>

                                        {/* Issue Title */}
                                        <div>
                                            <label className="block text-xs font-medium text-on-surface mb-1.5">
                                                Issue Title  <span>{'('}</span><>
                                                    <span className={`text-xs text-${(createForm.title.trim().split(/\s+/).length === MAX_WORDS || createForm.title.length === MAX_CHARS) ? "red" : 'gray'}-500`}>
                                                        {createForm.title.trim() === ""
                                                            ? 0
                                                            : createForm.title.trim().split(/\s+/).length}/{MAX_WORDS} words or {createForm.title.length}/{MAX_CHARS} letters
                                                    </span>
                                                    <span>{')'}</span>  </>
                                            </label>

                                            <input
                                                required
                                                type="text"
                                                placeholder="Briefly describe the issue..."
                                                value={createForm.title}
                                                maxLength={MAX_CHARS}
                                                onChange={(e) => {
                                                    const value = e.target.value.slice(0, MAX_CHARS);

                                                    if (value.trim().split(/\s+/).length <= MAX_WORDS || value.trim() === "") {
                                                        setCreateForm({
                                                            ...createForm,
                                                            title: value,
                                                        });
                                                    }
                                                }}
                                                className={inputCls}
                                            />


                                        </div>

                                        {/* Description */}
                                        <div>
                                            <label className="block text-xs font-medium text-on-surface mb-1.5">
                                                Description <span className="text-error">*</span>
                                            </label>
                                            <textarea
                                                required
                                                rows={3}
                                                placeholder="Provide detailed description of the issue..."
                                                value={createForm.description}
                                                onChange={e => setCreateForm({ ...createForm, description: e.target.value })}
                                                className={`${inputCls} resize-none`}
                                            />
                                        </div>

                                        {/* Created Date (super admin / permitted users only) */}
                                        <Can permission="maintenance.can_change_ticket_created_date" strict>
                                            <div>
                                                <label className="block text-xs font-medium text-on-surface mb-1.5">
                                                    Created Date <span className="text-on-surface-variant font-normal">(leave empty for now)</span>
                                                </label>
                                                <div className="flex items-center gap-2">
                                                    <input
                                                        type="datetime-local"
                                                        value={createdDate}
                                                        max={nowLocalInputValue()}
                                                        onChange={e => setCreatedDate(e.target.value)}
                                                        className={inputCls}
                                                    />
                                                    {createdDate && (
                                                        <button
                                                            type="button"
                                                            onClick={() => setCreatedDate('')}
                                                            className="p-2 rounded text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
                                                            title="Use current date and time"
                                                            aria-label="Clear created date"
                                                        >
                                                            <X className="w-3.5 h-3.5" />
                                                        </button>
                                                    )}
                                                </div>
                                            </div>
                                        </Can>

                                        {/* Media Attachment Dropzone & Live Camera Capture */}
                                        <div>
                                            <div className="flex items-center justify-between mb-1.5">
                                                <label className="block text-xs font-medium text-on-surface">
                                                    Attach Media <span className="text-error">* (At least 1 Photo or Video required)</span>
                                                </label>
                                                <span className="text-[11px] text-on-surface-variant">
                                                    {attachmentItems.length} file(s) attached
                                                </span>
                                            </div>

                                            {/* Quick Live Capture Action Toolbar */}
                                            <div className="grid grid-cols-3 gap-2 mb-2">
                                                <button
                                                    type="button"
                                                    onClick={() => {
                                                        const isMobile = /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent);
                                                        if (isMobile && cameraPhotoInputRef.current) {
                                                            cameraPhotoInputRef.current.click();
                                                        } else {
                                                            setCameraModalMode('photo');
                                                            setIsCameraModalOpen(true);
                                                        }
                                                    }}
                                                    className="px-3 py-2 bg-emerald-500/10 hover:bg-emerald-500/20 border border-emerald-500/30 text-emerald-600 dark:text-emerald-400 text-xs font-medium rounded-lg flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
                                                >
                                                    <Camera className="w-4 h-4" />
                                                    <span>Photo</span>
                                                </button>

                                                <button
                                                    type="button"
                                                    onClick={() => {
                                                        const isMobile = /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent);
                                                        if (isMobile && cameraVideoInputRef.current) {
                                                            cameraVideoInputRef.current.click();
                                                        } else {
                                                            setCameraModalMode('video');
                                                            setIsCameraModalOpen(true);
                                                        }
                                                    }}
                                                    className="px-3 py-2 bg-red-500/10 hover:bg-red-500/20 border border-red-500/30 text-red-600 dark:text-red-400 text-xs font-medium rounded-lg flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
                                                >
                                                    <Video className="w-4 h-4" />
                                                    <span>Video</span>
                                                </button>

                                                <button
                                                    type="button"
                                                    onClick={() => fileInputRef.current?.click()}
                                                    className="px-3 py-2 bg-surface-container hover:bg-surface-container-high border border-outline-variant text-on-surface text-xs font-medium rounded-lg flex items-center justify-center gap-1.5 transition-colors cursor-pointer"
                                                >
                                                    <Upload className="w-4 h-4 text-primary" />
                                                    <span>Browse</span>
                                                </button>
                                            </div>

                                            {/* Hidden Inputs for Native Mobile Camera & Standard Upload */}
                                            <input
                                                ref={fileInputRef}
                                                type="file"
                                                multiple
                                                accept="image/*,video/*"
                                                className="hidden"
                                                onChange={e => {
                                                    if (e.target.files) handleFileSelect(e.target.files);
                                                    e.target.value = '';
                                                }}
                                            />
                                            <input
                                                ref={cameraPhotoInputRef}
                                                type="file"
                                                accept="image/*"
                                                capture="environment"
                                                className="hidden"
                                                onChange={e => {
                                                    if (e.target.files) handleFileSelect(e.target.files);
                                                    e.target.value = '';
                                                }}
                                            />
                                            <input
                                                ref={cameraVideoInputRef}
                                                type="file"
                                                accept="video/*"
                                                capture="environment"
                                                className="hidden"
                                                onChange={e => {
                                                    if (e.target.files) handleFileSelect(e.target.files);
                                                    e.target.value = '';
                                                }}
                                            />

                                            {/* Drag & Dropzone */}
                                            <div
                                                onDragOver={e => { e.preventDefault(); setIsDragging(true); }}
                                                onDragLeave={() => setIsDragging(false)}
                                                onDrop={e => {
                                                    e.preventDefault();
                                                    setIsDragging(false);
                                                    if (e.dataTransfer.files) handleFileSelect(e.dataTransfer.files);
                                                }}
                                                onClick={() => fileInputRef.current?.click()}
                                                className={`border border-dashed rounded p-3 text-center cursor-pointer transition-colors ${isDragging
                                                    ? 'border-primary bg-primary/5'
                                                    : 'border-outline-variant bg-surface-container-low hover:bg-surface-container-high'
                                                    }`}
                                            >
                                                <Upload className="w-4 h-4 mx-auto mb-1 text-on-surface-variant" />
                                                <p className="text-xs text-on-surface font-medium">Click to browse or drag & drop</p>
                                                <p className="text-[10px] text-on-surface-variant">Supports photos, video recordings & documents</p>
                                            </div>

                                            {/* Voice Note Recorder Option */}
                                            <div className="mt-3">
                                                <VoiceRecorder
                                                    onSave={(voiceFile) => {
                                                        handleFileSelect([voiceFile]);
                                                    }}
                                                    onRecordingStateChange={setIsRecordingPending}
                                                    placeholderText="Record a voice note explanation"
                                                />
                                            </div>

                                            {/* Attached Files List with Rotation Review */}
                                            {attachmentItems.length > 0 && (
                                                <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
                                                    {attachmentItems.map((item, idx) => (
                                                        <div
                                                            key={item.id}
                                                            className="relative group border border-outline-variant rounded-lg p-2 bg-surface-container-low flex flex-col items-center justify-between text-center overflow-hidden min-h-[140px]"
                                                        >
                                                            <div className="w-full h-28 bg-black/80 rounded flex items-center justify-center relative overflow-hidden p-1">
                                                                {item.isImg ? (
                                                                    <img
                                                                        src={item.previewUrl}
                                                                        alt={item.file.name}
                                                                        style={{
                                                                            transform: `rotate(${item.rotation}deg)`,
                                                                            transition: 'transform 0.25s cubic-bezier(0.4, 0, 0.2, 1)'
                                                                        }}
                                                                        className="max-w-full max-h-full object-contain"
                                                                    />
                                                                ) : item.isVid ? (
                                                                    <RotatableVideoPlayer
                                                                        src={item.previewUrl}
                                                                        rotation={item.rotation}
                                                                        className="w-full h-full"
                                                                    />
                                                                ) : item.isAudio ? (
                                                                    <div className="w-full h-full flex flex-col items-center justify-center p-2 text-primary">
                                                                        <Headphones className="w-5 h-5 animate-pulse mb-1" />
                                                                        <audio src={item.previewUrl} controls className="w-full h-8" />
                                                                    </div>
                                                                ) : (
                                                                    <div className="text-white text-xs font-semibold px-2 truncate">{item.file.name}</div>
                                                                )}
                                                            </div>

                                                            <div className="w-full flex items-center justify-between pt-1 text-[10px]">
                                                                <span className="font-medium text-on-surface truncate max-w-[120px]" title={item.file.name}>
                                                                    {item.file.name}
                                                                </span>

                                                                {(item.isImg || item.isVid) && (
                                                                    <div className="flex items-center gap-1 bg-surface-container-high px-1.5 py-0.5 rounded border border-outline-variant/60">
                                                                        <button
                                                                            type="button"
                                                                            onClick={(e) => {
                                                                                e.stopPropagation();
                                                                                setAttachmentItems(prev => prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation - 90 + 360) % 360 } : it));
                                                                            }}
                                                                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer"
                                                                            title="Rotate 90° Left"
                                                                        >
                                                                            <RotateCcw className="w-3 h-3" />
                                                                        </button>
                                                                        <span className=" font-bold text-primary px-0.5">{item.rotation}°</span>
                                                                        <button
                                                                            type="button"
                                                                            onClick={(e) => {
                                                                                e.stopPropagation();
                                                                                setAttachmentItems(prev => prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation + 90) % 360 } : it));
                                                                            }}
                                                                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer"
                                                                            title="Rotate 90° Right"
                                                                        >
                                                                            <RotateCw className="w-3 h-3" />
                                                                        </button>
                                                                    </div>
                                                                )}

                                                                <button
                                                                    type="button"
                                                                    onClick={e => { e.stopPropagation(); handleRemoveFile(idx); }}
                                                                    className="p-1 text-error hover:bg-error/10 rounded transition-colors"
                                                                    title="Remove file"
                                                                >
                                                                    <Trash2 className="w-3.5 h-3.5" />
                                                                </button>
                                                            </div>
                                                        </div>
                                                    ))}
                                                </div>
                                            )}
                                        </div>

                                        {/* Modal Footer Actions */}
                                        <div className="flex items-center justify-end gap-3 pt-4 border-t border-outline-variant bg-surface-container-low -mx-5 -mb-5 p-5">
                                            <button
                                                type="button"
                                                onClick={handleClose}
                                                className="border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3.5 py-2 rounded flex items-center gap-2 transition-colors cursor-pointer"
                                            >
                                                Cancel
                                            </button>

                                            <button
                                                type="submit"
                                                disabled={actionLoading || isRecordingPending}
                                                className="bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3.5 py-2 rounded flex items-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                                            >
                                                {actionLoading ? (
                                                    <>
                                                        <Loader2 className="w-4 h-4 animate-spin" />
                                                        <span>Submitting...</span>
                                                    </>
                                                ) : (
                                                    <>
                                                        <Plus className="w-4 h-4" />
                                                        <span>Submit Ticket</span>
                                                    </>
                                                )}
                                            </button>
                                        </div>
                                    </>
                                ) : (
                                    /* Footer when throttled: only Close button */
                                    <div className="flex items-center justify-end gap-3 pt-4 border-t border-outline-variant bg-surface-container-low -mx-5 -mb-5 p-5">
                                        <button
                                            type="button"
                                            onClick={handleClose}
                                            className="border border-outline-variant bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3.5 py-2 rounded flex items-center gap-2 transition-colors cursor-pointer"
                                        >
                                            Close
                                        </button>
                                    </div>
                                )}
                            </form>
                        </motion.div>
                    </div>
                )}
            </AnimatePresence>

            {/* Review & Adjust Orientation Modal Popup */}
            <AnimatePresence>
                {pendingOrientationQueue && (
                    <div className="fixed inset-0 z-[60] flex items-center justify-center p-3 sm:p-4">
                        <motion.div
                            initial={{ opacity: 0 }}
                            animate={{ opacity: 0.7 }}
                            exit={{ opacity: 0 }}
                            onClick={handleCancelOrientationQueue}
                            className="fixed inset-0 bg-black/80 backdrop-blur-sm"
                        />

                        <motion.div
                            initial={{ opacity: 0, scale: 0.95, y: 12 }}
                            animate={{ opacity: 1, scale: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.95, y: 12 }}
                            className="relative bg-surface dark:bg-dark-surface border border-outline-variant dark:border-dark-outline-variant w-full max-w-xl max-h-[85vh] flex flex-col rounded shadow-2xl overflow-hidden z-10 p-4 sm:p-5"
                        >
                            <div className="flex items-center justify-between pb-3 border-b border-outline-variant/60">
                                <div>
                                    <h3 className="text-sm font-bold text-on-surface dark:text-dark-on-surface uppercase tracking-wider">Review & Adjust Orientation</h3>
                                    <p className="text-[11px] text-outline">Rotate image(s) or video(s) upright before attaching ({pendingOrientationQueue.length} selected)</p>
                                </div>
                                <button
                                    type="button"
                                    onClick={handleCancelOrientationQueue}
                                    className="p-1.5 rounded hover:bg-surface-container-high text-on-surface cursor-pointer"
                                >
                                    <X className="w-5 h-5" />
                                </button>
                            </div>

                            <div className="py-4 overflow-y-auto max-h-[58vh] space-y-4 my-2">
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                    {pendingOrientationQueue.map((item, idx) => (
                                        <div key={item.id} className="bg-surface dark:bg-dark-surface p-3 rounded border border-outline-variant dark:border-dark-outline-variant flex flex-col gap-2 relative">
                                            <div className="w-full h-44 bg-black/80 rounded-lg overflow-hidden flex items-center justify-center relative p-1">
                                                {item.isImg ? (
                                                    <img
                                                        src={item.previewUrl}
                                                        alt={item.file.name}
                                                        style={{
                                                            transform: `rotate(${item.rotation}deg)`,
                                                            transition: 'transform 0.25s cubic-bezier(0.4, 0, 0.2, 1)'
                                                        }}
                                                        className="max-w-full max-h-full object-contain"
                                                    />
                                                ) : item.isVid ? (
                                                    <RotatableVideoPlayer
                                                        src={item.previewUrl}
                                                        rotation={item.rotation}
                                                        className="w-full h-full"
                                                    />
                                                ) : (
                                                    <div className="text-white text-xs font-semibold">{item.file.name}</div>
                                                )}
                                            </div>

                                            <div className="flex items-center justify-between pt-1">
                                                <span className="text-[10px] font-medium text-on-surface truncate max-w-[140px]" title={item.file.name}>
                                                    {item.file.name}
                                                </span>

                                                {(item.isImg || item.isVid) && (
                                                    <div className="flex items-center gap-1 bg-surface-container-high px-2 py-1 rounded-lg border border-outline-variant/60">
                                                        <button
                                                            type="button"
                                                            onClick={() => {
                                                                setPendingOrientationQueue(prev => prev ? prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation - 90 + 360) % 360 } : it) : null);
                                                            }}
                                                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer"
                                                            title="Rotate 90° Left"
                                                        >
                                                            <RotateCcw className="w-3.5 h-3.5" />
                                                        </button>
                                                        <span className="text-[10px]  font-bold text-primary px-1">{item.rotation}°</span>
                                                        <button
                                                            type="button"
                                                            onClick={() => {
                                                                setPendingOrientationQueue(prev => prev ? prev.map((it, i) => i === idx ? { ...it, rotation: (it.rotation + 90) % 360 } : it) : null);
                                                            }}
                                                            className="p-1 text-on-surface hover:text-primary rounded cursor-pointer"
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

                            <div className="flex items-center justify-end gap-3 pt-3 border-t border-outline-variant/60">
                                <button
                                    type="button"
                                    onClick={handleCancelOrientationQueue}
                                    className="px-4 py-2 rounded border border-outline-variant text-xs font-medium text-on-surface hover:bg-surface-container-high cursor-pointer transition-colors"
                                >
                                    Cancel
                                </button>
                                <button
                                    type="button"
                                    onClick={handleConfirmOrientationQueue}
                                    className="px-4 py-2 rounded bg-primary text-on-primary text-xs font-medium hover:bg-primary-container cursor-pointer transition-colors"
                                >
                                    Attach Media
                                </button>
                            </div>
                        </motion.div>
                    </div>
                )}
            </AnimatePresence>

            <LiveCameraModal
                isOpen={isCameraModalOpen}
                initialMode={cameraModalMode}
                onClose={() => setIsCameraModalOpen(false)}
                onCapture={(capturedFile) => {
                    handleFileSelect([capturedFile]);
                }}
            />

            {/* Technician: emergency or normal ticket? */}
            <AnimatePresence>
                {typeChoiceOpen && (
                    <div className="fixed inset-0 z-110 flex items-center justify-center bg-black/60 p-4" onClick={() => setTypeChoiceOpen(false)}>
                        <motion.div
                            initial={{ opacity: 0, scale: 0.95 }}
                            animate={{ opacity: 1, scale: 1 }}
                            exit={{ opacity: 0, scale: 0.95 }}
                            onClick={e => e.stopPropagation()}
                            role="dialog"
                            aria-modal="true"
                            aria-labelledby="ticket-type-title"
                            className="w-full max-w-md rounded bg-surface border border-outline-variant shadow-xl p-5 space-y-4"
                        >
                            <div>
                                <h3 id="ticket-type-title" className="text-base font-bold text-on-surface">What kind of ticket is this?</h3>
                                <p className="text-xs text-on-surface-variant mt-1">Choose Emergency only if you must start work before office approval.</p>
                            </div>
                            <button
                                type="button"
                                onClick={() => submitTicket(true)}
                                className="w-full text-left p-4 rounded-md border-2 border-error bg-error-container/40 hover:bg-error-container/70 ring-2 ring-error/20 transition-colors cursor-pointer flex gap-3"
                            >
                                <span className="shrink-0 w-10 h-10 rounded-full bg-error text-on-error flex items-center justify-center"><Siren className="w-5 h-5" /></span>
                                <span>
                                    <span className="block text-sm font-bold text-error uppercase tracking-wide">Emergency</span>
                                    <span className="block text-xs text-on-surface-variant mt-0.5">You are assigned now and can add media, hours and expenses. They stay as drafts until the office approves.</span>
                                </span>
                            </button>
                            <button
                                type="button"
                                onClick={() => submitTicket(false)}
                                className="w-full text-left p-4 rounded-md border border-outline-variant bg-surface-container hover:bg-surface-container-high transition-colors cursor-pointer flex gap-3"
                            >
                                <span className="shrink-0 w-10 h-10 rounded-full bg-primary-container text-on-primary-container flex items-center justify-center"><FileText className="w-5 h-5" /></span>
                                <span>
                                    <span className="block text-sm font-bold text-on-surface">Normal</span>
                                    <span className="block text-xs text-on-surface-variant mt-0.5">The office reviews and assigns the ticket as usual.</span>
                                </span>
                            </button>
                            <div className="flex justify-end">
                                <button type="button" onClick={() => setTypeChoiceOpen(false)} className="px-4 py-2 rounded border border-outline-variant text-xs font-medium text-on-surface hover:bg-surface-container-high cursor-pointer transition-colors">
                                    Cancel
                                </button>
                            </div>
                        </motion.div>
                    </div>
                )}
            </AnimatePresence>
        </>
    );
};

export default CreateTicketModal;