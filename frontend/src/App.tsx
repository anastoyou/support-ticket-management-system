import React, { lazy, Suspense, useState, useEffect } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { useSelector, useDispatch } from 'react-redux';
import {
  FileText, Store, Wrench, User, Receipt, BarChart3, Settings
} from 'lucide-react';
import { DashboardLayout } from './components/DashboardLayout';
import { ProtectedRoute } from './components/ProtectedRoute';
import { ThemeToggleOverlay } from './components/ThemeToggleOverlay';
import { PlaceholderView } from './components/PlaceholderView';
import type { RootState } from './store';
import { setCredentials, clearCredentials } from './store/authSlice';
import { enablePushNotifications } from './services/pushNotifications';

import { LogoLoader } from './components/LogoLoader';

// Page Views
import { LoginView } from './pages/LoginView';
// import { TicketsView } from './pages/TicketsView';
import PageTitle from './PageTitle';
import { PwaInstallPrompt } from './components/PwaInstallPrompt';
import { OfflineUploadIndicator } from './components/OfflineUploadIndicator';

import { WebSocketListener } from './components/WebSocketListener';
import { PushNotificationPrompt } from './components/PushNotificationPrompt';
import { ProfileCompletionModal } from './components/ProfileCompletionModal';
import { StoreCompletionModal } from './components/StoreCompletionModal';
import { SignatureCompletionModal } from './components/SignatureCompletionModal';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

// Each page is downloaded when it is first opened, so the first load only carries what it needs.
const lazyPage = (load: () => Promise<React.ComponentType>): React.FC => {
  const Page = lazy(async () => ({ default: await load() }));
  return () => (
    <Suspense fallback={
      // 7rem leaves room for the header and page padding, so no scrollbar appears.
      <div className="flex min-h-[calc(100dvh-7rem)] w-full items-center justify-center">
        <LogoLoader label="Loading..." />
      </div>
    }>
      <Page />
    </Suspense>
  );
};

const SignupView = lazyPage(() => import('./pages/SignupView').then(m => m.SignupView));
const ForgotPasswordView = lazyPage(() => import('./pages/ForgotPasswordView').then(m => m.ForgotPasswordView));
const ApprovalPendingView = lazyPage(() => import('./pages/ApprovalPendingView').then(m => m.ApprovalPendingView));
const DashboardView = lazyPage(() => import('./pages/DashboardView').then(m => m.DashboardView));
const StoresView = lazyPage(() => import('./pages/StoresView').then(m => m.StoresView));
const MaintenanceView = lazyPage(() => import('./pages/MaintenanceView').then(m => m.MaintenanceView));
const WorkforceView = lazyPage(() => import('./pages/WorkforceView').then(m => m.WorkforceView));
const ReportsView = lazyPage(() => import('./pages/ReportsView').then(m => m.ReportsView));
const FinanceView = lazyPage(() => import('./pages/FinanceView').then(m => m.FinanceView));
const WorkerPaymentView = lazyPage(() => import('./pages/finance/WorkerPaymentView').then(m => m.WorkerPaymentView));
const ComplaintsView = lazyPage(() => import('./pages/ComplaintsView').then(m => m.ComplaintsView));
const SelfTransferView = lazyPage(() => import('./pages/stores/SelfTransferView').then(m => m.SelfTransferView));
const TransferRequestsView = lazyPage(() => import('./pages/stores/TransferRequestsView').then(m => m.TransferRequestsView));
const ServerControlView = lazyPage(() => import('./pages/system/ServerControlView').then(m => m.ServerControlView));
const TicketsView = lazyPage(() => import('./pages/ticket/TicketsView').then(m => m.TicketsView));
const TicketHistoryView = lazyPage(() => import('./pages/ticket/TicketHistoryView').then(m => m.TicketHistoryView));
const Test = lazyPage(() => import('./Test').then(m => m.default));


// Theme helper functions
const getInitialTheme = (): boolean => {
  if (typeof window !== 'undefined' && window.localStorage) {
    const storedPrefs = window.localStorage.getItem('color-theme');
    if (typeof storedPrefs === 'string') {
      return storedPrefs === 'dark';
    }
    const userMedia = window.matchMedia('(prefers-color-scheme: dark)');
    if (userMedia.matches) {
      return true;
    }
  }
  return false;
};

