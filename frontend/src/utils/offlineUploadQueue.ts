/**
 * Offline upload queue.
 *
 * When a worker has no connection (common on emergency jobs), media uploads,
 * work logs and expenses are kept in this browser's IndexedDB and sent to the
 * server as soon as the connection is back. IndexedDB is only a buffer: the
 * server stays the place where the data lives, and a job is removed the moment
 * the server accepts it.
 */

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const DB_NAME = 'maintenance-offline-uploads';
const STORE = 'jobs';
const DB_VERSION = 1;

/** Fired on window whenever the queue changes. */
export const QUEUE_CHANGED_EVENT = 'offline-queue-changed';
/** Fired on window after jobs were sent; detail.ticketIds lists the tickets touched. */
export const QUEUE_SYNCED_EVENT = 'offline-queue-synced';

export interface QueuedFile {
    blob: Blob;
    name: string;
}

export interface QueuedMediaFields {
    [field: string]: string;
}

interface BaseJob {
    id: string;
    /** The user who queued the job: only their own login sends it. */
    ownerId: number | null;
    ticketId: number;
    /** Short description shown to the user, e.g. "Photo: leak.jpg". */
    label: string;
    createdAt: number;
    attempts: number;
    /** Set when the server refused the job; it then waits for the user. */
    error?: string;
}

export interface MediaJob extends BaseJob {
    kind: 'media';
    fields: QueuedMediaFields;
    file: QueuedFile;
}

export interface WorkLogJob extends BaseJob {
    kind: 'worklog';
    body: Record<string, unknown>;
}

export interface ExpenseJob extends BaseJob {
    kind: 'expense';
    body: Record<string, unknown>;
    /** Receipts to attach once the expense exists. `expense` is filled in then. */
    receipts: { fields: QueuedMediaFields; file: QueuedFile }[];
    /** Set once the server created the expense, so a retry only sends the receipts. */
    createdExpenseId?: number;
}

export type OfflineJob = MediaJob | WorkLogJob | ExpenseJob;
type Generated = 'id' | 'ownerId' | 'createdAt' | 'attempts';
export type NewOfflineJob =
    | Omit<MediaJob, Generated>
    | Omit<WorkLogJob, Generated>
    | Omit<ExpenseJob, Generated>;

/** Id of the logged-in user, read from what authSlice keeps in localStorage. */
export function currentUserId(): number | null {
    try {
        const parsed = JSON.parse(localStorage.getItem('user') || 'null');
        const u = parsed?.user || parsed;
        return typeof u?.user_id === 'number' ? u.user_id : null;
    } catch {
        return null;
    }
}

// ---------------------------------------------------------------------------
// IndexedDB plumbing

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
    if (!dbPromise) {
        dbPromise = new Promise((resolve, reject) => {
            const req = indexedDB.open(DB_NAME, DB_VERSION);
            req.onupgradeneeded = () => {
                if (!req.result.objectStoreNames.contains(STORE)) {
                    req.result.createObjectStore(STORE, { keyPath: 'id' });
                }
            };
            req.onsuccess = () => resolve(req.result);
            req.onerror = () => {
                dbPromise = null;
                reject(req.error);
            };
        });
    }
    return dbPromise;
}

function run<T>(mode: IDBTransactionMode, fn: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
    return openDb().then(db => new Promise<T>((resolve, reject) => {
        const tx = db.transaction(STORE, mode);
        const req = fn(tx.objectStore(STORE));
        tx.oncomplete = () => resolve(req.result);
        tx.onerror = () => reject(tx.error || req.error);
        tx.onabort = () => reject(tx.error || req.error);
    }));
}

function notifyChanged() {
    window.dispatchEvent(new CustomEvent(QUEUE_CHANGED_EVENT));
}

async function listAllJobs(): Promise<OfflineJob[]> {
    if (typeof indexedDB === 'undefined') return [];
    const jobs = await run<OfflineJob[]>('readonly', s => s.getAll() as IDBRequest<OfflineJob[]>);
    return jobs.sort((a, b) => a.createdAt - b.createdAt);
}

/** The logged-in user's waiting jobs, oldest first. Other users' jobs on this device stay put. */
export async function listJobs(): Promise<OfflineJob[]> {
    const me = currentUserId();
    if (me === null) return [];
    return (await listAllJobs()).filter(j => j.ownerId === me);
}

