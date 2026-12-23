import { store } from '../store';
import { startApiCall, finishApiCall, resetApiProgress } from '../store/apiProgressSlice';

let isInitialized = false;

/**
 * Checks if a URL represents an API request rather than a static asset or internal bundle file.
 */
function isApiUrl(input: RequestInfo | URL): boolean {
  try {
    let url = '';
    if (typeof input === 'string') {
      url = input;
    } else if (input instanceof Request) {
      url = input.url;
    } else if (input instanceof URL) {
      url = input.href;
    }

    if (!url) return false;

    // Filter out static assets and source maps
    if (/\.(png|jpe?g|gif|svg|webp|ico|woff2?|ttf|eot|css|js|map)(\?.*)?$/i.test(url)) {
      return false;
    }

    // Match backend API calls
    if (url.includes('/api/') || url.includes(':8000')) {
      return true;
    }

    // Match relative application API calls, excluding Vite internal scripts
    if (
      url.startsWith('/') &&
      !url.startsWith('/src/') &&
      !url.startsWith('/@') &&
      !url.startsWith('/node_modules/') &&
      !url.startsWith('/manifest.webmanifest')
    ) {
      return true;
    }

    return false;
  } catch {
    return false;
  }
}

let maintenanceCheckPending = false;

/**
 * IIS/ARR answers 502/504 while the mtracker (Daphne) service restarts.
 * Confirm the backend is really down (not just one slow request), then send the
 * user to the static maintenance page, which polls and brings them back here.
 */
async function maybeShowMaintenance(originalFetch: typeof window.fetch): Promise<void> {
  if (import.meta.env.DEV || maintenanceCheckPending) return;
  maintenanceCheckPending = true;
  try {
    const health = await originalFetch.call(window, `/?__health=${Date.now()}`, { cache: 'no-store' });
    if (health.ok) {
      maintenanceCheckPending = false;
      return;
    }
  } catch {
    maintenanceCheckPending = false;
    return; // user's own network is down: not a server restart
  }
  // flag stays set: we are leaving the page
  const back = window.location.pathname + window.location.search + window.location.hash;
  window.location.replace(`/static/maintenance.html?return=${encodeURIComponent(back)}`);
}

/**
 * Initializes the global API progress tracker by intercepting window.fetch.
 * Automatically increments global activeRequests when an API call starts and
 * decrements it when the request completes or errors out.
 */
export function initApiProgressTracker(): void {
  if (isInitialized || typeof window === 'undefined') {
    return;
  }

  isInitialized = true;
  const originalFetch = window.fetch;

  window.fetch = async function (input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
    const track = isApiUrl(input);

    if (track) {
      store.dispatch(startApiCall());
    }

    try {
      const response = await originalFetch.call(window, input, init);
      if (track && (response.status === 502 || response.status === 504)) {
        void maybeShowMaintenance(originalFetch);
      }
      return response;
    } finally {
      if (track) {
        store.dispatch(finishApiCall());
      }
    }
  };
}

/**
 * Manual triggers if any component wishes to trigger the progress bar directly.
 */
export const notifyApiStart = () => store.dispatch(startApiCall());
export const notifyApiEnd = () => store.dispatch(finishApiCall());
export const resetAllApiProgress = () => store.dispatch(resetApiProgress());
