import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { store } from './store'
import './index.css'
import App from './App.tsx'
import { initApiProgressTracker } from './services/apiProgressTracker'

// Initialize the global API progress tracker to automatically intercept fetch requests
initApiProgressTracker();

// Disable inspect options (context menu and keyboard shortcuts) if running as a standalone PWA
const isStandalone = () => {
  return window.matchMedia('(display-mode: standalone)').matches ||
    window.matchMedia('(display-mode: window-controls-overlay)').matches ||
    (navigator as any).standalone;
};

document.addEventListener('contextmenu', event => {
  if (isStandalone()) {
    event.preventDefault();
  }
});

document.addEventListener('keydown', event => {
  if (isStandalone()) {
    // Disable F12
    if (event.key === 'F12' || event.keyCode === 123) {
      event.preventDefault();
    }
    // Disable Ctrl+Shift+I, J, C (Windows) or Cmd+Option+I, J, C (Mac)
    if ((event.ctrlKey || event.metaKey) && event.shiftKey &&
      ['I', 'i', 'J', 'j', 'C', 'c'].includes(event.key)) {
      event.preventDefault();
    }
    // Disable Ctrl+U or Cmd+U (View Source)
    if ((event.ctrlKey || event.metaKey) && ['U', 'u'].includes(event.key)) {
      event.preventDefault();
    }
  }
});

// A tab left open across a deployment can ask for a page file that no longer exists.
// Reload once to pick up the new version; if it fails again soon after, show the error.
window.addEventListener('vite:preloadError', (event) => {
  const lastReload = Number(sessionStorage.getItem('chunk-reload-at') || 0);
  if (Date.now() - lastReload < 30_000) return;
  sessionStorage.setItem('chunk-reload-at', String(Date.now()));
  event.preventDefault();
  window.location.reload();
});

import { registerSW } from 'virtual:pwa-register'

  // Store the native PWA install prompt
  ; (window as any).__pwaInstallPrompt = null

window.addEventListener('beforeinstallprompt', (event) => {
  console.log('PWA install prompt available')

  // Prevent Chrome from automatically showing its own prompt
  event.preventDefault()

    // Save the event for our Install App button
    ; (window as any).__pwaInstallPrompt = event

  // Tell React that the install prompt is ready
  window.dispatchEvent(
    new Event('pwaInstallReady')
  )
})

window.addEventListener('appinstalled', () => {
  console.log('PWA installed successfully')

    ; (window as any).__pwaInstallPrompt = null
})

registerSW({
  immediate: true,

  onRegisteredSW(swUrl, registration) {
    console.log(
      'Service Worker registered:',
      swUrl
    )

    console.log(
      'Registration:',
      registration
    )
  },

  onRegisterError(error) {
    console.error(
      'Service Worker registration failed:',
      error
    )
  },
})

createRoot(
  document.getElementById('root')!
).render(
  <Provider store={store}>
    <App />
  </Provider>
)
