import React, { useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { History, Sparkles } from 'lucide-react';
import { usePermission } from '../../hooks/usePermission';
import { formatDateDMY } from './types';

export const AI_REMARK_PERMISSION = 'finance.can_see_ai_generated_remarks';

interface AiRemarkFields {
  is_ai_remark?: boolean;
  ref_remark?: string | null;
  ai_remark_at?: string | null;
}

/**
 * True when the remark was written by the AI assistant and the viewer may see that.
 * hasPermission() = superuser, OR role 'Administrator', OR the permission. The server uses the
 * same rule (can_see_ai_remarks in backend/apps/finance/services.py); keep the two in step.
 */
export const useAiRemarkVisible = (expense?: AiRemarkFields | null): boolean => {
  const { hasPermission } = usePermission();
  return Boolean(expense?.is_ai_remark) && hasPermission(AI_REMARK_PERMISSION);
};

const originalText = (expense: AiRemarkFields) => (expense.ref_remark || '').trim();

/** Small "AI" chip shown before an AI generated remark. */
export const AiRemarkBadge: React.FC<{ expense?: AiRemarkFields | null; className?: string }> = ({ expense, className = '' }) => {
  const visible = useAiRemarkVisible(expense);
  if (!visible || !expense) return null;
  return (
    <span
      className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-xs font-medium bg-secondary-container text-on-secondary-container whitespace-nowrap align-middle ${className}`}
    >
      <Sparkles className="w-3 h-3" />
      AI
    </span>
  );
};

const TOOLTIP_WIDTH = 320;
const TOOLTIP_GAP = 6;

/**
 * Wraps a remark. For an AI generated remark that has an original, hovering it shows
 * the original remark in a tooltip. Rendered in a portal so table scroll areas do not clip it.
 */
export const AiRemarkHover: React.FC<{ expense?: AiRemarkFields | null; className?: string; children: React.ReactNode }> = ({
  expense,
  className = '',
  children,
}) => {
  const visible = useAiRemarkVisible(expense);
  const anchorRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const original = visible && expense ? originalText(expense) : '';

  if (!original) return <div className={className}>{children}</div>;

  const show = () => {
    const rect = anchorRef.current?.getBoundingClientRect();
    if (!rect) return;
    const above = rect.bottom + 140 > window.innerHeight;
    const left = Math.max(8, Math.min(rect.left, window.innerWidth - TOOLTIP_WIDTH - 8));
    setPos({ top: above ? rect.top - TOOLTIP_GAP : rect.bottom + TOOLTIP_GAP, left, above });
  };

  return (
    <div ref={anchorRef} className={className} onMouseEnter={show} onMouseLeave={() => setPos(null)}>
      {children}
      {pos &&
        createPortal(
          <div
            role="tooltip"
            style={{ top: pos.top, left: pos.left, width: TOOLTIP_WIDTH, transform: pos.above ? 'translateY(-100%)' : undefined }}
            className="fixed z-1000 pointer-events-none p-2.5 rounded bg-inverse-surface text-inverse-on-surface shadow-lg space-y-1"
          >
            <div className="flex items-center gap-1.5 text-xs font-medium opacity-80">
              <History className="w-3.5 h-3.5" />
              <span>Original remark (before AI)</span>
              {expense?.ai_remark_at && <span className="ml-auto">{formatDateDMY(expense.ai_remark_at)}</span>}
            </div>
            <p className="text-xs whitespace-pre-wrap wrap-break-word">{original}</p>
          </div>,
          document.body,
        )}
    </div>
  );
};

/** Block for detail/preview views showing the original remark kept before the AI rewrite. */
export const AiOriginalRemark: React.FC<{ expense?: AiRemarkFields | null }> = ({ expense }) => {
  const visible = useAiRemarkVisible(expense);
  if (!visible || !expense) return null;
  const original = originalText(expense);
  return (
    <div className="mt-2 p-2.5 rounded border border-outline-variant bg-surface-container-low space-y-1">
      <div className="flex items-center gap-1.5 text-xs font-medium text-on-surface-variant">
        <History className="w-3.5 h-3.5" />
        <span>Original remark (before AI)</span>
        {expense.ai_remark_at && <span className="ml-auto">{formatDateDMY(expense.ai_remark_at)}</span>}
      </div>
      <p className="text-xs text-on-surface whitespace-pre-wrap">{original || 'No remark was recorded before the AI update.'}</p>
    </div>
  );
};
