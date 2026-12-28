import { useCallback, useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import type { RootState } from '../store';
import { API_URL, TRANSFER_REQUESTS_UPDATED } from '../pages/stores/transferTypes';

const POLL_MS = 60_000;

/**
 * Number of pending store transfer requests, for admins' sidebar badge.
 * Refreshes on an interval, on transfer notifications, and after local actions.
 */
export const useTransferRequestCount = (enabled: boolean): number => {
  const token = useSelector((state: RootState) => state.auth.token);
  const [count, setCount] = useState(0);

  const load = useCallback(async () => {
    if (!enabled || !token) return;
    try {
      const res = await fetch(`${API_URL}/stores/transfer-requests/pending-count/`, {
        headers: { Authorization: `Token ${token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setCount(Number(data.pending) || 0);
      }
    } catch {
      // keep last known count
    }
  }, [enabled, token]);

  useEffect(() => {
    if (!enabled) {
      setCount(0);
      return;
    }
    load();
    const id = window.setInterval(load, POLL_MS);
    const onNotification = (e: Event) => {
      const type = (e as CustomEvent).detail?.notification_type;
      if (typeof type === 'string' && type.startsWith('store_transfer')) load();
    };
    window.addEventListener(TRANSFER_REQUESTS_UPDATED, load);
    window.addEventListener('notification-received', onNotification);
    return () => {
      window.clearInterval(id);
      window.removeEventListener(TRANSFER_REQUESTS_UPDATED, load);
      window.removeEventListener('notification-received', onNotification);
    };
  }, [enabled, load]);

  return count;
};