async function putJob(job: OfflineJob) {
    await run('readwrite', s => s.put(job));
}

export async function removeJob(id: string) {
    await run('readwrite', s => s.delete(id));
    notifyChanged();
}

/** Saves a job to send later. Throws if the browser cannot store it (e.g. storage full). */
export async function enqueueJob(job: NewOfflineJob): Promise<OfflineJob> {
    const full = {
        ...job,
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
        ownerId: currentUserId(),
        createdAt: Date.now(),
        attempts: 0,
    } as OfflineJob;
    await putJob(full);
    notifyChanged();
    // We may only have hit a bad patch of signal: try again soon.
    scheduleFlush(5000);
    return full;
}

/** Clears a refused job's error so the next sync sends it again. */
export async function retryJob(id: string) {
    const job = (await listJobs()).find(j => j.id === id);
    if (!job) return;
    delete job.error;
    await putJob(job);
    notifyChanged();
    void flushQueue();
}

// ---------------------------------------------------------------------------
// Helpers for callers

/** True when a fetch failed because there is no connection, not because the server said no. */
export function isNetworkError(err: unknown): boolean {
    if (!err || (err as { name?: string }).name === 'AbortError') return false;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return true;
    return err instanceof TypeError;
}

export function isOffline(): boolean {
    return typeof navigator !== 'undefined' && navigator.onLine === false;
}

export function toQueuedFile(file: File | Blob, name?: string): QueuedFile {
    return { blob: file, name: name || (file as File).name || `upload-${Date.now()}` };
}

// ---------------------------------------------------------------------------
// Sending

class RefusedError extends Error { }
/** The server answered, but failed: this job waits, the others can still go through. */
class ServerTroubleError extends Error { }

function authHeaders(): Record<string, string> {
    const token = localStorage.getItem('token');
    return token ? { Authorization: `Token ${token}` } : {};
}

async function describeRefusal(res: Response): Promise<string> {
    if (res.status === 413) return 'File is too large for the server.';
    const data = await res.json().catch(() => null);
    if (data && typeof data === 'object') {
        if ((data as { detail?: unknown }).detail) return String((data as { detail: unknown }).detail);
        const flat = Object.values(data).flat().map(v => (typeof v === 'object' ? JSON.stringify(v) : String(v)));
        if (flat.length) return flat.join(' ');
    }
    return `Server refused the upload (HTTP ${res.status}).`;
}

async function send(url: string, init: RequestInit): Promise<Response> {
    const res = await fetch(`${API_URL}${url}`, init);
    // Logged out or server trouble: keep the job and try again later.
    if (res.status === 401) throw new TypeError('Logged out (HTTP 401)');
    if (res.status >= 500) throw new ServerTroubleError(`Server trouble (HTTP ${res.status})`);
    if (!res.ok) throw new RefusedError(await describeRefusal(res));
    return res;
}

async function postMedia(fields: QueuedMediaFields, file: QueuedFile) {
    const fd = new FormData();
    Object.entries(fields).forEach(([k, v]) => fd.append(k, v));
    fd.append('file_url', file.blob, file.name);
    if (!fields.file_name) fd.append('file_name', file.name);
    await send('/common/media/', { method: 'POST', headers: authHeaders(), body: fd });
}

