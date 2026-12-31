import { useEffect, useSyncExternalStore } from 'react';
import { useSelector } from 'react-redux';
import type { RootState } from '../store';
import { API_URL, TRANSFER_REQUESTS_UPDATED } from '../pages/stores/transferTypes';

// One count shared by every component using the hook, so the page makes a single API call.
let count = 0;
let version = 0;
let loadedToken: string | null = null;
const subscribers = new Set<() => void>();

const setCount = (next: number) => {
  count = next;
  version += 1;
  subscribers.forEach((notify) => notify());
};

const load = async (token: string) => {
  loadedToken = token;
  const startedAt = version;
  try {
    const res = await fetch(`${API_URL}/stores/transfer-requests/pending-count/`, {
      headers: { Authorization: `Token ${token}` },
    });
    if (!res.ok) return;
    const data = await res.json();
    // A count pushed while this was in flight is newer, so keep it.
    if (loadedToken === token && version === startedAt) setCount(Number(data.pending) || 0);
  } catch {
    // keep last known count
  }
};

const onPushedCount = (e: Event) => setCount(Number((e as CustomEvent).detail) || 0);

// After a local action the server pushes the new count; only ask for it if the socket is down.
const onLocalAction = () => {
  if (loadedToken && window.updateWebSocket?.readyState !== WebSocket.OPEN) load(loadedToken);
};

const subscribe = (notify: () => void) => {
  if (subscribers.size === 0) {
    window.addEventListener('transfer-request-count', onPushedCount);
    window.addEventListener(TRANSFER_REQUESTS_UPDATED, onLocalAction);
  }
  subscribers.add(notify);
  return () => {
    subscribers.delete(notify);
    if (subscribers.size === 0) {
      window.removeEventListener('transfer-request-count', onPushedCount);
      window.removeEventListener(TRANSFER_REQUESTS_UPDATED, onLocalAction);
      loadedToken = null;
    }
  };
};

/**
 * Number of pending store transfer requests, for approvers' badges.
 * Fetched once per page load, then kept current by the existing WebSocket. No polling.
 */
export const useTransferRequestCount = (enabled: boolean): number => {
  const token = useSelector((state: RootState) => state.auth.token);
  const current = useSyncExternalStore(subscribe, () => count);

  useEffect(() => {
    if (enabled && token && loadedToken !== token) load(token);
  }, [enabled, token]);

  return enabled ? current : 0;
};