const App: React.FC = () => {
  const [isDark, setIsDark] = useState<boolean>(getInitialTheme());
  const dispatch = useDispatch();
  const token = useSelector((state: RootState) => state.auth.token);
  const [refetching, setRefetching] = useState<boolean>(!!token);

  useEffect(() => {
    const root = window.document.documentElement;
    if (isDark) {
      root.classList.add('dark');
      localStorage.setItem('color-theme', 'dark');
    } else {
      root.classList.remove('dark');
      localStorage.setItem('color-theme', 'light');
    }
  }, [isDark]);

  useEffect(() => {
    if (!token) {
      setRefetching(false);
      return;
    }

    const refetchProfile = async () => {
      try {
        const response = await fetch(`${API_URL}/accounts/profile/`, {
          headers: {
            'Authorization': `Token ${token}`,
            'Content-Type': 'application/json'
          }
        });
        if (response.ok) {
          const data = await response.json();
          dispatch(setCredentials({
            token,
            user: data.user,
            permissions: data.permissions,
            accessibleStores: data.accessible_stores
          }));
        } else {
          dispatch(clearCredentials());
        }
      } catch (err) {
        console.error('Failed to refetch user profile:', err);
      } finally {
        setRefetching(false);
      }
    };

    refetchProfile();
  }, [token, dispatch]);

  // Auto-subscribe to push notifications on successful login if browser permission is already granted
  useEffect(() => {
    if (token && 'Notification' in window && Notification.permission === 'granted') {
      enablePushNotifications().catch(err => {
        console.warn('Failed to auto-subscribe push notifications on login:', err);
      });
    }
  }, [token]);

  if (refetching) {
    return <LogoLoader fullScreen label="Loading profile..." />;
  }

  return (
    <div className="min-h-screen bg-surface dark:bg-dark-surface text-on-surface dark:text-dark-on-surface transition-colors duration-200">
      <Router>
        <PageTitle />
        <WebSocketListener />
        <PushNotificationPrompt />
        <ProfileCompletionModal />
        <StoreCompletionModal />
        <SignatureCompletionModal />
        <ThemeToggleOverlay isDark={isDark} setIsDark={setIsDark} />
        <Routes>
          <Route path="/login" element={<LoginView />} />
          <Route path="/signup" element={<SignupView />} />
          <Route path="/forgot-password" element={<ForgotPasswordView />} />
          <Route path="/approval-pending" element={<ApprovalPendingView />} />

          {/* Dashboard and Subpage Routes wrapped with DashboardLayout */}
          <Route path="/" element={
            <ProtectedRoute>
              <DashboardLayout>
                <DashboardView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/dashboard" element={
            <ProtectedRoute>
              <DashboardLayout>
                <DashboardView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/tickets/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <TicketsView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/ticket/:ticketId/history" element={
            <ProtectedRoute>
              <DashboardLayout>
                <TicketHistoryView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/stores/transfer-request" element={
            <ProtectedRoute>
              <DashboardLayout>
                <TransferRequestsView />
              </DashboardLayout>
            </ProtectedRoute>
          } />
          <Route path="/stores/tranfer-request" element={<Navigate to="/stores/transfer-request" replace />} />

          <Route path="/self-transfer" element={
            <ProtectedRoute>
              <DashboardLayout>
                <SelfTransferView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/stores/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <StoresView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/maintenance/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <MaintenanceView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/workforce/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <WorkforceView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/workforce/:subpage/:section" element={
            <ProtectedRoute>
              <DashboardLayout>
                <WorkforceView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/reports/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <ReportsView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/finance/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <FinanceView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/worker/payment" element={
            <ProtectedRoute>
              <DashboardLayout>
                <WorkerPaymentView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/complaints/:subpage" element={
            <ProtectedRoute>
              <DashboardLayout>
                <ComplaintsView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/system/restart" element={
            <ProtectedRoute>
              <DashboardLayout>
                <ServerControlView />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="/complaints" element={
            <ProtectedRoute>
              <DashboardLayout>
                <ComplaintsView />
              </DashboardLayout>
            </ProtectedRoute>
          } />



          <Route path="/test" element={
            <ProtectedRoute>
              <DashboardLayout>
                <Test />
              </DashboardLayout>
            </ProtectedRoute>
          } />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        <PwaInstallPrompt />
        <OfflineUploadIndicator />
      </Router>
    </div>
  );
};

export default App;
