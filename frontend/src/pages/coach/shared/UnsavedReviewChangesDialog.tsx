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
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    panelRef.current?.querySelector<HTMLElement>('button:not([disabled])')?.focus();
    return () => { if (previouslyFocused?.isConnected) previouslyFocused.focus(); };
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
    <div className="fixed inset-0 z-[60] flex items-center justify-center overflow-y-auto bg-foreground-950/50 p-4" role="presentation">
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby="unsaved-review-title" aria-describedby="unsaved-review-description"
        className="my-auto max-h-[calc(100dvh-2rem)] w-full max-w-lg overflow-y-auto rounded-2xl border border-background-200 bg-white p-5 shadow-2xl sm:p-6" onKeyDown={onKeyDown}>
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-700">
            <AppIcon className="ri-error-warning-line text-xl" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="unsaved-review-title" className="text-lg font-bold leading-6 text-foreground-900">
              {canSave ? 'Save your answers before leaving?' : 'Leave this review?'}
            </h2>
            <p id="unsaved-review-description" className="mt-2 text-sm leading-6 text-foreground-600">
              {canSave
                ? 'This review has answers that have not been saved yet. Leaving now discards them.'
                : 'This review has changes that have not been saved. Leaving now discards them.'}
            </p>
          </div>
        </div>
        {error ? <p role="alert" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null}
        <div className="mt-6 space-y-3">
          {canSave ? (
            <button type="button" onClick={onSaveAndLeave} disabled={saving}
              className="inline-flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-primary-600 px-4 py-2.5 text-center text-sm font-bold leading-5 text-white hover:bg-primary-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600 disabled:opacity-60">
              <AppIcon className={saving ? 'ri-loader-4-line animate-spin' : 'ri-save-line'}></AppIcon>
              {saving ? 'Saving...' : 'Save draft and leave'}
            </button>
          ) : null}
          <div className="grid grid-cols-2 gap-3">
            <button type="button" onClick={onStay} disabled={saving}
              className="min-h-12 rounded-xl border border-background-300 bg-white px-3 py-2.5 text-center text-sm font-semibold leading-5 text-foreground-700 hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600 disabled:opacity-60">
              Stay on this review
            </button>
            <button type="button" onClick={onLeave} disabled={saving}
              className="min-h-12 rounded-xl border border-red-200 bg-white px-3 py-2.5 text-center text-sm font-semibold leading-5 text-red-700 hover:bg-red-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-red-600 disabled:opacity-60">
              Leave without saving
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
