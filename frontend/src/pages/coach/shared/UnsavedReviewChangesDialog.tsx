import { useEffect, useRef, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';

/**
 * Asked before the coach leaves a review that still holds unsaved answers.
 * Saving is the first choice because the answers are the point of the visit;
 * discarding stays available, and staying is the safe default on Escape.
 */
export function UnsavedReviewChangesDialog({
  saving,
  canSave,
  error,
  onSaveAndLeave,
  onLeave,
  onStay,
}: {
  saving: boolean;
  /** False once the review is read-only -- then only leaving is offered. */
  canSave: boolean;
  /** A failed save keeps the dialog open with the reason in front of the coach. */
  error?: string | null;
  onSaveAndLeave: () => void;
  onLeave: () => void;
  onStay: () => void;
}) {
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    panelRef.current?.querySelector<HTMLElement>('button:not([disabled])')?.focus();
  }, []);

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      if (!saving) onStay();
      return;
    }
    if (event.key !== 'Tab') return;
    const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not([disabled])'));
    const first = controls[0];
    const last = controls[controls.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first?.focus();
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-foreground-950/50 p-4" role="presentation">
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby="unsaved-review-title"
        className="w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl" onKeyDown={onKeyDown}>
        <div className="flex items-start gap-3">
          <AppIcon className="ri-error-warning-line mt-0.5 text-xl text-amber-600" />
          <div>
            <h2 id="unsaved-review-title" className="text-base font-bold text-foreground-900">
              {canSave ? 'Save your answers before leaving?' : 'Leave this review?'}
            </h2>
            <p className="mt-2 text-sm leading-6 text-foreground-600">
              {canSave
                ? 'This review has answers that have not been saved yet. Leaving now discards them.'
                : 'This review has changes that have not been saved. Leaving now discards them.'}
            </p>
          </div>
        </div>
        {error ? <p role="alert" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}
        <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button type="button" onClick={onStay} disabled={saving}
            className="h-10 rounded-lg border border-background-300 bg-white px-4 text-xs font-bold text-foreground-700 hover:bg-background-100 disabled:opacity-60">
            Stay on this review
          </button>
          <button type="button" onClick={onLeave} disabled={saving}
            className="h-10 rounded-lg border border-background-300 bg-white px-4 text-xs font-bold text-red-700 hover:bg-red-50 disabled:opacity-60">
            Leave without saving
          </button>
          {canSave ? (
            <button type="button" onClick={onSaveAndLeave} disabled={saving}
              className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-primary-600 px-4 text-xs font-bold text-white hover:bg-primary-700 disabled:opacity-60">
              <AppIcon className={saving ? 'ri-loader-4-line animate-spin' : 'ri-save-line'}></AppIcon>
              {saving ? 'Saving...' : 'Save draft and leave'}
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
