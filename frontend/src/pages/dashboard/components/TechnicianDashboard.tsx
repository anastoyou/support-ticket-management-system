import React, { useState, useEffect, useCallback } from 'react';
import { useLocation } from 'react-router-dom';
import { useSelector } from 'react-redux';
import type { RootState } from '../../../store';
import { StatCard } from './StatCard';
import { Wrench, Clock, Receipt, CheckCircle2, Award, PlusCircle, AlertTriangle, Palmtree, MapPin, Phone, User, X } from 'lucide-react';
import { getCompletionBadgeClasses, TimeSheetModal } from '../../../components/timesheet/TimeSheetModal';
import { LeaveRequestModal } from '../../../components/timesheet/LeaveRequestModal';
import type { WorkerWaitingBundle } from '../../finance/types';
import Can from '@/hooks/Can';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const WhatsAppIcon: React.FC<{ className?: string }> = ({ className = 'w-4 h-4' }) => (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className={className}>
        <path d="M12.031 2C6.51 2 2.02 6.49 2.02 12.011c0 1.766.461 3.49 1.337 5.011L2 22l5.095-1.336a9.97 9.97 0 0 0 4.936 1.303h.004c5.52 0 10.01-4.49 10.01-10.011C22.045 6.49 17.552 2 12.031 2Zm5.826 14.222c-.246.693-1.44 1.326-1.99 1.404-.507.074-1.15.105-1.855-.118-.428-.136-.977-.318-1.681-.622-2.956-1.277-4.887-4.26-5.035-4.458-.148-.198-1.204-1.602-1.204-3.055 0-1.454.762-2.169 1.032-2.465.271-.296.591-.37.788-.37.197 0 .394.002.567.01.182.009.426-.069.666.508.246.592.836 2.047.91 2.195.074.148.123.321.025.518-.099.198-.148.321-.296.494-.148.173-.312.386-.445.518-.148.148-.302.309-.13.605.172.296.766 1.264 1.645 2.048 1.13 1.007 2.083 1.32 2.379 1.468.296.148.469.123.641-.074.173-.198.74-.862.937-1.158.198-.296.395-.247.666-.148.271.099 1.725.814 2.021.962.296.148.493.222.567.345.074.124.074.715-.172 1.408Z" />
    </svg>
);

const formatWhatsAppDigits = (raw: string): string => {
    const cleaned = raw.trim().replace(/[\s\-()]/g, '');
    if (!cleaned) return '';
    if (cleaned.startsWith('+')) return cleaned.slice(1).replace(/\D/g, '');
    if (cleaned.startsWith('00')) return cleaned.slice(2).replace(/\D/g, '');
    const digits = cleaned.replace(/\D/g, '');
    if (!digits) return '';
    if (digits.length === 8) return `965${digits}`;
    if (digits.length === 10) return `91${digits}`;
    if (digits.length === 11 && digits.startsWith('0')) return `91${digits.slice(1)}`;
    return digits;
};

interface TechnicianDashboardProps {
    data: any;
    loading: boolean;
}

