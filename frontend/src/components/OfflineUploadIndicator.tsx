import React, { useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import { CloudOff, CloudUpload, Loader2, AlertTriangle, X, RotateCw, Trash2 } from 'lucide-react';
import type { RootState } from '../store';
import { useOfflineQueue } from '../hooks/useOfflineQueue';
import { startOfflineQueue } from '../utils/offlineUploadQueue';

/**
 * Small floating chip, bottom-left, shown while uploads wait on this device.
 * Tapping it lists them, with Sync now / Retry / Discard.
 */
export const OfflineUploadIndicator: React.FC = () => {
    const token = useSelector((state: RootState) => state.auth.token);
    const { jobs, waiting, refused, online, syncing, syncNow, retry, discard } = useOfflineQueue();
    const [open, setOpen] = useState(false);

    useEffect(() => {
        if (token) startOfflineQueue();
    }, [token]);

    if (!token || (jobs.length === 0 && online)) return null;

    const chipTone = refused.length > 0
        ? 'bg-error-container text-on-error-container border-error/30'
        : 'bg-inverse-surface text-inverse-on-surface border-transparent';

    const chipLabel = jobs.length === 0
        ? 'Offline'
        : refused.length > 0
            ? `${refused.length} upload${refused.length > 1 ? 's' : ''} need attention`
            : `${waiting.length} waiting to upload`;

    return (
        <div className="fixed bottom-4 left-4 z-[60] flex flex-col items-start gap-2 max-w-[calc(100vw-2rem)]">
            {open && jobs.length > 0 && (
                <div className="w-80 max-w-full rounded border border-outline-variant dark:border-dark-outline-variant bg-surface-container dark:bg-dark-surface-container shadow-lg">
                    <div className="flex items-center justify-between px-3 py-2 border-b border-outline-variant dark:border-dark-outline-variant">
                        <p className="text-xs font-semibold text-on-surface dark:text-dark-on-surface">Saved on this device</p>
                        <button onClick={() => setOpen(false)} className="p-1 rounded text-on-surface-variant hover:bg-surface-container-high dark:hover:bg-dark-surface-container-high cursor-pointer" aria-label="Close">
                            <X className="w-4 h-4" />
                        </button>
                    </div>
                    <p className="px-3 pt-2 text-xs text-on-surface-variant dark:text-dark-on-surface-variant">
                        {online ? 'These send automatically. Keep the app open until they finish.' : 'No connection. These will send when you are back online.'}
                    </p>
                    <ul className="max-h-64 overflow-y-auto px-3 py-2 space-y-2">
                        {jobs.map(job => (
                            <li key={job.id} className="text-xs">
                                <div className="flex items-start justify-between gap-2">
                                    <div className="min-w-0">
                                        <p className="font-medium text-on-surface dark:text-dark-on-surface truncate">{job.label}</p>
                                        <p className="text-on-surface-variant dark:text-dark-on-surface-variant">Ticket #{job.ticketId}</p>
                                    </div>
                                    {job.error && (
                                        <div className="flex items-center gap-1 shrink-0">
                                            <button onClick={() => retry(job.id)} className="p-1 rounded text-primary hover:bg-surface-container-high dark:hover:bg-dark-surface-container-high cursor-pointer" aria-label="Retry upload" title="Retry">
                                                <RotateCw className="w-4 h-4" />
                                            </button>
                                            <button onClick={() => discard(job.id)} className="p-1 rounded text-error hover:bg-error-container cursor-pointer" aria-label="Discard upload" title="Discard">
                                                <Trash2 className="w-4 h-4" />
                                            </button>
                                        </div>
                                    )}
                                </div>
                                {job.error && <p className="mt-1 text-error">{job.error}</p>}
                            </li>
                        ))}
                    </ul>
                    {online && waiting.length > 0 && (
                        <div className="px-3 py-2 border-t border-outline-variant dark:border-dark-outline-variant">
                            <button onClick={syncNow} disabled={syncing} className="w-full justify-center bg-primary hover:bg-primary-container text-on-primary text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer disabled:opacity-50">
                                {syncing ? <Loader2 className="w-4 h-4 animate-spin" /> : <CloudUpload className="w-4 h-4" />}
                                <span>Sync now</span>
                            </button>
                        </div>
                    )}
                </div>
            )}
            <button
                onClick={() => jobs.length > 0 && setOpen(o => !o)}
                className={`flex items-center gap-2 px-3 py-2 rounded border shadow-md text-xs font-medium cursor-pointer ${chipTone}`}
                aria-expanded={open}
            >
                {refused.length > 0
                    ? <AlertTriangle className="w-4 h-4" />
                    : !online
                        ? <CloudOff className="w-4 h-4" />
                        : syncing
                            ? <Loader2 className="w-4 h-4 animate-spin" />
                            : <CloudUpload className="w-4 h-4" />}
                <span>{chipLabel}</span>
            </button>
        </div>
    );
};