async function postJson(url: string, body: Record<string, unknown>) {
    return send(url, {
        method: 'POST',
        headers: { ...authHeaders(), 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
}

async function sendJob(job: OfflineJob) {
    if (job.kind === 'media') {
        await postMedia(job.fields, job.file);
    } else if (job.kind === 'worklog') {
        await postJson('/maintenance/worklog/', job.body);
    } else {
        if (!job.createdExpenseId) {
            const res = await postJson('/finance/expense/', job.body);
            const created = await res.json();
            job.createdExpenseId = created.expense_id;
            await putJob(job); // never create the same expense twice
        }
        while (job.receipts.length > 0) {
            const receipt = job.receipts[0];
            await postMedia({ ...receipt.fields, expense: String(job.createdExpenseId) }, receipt.file);
            job.receipts.shift();
            await putJob(job);
        }
    }
}

let flushing: Promise<number> | null = null;

/** Runs `fn` in one tab at a time, so two open tabs never send the same job twice. */
function inOneTab<T>(fn: () => Promise<T>): Promise<T> {
    // navigator.locks only exists on https and localhost.
    if (typeof navigator === 'undefined' || !navigator.locks) return fn();
    return navigator.locks.request('offline-upload-queue', fn) as Promise<T>;
}

/**
 * Sends every waiting job, oldest first. Stops at the first connection failure.
 * A job the server refuses keeps its error and waits for the user to retry or discard it.
 * Resolves to the number of jobs sent.
 */
export function flushQueue(): Promise<number> {
    if (flushing) return flushing;
    flushing = inOneTab(async () => {
        let sent = 0;
        const ticketIds = new Set<number>();
        try {
            if (isOffline() || !localStorage.getItem('token')) return 0;
            for (const job of await listJobs()) {
                if (job.error) continue;
                try {
                    await sendJob(job);
                    await run('readwrite', s => s.delete(job.id));
                    sent += 1;
                    ticketIds.add(job.ticketId);
                } catch (err) {
                    job.attempts += 1;
                    if (err instanceof RefusedError) {
                        job.error = err.message;
                        await putJob(job);
                        continue;
                    }
                    await putJob(job);
                    if (err instanceof ServerTroubleError) continue;
                    break; // connection trouble: try the rest later
                }
            }
        } finally {
            flushing = null;
            notifyChanged();
            if (sent > 0) {
                window.dispatchEvent(new CustomEvent(QUEUE_SYNCED_EVENT, {
                    detail: { ticketIds: Array.from(ticketIds), sent },
                }));
            }
        }
        return sent;
    });
    return flushing;
}

export interface MediaUpload {
    label: string;
    fields: QueuedMediaFields;
    file: File;
}

export interface MediaUploadResult {
    /** Saved on this device and sent automatically later. */
    waiting: number;
    /** Not uploaded; each entry says which file and why. */
    failed: string[];
}

/**
 * Uploads files for a ticket. Every file is saved on this device before the first one is sent,
 * so closing the app, losing signal or a server error part-way does not lose any of them.
 */
export async function uploadTicketMedia(ticketId: number, uploads: MediaUpload[]): Promise<MediaUploadResult> {
    const result: MediaUploadResult = { waiting: 0, failed: [] };
    const savedIds = new Set<string>();
    const unsaved: MediaUpload[] = [];

    for (const upload of uploads) {
        try {
            // Without an owner the queue would never send it.
            if (currentUserId() === null) throw new Error('No logged-in user to save the upload for');
            const job = await enqueueJob({
                kind: 'media',
                ticketId,
                label: upload.label,
                fields: upload.fields,
                file: toQueuedFile(upload.file),
            });
            savedIds.add(job.id);
        } catch (err) {
            console.error('Could not save upload on this device:', err);
            unsaved.push(upload);
        }
    }

    // This device could not keep these (e.g. storage full): send them now or report them.
    for (const { fields, file } of unsaved) {
        try {
            await postMedia(fields, toQueuedFile(file));
        } catch (err) {
            const reason = err instanceof RefusedError ? err.message : 'The connection or the server failed.';
            result.failed.push(`${file.name}: ${reason}`);
        }
    }

    if (savedIds.size > 0) {
        if (flushing) await flushing.catch(() => { }); // it may have started before our files were saved
        await flushQueue().catch(err => console.error('Could not send saved uploads:', err));
        for (const job of await listJobs()) {
            if (!savedIds.has(job.id)) continue;
            if (job.error) result.failed.push(`${(job as MediaJob).file.name}: ${job.error}`);
            else result.waiting += 1;
        }
    }
    return result;
}

let flushTimer: ReturnType<typeof setTimeout> | null = null;

function scheduleFlush(delayMs: number) {
    if (flushTimer) clearTimeout(flushTimer);
    flushTimer = setTimeout(() => {
        flushTimer = null;
        void flushQueue();
    }, delayMs);
}

let started = false;

/** Starts sending queued jobs on reconnect, on load, and every minute while jobs wait. Call once. */
export function startOfflineQueue() {
    if (started || typeof window === 'undefined' || typeof indexedDB === 'undefined') return;
    started = true;
    window.addEventListener('online', () => void flushQueue());
    setInterval(() => {
        if (!isOffline()) {
            listJobs().then(jobs => {
                if (jobs.some(j => !j.error)) void flushQueue();
            }).catch(() => { });
        }
    }, 60000);
    void flushQueue();
}
