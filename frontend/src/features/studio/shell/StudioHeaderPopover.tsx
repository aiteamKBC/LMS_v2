import { X } from 'lucide-react';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';

/** Shared non-modal navbar panel; each feature retains its own data and actions. */
export function StudioHeaderPopover({ title, description, icon, label, triggerContent, compact = false, tone = 'navigation', busy, onOpen, children }: {
  title: string; description: string; icon: ReactNode; label?: string;
  triggerContent: (open: boolean) => ReactNode;
  compact?: boolean; tone?: 'navigation' | 'coaching' | 'attention'; busy?: boolean; onOpen: () => void;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const { pathname } = useLocation();
  const close = () => { setOpen(false); trigger.current?.focus(); };
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    panel.current?.focus();
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !container.current?.contains(event.target)) setOpen(false);
    };
    // Disabling "Mark as read" can release focus to the body in Chromium.
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setOpen(false); trigger.current?.focus(); }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); };
  }, [open]);

  return <div data-studio-tone={tone} ref={container} className={compact ? 'shrink-0' : 'min-w-0'}
    onBlur={event => { if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
    <button ref={trigger} type="button" aria-label={label} aria-expanded={open} aria-controls={id} aria-haspopup="dialog" aria-busy={busy || undefined}
      onClick={() => { if (open) setOpen(false); else { onOpen(); setOpen(true); } }}
      className={`relative flex min-h-11 max-w-full items-center rounded-xl border text-sm font-semibold text-[var(--studio-content-ink)] transition-colors hover:bg-[var(--studio-content-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)] ${compact ? 'h-11 w-11 justify-center' : 'gap-2 px-3 py-2 text-left'} ${open ? 'border-[var(--studio-content-border)] bg-[var(--studio-content-surface)]' : 'border-transparent bg-white'}`}>
      {triggerContent(open)}
    </button>
    {open && <div ref={panel} id={id} role="dialog" aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`} tabIndex={-1}
      className="absolute right-0 top-[calc(100%+0.75rem)] z-40 max-h-[calc(100dvh-12rem)] w-[28rem] max-w-[calc(100vw-2rem)] overflow-y-auto overscroll-contain rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] text-[var(--studio-text)] shadow-[var(--studio-popover-shadow)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--studio-focus)]">
      <div className="flex items-start gap-3 border-b border-[var(--studio-border)] p-5">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)]">{icon}</span>
        <div className="min-w-0 flex-1"><h2 id={`${id}-title`} className="text-base font-semibold">{title}</h2>
          <p id={`${id}-description`} className="mt-1 text-sm leading-5 text-[var(--studio-text-muted)]">{description}</p></div>
        <button type="button" onClick={close} aria-label={`Close ${title}`} className="grid h-9 w-9 shrink-0 place-items-center rounded-lg hover:bg-[var(--studio-content-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--studio-focus)]"><X size={18} aria-hidden="true" /></button>
      </div>
      {children(close)}
    </div>}
  </div>;
}
