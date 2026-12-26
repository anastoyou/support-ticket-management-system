import { useCallback, useEffect, useState } from 'react';
import {
    QUEUE_CHANGED_EVENT,
    flushQueue,
    listJobs,
    removeJob,
    retryJob,
    type OfflineJob,
} from '../utils/offlineUploadQueue';

/** The logged-in user's waiting uploads, kept up to date. Pass a ticket id to see only that ticket's. */
export function useOfflineQueue(ticketId?: number) {
    const [jobs, setJobs] = useState<OfflineJob[]>([]);
    const [online, setOnline] = useState<boolean>(typeof navigator === 'undefined' ? true : navigator.onLine);
    const [syncing, setSyncing] = useState(false);

    const reload = useCallback(() => {
        listJobs()
            .then(all => setJobs(ticketId === undefined ? all : all.filter(j => j.ticketId === ticketId)))
            .catch(() => setJobs([]));
    }, [ticketId]);

    useEffect(() => {
        reload();
        const goOnline = () => setOnline(true);
        const goOffline = () => setOnline(false);
        window.addEventListener(QUEUE_CHANGED_EVENT, reload);
        window.addEventListener('online', goOnline);
        window.addEventListener('offline', goOffline);
        return () => {
            window.removeEventListener(QUEUE_CHANGED_EVENT, reload);
            window.removeEventListener('online', goOnline);
            window.removeEventListener('offline', goOffline);
        };
    }, [reload]);

    const syncNow = useCallback(async () => {
        setSyncing(true);
        try {
            await flushQueue();
        } finally {
            setSyncing(false);
        }
    }, []);

    return {
        jobs,
        waiting: jobs.filter(j => !j.error),
        refused: jobs.filter(j => j.error),
        online,
        syncing,
        syncNow,
        retry: retryJob,
        discard: removeJob,
    };
}