export const TechnicianDashboard: React.FC<TechnicianDashboardProps> = ({ data, loading }) => {
    const { token } = useSelector((state: RootState) => state.auth);
    const location = useLocation();

    const summary = data?.summary || {};
    const financials = data?.financials || {};
    const worklogSummary = data?.worklog_summary || {};
    const myPerfList = data?.worker_performance || [];
    const myPerf = myPerfList.length > 0 ? myPerfList[0] : null;

    // Time Sheet modal and today's summary state
    const [initialLogId, setInitialLogId] = useState<number | undefined>(() => {
        const urlParams = new URLSearchParams(window.location.search);
        const logId = urlParams.get('log');
        return logId ? Number(logId) : undefined;
    });
    const [initialDate, setInitialDate] = useState<string | undefined>(() => {
        const urlParams = new URLSearchParams(window.location.search);
        return urlParams.get('date') || undefined;
    });
    const [isTimeSheetOpen, setIsTimeSheetOpen] = useState(() => {
        const urlParams = new URLSearchParams(window.location.search);
        return Boolean(urlParams.get('log') || urlParams.get('timesheet'));
    });

    useEffect(() => {
        const urlParams = new URLSearchParams(location.search);
        const logId = urlParams.get('log');
        const timesheet = urlParams.get('timesheet');
        if (logId || timesheet) {
            if (logId) setInitialLogId(Number(logId));
            if (urlParams.get('date')) setInitialDate(urlParams.get('date') || undefined);
            setIsTimeSheetOpen(true);
        }
    }, [location.search]);

    const [todayHours, setTodayHours] = useState<number>(0);
    const [todayPct, setTodayPct] = useState<number>(0);
    const [isLeaveModalOpen, setIsLeaveModalOpen] = useState<boolean>(false);
    const [waitingBundles, setWaitingBundles] = useState<WorkerWaitingBundle[]>([]);
    const [isWaitingBannerDismissed, setIsWaitingBannerDismissed] = useState<boolean>(false);

    const fetchWaitingPaymentBundles = useCallback(async () => {
        if (!token) return;
        try {
            const res = await fetch(`${API_URL}/finance/claim/worker-payments/`, {
                headers: { Authorization: `Token ${token}` },
            });
            if (res.ok) {
                const wpData = await res.json();
                const list: WorkerWaitingBundle[] = Array.isArray(wpData?.waiting_bundles)
                    ? wpData.waiting_bundles.filter((b: WorkerWaitingBundle) => b.status === 'Approved')
                    : [];
                setWaitingBundles(list);
            }
        } catch (err) {
            console.error('Failed to fetch waiting payment status:', err);
        }
    }, [token]);

    const fetchTodayTimesheet = useCallback(async () => {
        if (!token) return;
        try {
            const todayStr = new Date().toISOString().split('T')[0];
            const res = await fetch(`${API_URL}/maintenance/worklog/timesheet/?date=${todayStr}`, {
                headers: { Authorization: `Token ${token}` },
            });
            if (res.ok) {
                const resData = await res.json();
                setTodayHours(resData.total_booked_hours || 0);
                setTodayPct(resData.completion_percentage || 0);
            }
        } catch (err) {
            console.error('Failed to fetch today timesheet summary:', err);
        }
    }, [token]);

    useEffect(() => {
        fetchTodayTimesheet();
        fetchWaitingPaymentBundles();
    }, [fetchTodayTimesheet, fetchWaitingPaymentBundles]);

    return (
        <div className="space-y-6">
            {/* Waiting in Cash Office Banner — centered popup on mobile, inline on desktop, dismissible */}
            {waitingBundles.length > 0 && !isWaitingBannerDismissed && (
                <div
                    onClick={(e) => {
                        if (e.target === e.currentTarget) setIsWaitingBannerDismissed(true);
                    }}
                    className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-[1px] sm:static sm:inset-auto sm:z-auto sm:block sm:p-0 sm:bg-transparent sm:backdrop-blur-none"
                >
                    <div className="w-full max-w-md max-h-[80vh] overflow-y-auto sm:w-auto sm:max-w-none sm:max-h-none sm:overflow-visible bg-surface-container border border-outline-variant border-l-4 border-l-amber-500 rounded-lg sm:rounded p-4 shadow-2xl sm:shadow-xs space-y-2.5">
                        <div className="flex items-center justify-between gap-2 pb-1.5 border-b border-outline-variant/60">
                            <span className="text-[11px] font-semibold uppercase tracking-wide text-amber-600 dark:text-amber-400">
                                Collect from in Cash Office
                            </span>
                            <button
                                type="button"
                                onClick={() => setIsWaitingBannerDismissed(true)}
                                aria-label="Close waiting payment banner"
                                title="Dismiss"
                                className="p-1 -mr-1 rounded-full text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors cursor-pointer"
                            >
                                <X className="w-3.5 h-3.5" />
                            </button>
                        </div>
                        {waitingBundles.map((wb) => {
                            const cashOfficeName = wb.collecting_point?.store_name || 'Cash Office';
                            const officerName = (
                                wb.cash_officer_name ||
                                wb.assigned_cash_officer?.full_name ||
                                wb.assigned_cash_officer?.username ||
                                wb.active_otp?.cash_officer_name ||
                                ''
                            ).trim();
                            const officerPhone = (
                                wb.cash_officer_phone ||
                                wb.assigned_cash_officer?.phone ||
                                wb.collecting_point?.phone ||
                                wb.assigned_cash_officer?.whatsapp_number ||
                                wb.collecting_point?.whatsapp_number ||
                                ''
                            ).trim();
                            const officerWhatsapp = (
                                wb.cash_officer_whatsapp ||
                                wb.assigned_cash_officer?.whatsapp_number ||
                                wb.collecting_point?.whatsapp_number ||
                                officerPhone
                            ).trim();
                            const dialPhone = officerPhone.replace(/[^+\d]/g, '');
                            const waDigits = formatWhatsAppDigits(officerWhatsapp);

                            return (
                                <div
                                    key={wb.claim_id}
                                    className="flex flex-wrap items-center justify-between gap-2.5 pb-2.5 last:pb-0 border-b border-outline-variant/60 last:border-b-0 text-xs"
                                >
                                    <div className="flex flex-col gap-1 min-w-0">
                                        <div className="flex items-center gap-2 min-w-0">
                                            <MapPin className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                                            <span className="font-semibold text-on-surface truncate">
                                                {cashOfficeName}
                                            </span>
                                        </div>
                                        <div className="flex items-center gap-1.5 text-on-surface-variant min-w-0 pl-0.5">
                                            <User className="w-3 h-3 shrink-0" />
                                            <span className="truncate">
                                                {officerName || 'Cash Officer Unassigned'}
                                            </span>
                                        </div>
                                    </div>

                                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                                        <span className="font-bold text-on-surface tabular-nums mr-1">
                                            KD {Number(wb.total_claimed_amount || 0).toFixed(3)}
                                        </span>

                                        {dialPhone ? (
                                            <a
                                                href={`tel:${dialPhone}`}
                                                title={officerName ? `Call ${officerName}: ${officerPhone}` : `Call ${officerPhone}`}
                                                aria-label={officerName ? `Call ${officerName}` : 'Call Cash Officer'}
                                                className="w-8 h-8 rounded-full inline-flex items-center justify-center bg-sky-600 hover:bg-sky-700 text-white shadow-xs transition-all active:scale-95"
                                            >
                                                <Phone className="w-4 h-4 shrink-0" />
                                            </a>
                                        ) : (
                                            <span
                                                title="Cash officer phone not available"
                                                aria-label="Cash officer phone not available"
                                                className="w-8 h-8 rounded-full inline-flex items-center justify-center border border-outline-variant bg-surface-container-low text-on-surface-variant opacity-40 cursor-not-allowed"
                                            >
                                                <Phone className="w-4 h-4 shrink-0" />
                                            </span>
                                        )}

                                        {waDigits ? (
                                            <a
                                                href={`https://wa.me/${waDigits}`}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                title={officerName ? `WhatsApp ${officerName}: ${officerWhatsapp}` : `WhatsApp ${officerWhatsapp}`}
                                                aria-label={officerName ? `WhatsApp ${officerName}` : 'WhatsApp Cash Officer'}
                                                className="w-8 h-8 rounded-full inline-flex items-center justify-center bg-[#25D366] hover:bg-[#20bd5a] text-white shadow-xs transition-all active:scale-95"
                                            >
                                                <WhatsAppIcon className="w-4 h-4 shrink-0" />
                                            </a>
                                        ) : (
                                            <span
                                                title="Cash officer WhatsApp not available"
                                                aria-label="Cash officer WhatsApp not available"
                                                className="w-8 h-8 rounded-full inline-flex items-center justify-center border border-outline-variant bg-surface-container-low text-on-surface-variant opacity-40 cursor-not-allowed"
                                            >
                                                <WhatsAppIcon className="w-4 h-4 shrink-0" />
                                            </span>
                                        )}
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}

            {/* Quick Action Mobile Header */}
            <div className="bg-surface-container border border-outline-variant rounded p-4 flex flex-wrap items-center justify-between shadow-xs">
                <div className="flex items-center gap-2">
                    <div className="w-8 h-8 rounded-full bg-primary-container/10 text-primary flex items-center justify-center font-bold text-xs">
                        <Wrench className="w-4 h-4" />
                    </div>
                    <h2 className="text-xs font-semibold text-on-surface">Technician Portal</h2>

                </div>
                <a
                    href="/tickets/all"
                    className="
            ml-auto
            bg-primary hover:bg-primary-container
            text-on-primary text-xs font-medium
            px-3 py-1.5 rounded
            inline-flex items-center gap-1.5
            transition-colors
        "
                >
                    <Wrench className="w-3.5 h-3.5" />
                    My Assigned Jobs
                </a>

                <div className="hidden sm:flex items-center justify-end gap-2 flex-wrap w-full pt-3">
                    {/* Dedicated Apply Leave Button */}
                    <button
                        type="button"
                        onClick={() => setIsLeaveModalOpen(true)}
                        className="
                            bg-amber-500 hover:bg-amber-600
                            text-white text-xs font-semibold
                            px-3.5 py-1.5 rounded
                            inline-flex items-center gap-1.5
                            shadow-xs transition-colors cursor-pointer
                        "
                        title="Apply for Leave or view leave history"
                    >
                        <Palmtree className="w-3.5 h-3.5" />
                        <span>Apply Leave</span>
                    </button>

                    <Can permission={['can_change_my_log_time']}>
                        {/* Pure Dedicated Time Sheet Button */}
                        <button
                            type="button"
                            onClick={() => setIsTimeSheetOpen(true)}
                            className="
                                relative overflow-hidden
                                bg-surface-container hover:bg-surface-container-high
                                border border-outline/60
                                text-on-surface text-xs font-medium
                                px-3 py-1.5 rounded
                                inline-flex items-center gap-1.5
                                transition-colors cursor-pointer
                                group
                            "
                            title="Open Time Sheet to log hours and sessions"
                        >
                            {/* Fill bar for logged work % */}
                            <span
                                className={`absolute inset-y-0 left-0 overflow-hidden transition-all duration-1000 ease-out ${getCompletionBadgeClasses(todayPct)}`}
                                style={{
                                    width: `${Math.min(100, Math.max(0, todayPct))}%`
                                }}
                            >
                                <span className="
                                    absolute inset-y-0 -left-1/2 w-1/2
                                    bg-gradient-to-r from-transparent via-white/40 to-transparent
                                    animate-[shimmer_2s_ease-in-out_infinite]
                                " />
                            </span>

                            <span className="relative z-10 flex items-center gap-1.5">
                                <Clock className="w-3.5 h-3.5 text-primary" />
                                <span>Time Sheet</span>
                                <span className="font-semibold tabular-nums">
                                    {todayHours}h / 10h
                                </span>
                                <span className="text-[10px] opacity-80">
                                    ({todayPct}%)
                                </span>
                            </span>
                        </button>
                    </Can>
                </div>
            </div>

            {/* Personal KPI Cards */}
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-4 gap-4">
                <StatCard
                    title="My Active Jobs"
                    value={summary.in_progress || 0}
                    subtext={`${summary.open || 0} Open Assigned`}
                    icon={<Wrench className="w-4 h-4" />}
                    badgeColor={summary.in_progress > 0 ? 'warning' : 'success'}
                    loading={loading}
                />
                <StatCard
                    title="Logged Work Hours"
                    value={`${worklogSummary.total_logged_hours || 0} hrs`}
                    subtext={`Planned: ${worklogSummary.total_planned_hours || 0} hrs`}
                    icon={<Clock className="w-4 h-4" />}
                    badgeColor="primary"
                    loading={loading}
                />
                <StatCard
                    title="Efficiency Rating"
                    value={`${myPerf?.efficiency_pct || 100}%`}
                    subtext={myPerf?.efficiency_pct >= 95 ? 'Ahead of Schedule' : 'On Track'}
                    icon={<Award className="w-4 h-4" />}
                    badgeColor={myPerf?.efficiency_pct >= 95 ? 'success' : 'primary'}
                    loading={loading}
                />
                <StatCard
                    title="Completed Tickets"
                    value={summary.completed || 0}
                    subtext={`${myPerf?.on_time_pct || 100}% On-Time`}
                    icon={<CheckCircle2 className="w-4 h-4" />}
                    badgeColor="success"
                    loading={loading}
                />
            </div>

            {/* Performance Summary Banner */}
            {myPerf && (
                <div className="border border-outline-variant rounded bg-surface-container p-4 space-y-3">
                    <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-on-surface flex items-center gap-1.5">
                            <Award className="w-4 h-4 text-emerald-500" /> My Performance Summary (This Period)
                        </span>
                        <span className="text-xs font-semibold text-emerald-600">
                            {myPerf.on_time_pct}% On-Time Delivery
                        </span>
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center">
                        <div className="p-2.5 rounded bg-surface-container-low border border-outline-variant">
                            <div className="text-[10px] text-on-surface-variant">Allocated Hours</div>
                            <div className="text-sm font-semibold text-on-surface mt-0.5">{myPerf.planned_hours} hrs</div>
                        </div>
                        <div className="p-2.5 rounded bg-surface-container-low border border-outline-variant">
                            <div className="text-[10px] text-on-surface-variant">Actual Logged</div>
                            <div className="text-sm font-semibold text-on-surface mt-0.5">{myPerf.logged_hours} hrs</div>
                        </div>
                        <div className="p-2.5 rounded bg-surface-container-low border border-outline-variant">
                            <div className="text-[10px] text-on-surface-variant">Jobs Resolved</div>
                            <div className="text-sm font-semibold text-emerald-600 mt-0.5">{myPerf.completed_jobs} Jobs</div>
                        </div>
                        <div className="p-2.5 rounded bg-surface-container-low border border-outline-variant">
                            <div className="text-[10px] text-on-surface-variant">Efficiency Index</div>
                            <div className="text-sm font-semibold text-primary mt-0.5">{myPerf.efficiency_pct}%</div>
                        </div>
                    </div>
                </div>
            )}

            {/* Mobile Device Floating Action Buttons (FAB Cluster) */}
            <div className="sm:hidden fixed bottom-6 right-4 z-40 flex flex-col items-end gap-2 select-none">
                {/* Apply Leave Button */}
                <button
                    type="button"
                    onClick={() => setIsLeaveModalOpen(true)}
                    className="
                        bg-amber-500 hover:bg-amber-600 active:bg-amber-700
                        text-white text-xs font-semibold
                        h-9 px-3.5 rounded-full
                        inline-flex items-center gap-1.5
                        shadow-md shadow-amber-500/25
                        transition-transform duration-150 active:scale-95 cursor-pointer
                    "
                    title="Apply for Leave or view leave history"
                >
                    <Palmtree className="w-3.5 h-3.5" />
                    <span>Apply Leave</span>
                </button>

                {/* Time Sheet Button */}
                <Can permission={['can_change_my_log_time']}>
                    <button
                        type="button"
                        onClick={() => {
                            setInitialLogId(undefined);
                            setInitialDate(undefined);
                            setIsTimeSheetOpen(true);
                        }}
                        className="
                            relative overflow-hidden
                            bg-surface-container hover:bg-surface-container-high
                            border border-outline-variant
                            text-on-surface text-xs font-medium
                            h-10 px-3.5 rounded-full
                            inline-flex items-center gap-2
                            shadow-lg shadow-black/20
                            transition-transform duration-150 active:scale-95 cursor-pointer
                        "
                        aria-label={`Open time sheet. ${todayHours} hours logged, ${todayPct}% complete.`}
                        title="Time Sheet"
                    >
                        {/* Progress fill bar */}
                        <span
                            className={`absolute inset-y-0 left-0 overflow-hidden transition-all duration-700 ease-out opacity-25 ${getCompletionBadgeClasses(todayPct)}`}
                            style={{
                                width: `${Math.min(100, Math.max(0, todayPct))}%`
                            }}
                        />

                        <Clock className="w-3.5 h-3.5 text-primary shrink-0 relative z-10" />
                        <span className="relative z-10 font-bold">Time Sheet</span>

                        <span className="relative z-10 text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-primary text-on-primary tabular-nums">
                            {todayPct}%
                        </span>
                    </button>
                </Can>
            </div>

            <TimeSheetModal
                isOpen={isTimeSheetOpen}
                initialEditingWorklogId={initialLogId}
                initialDate={initialDate}
                initialCalendarOpen={!initialLogId}
                onClose={() => {
                    setIsTimeSheetOpen(false);
                    setInitialLogId(undefined);
                    const urlParams = new URLSearchParams(window.location.search);
                    if (urlParams.has('log') || urlParams.has('timesheet') || urlParams.has('date')) {
                        urlParams.delete('log');
                        urlParams.delete('timesheet');
                        urlParams.delete('date');
                        const nextQuery = urlParams.toString();
                        const newUrl = nextQuery ? `${window.location.pathname}?${nextQuery}` : window.location.pathname;
                        window.history.replaceState(null, '', newUrl);
                    }
                    fetchTodayTimesheet();
                }}
                onSessionsUpdated={fetchTodayTimesheet}
            />

            <LeaveRequestModal
                isOpen={isLeaveModalOpen}
                onClose={() => setIsLeaveModalOpen(false)}
                onLeaveUpdated={fetchTodayTimesheet}
            />
        </div>
    );
};
