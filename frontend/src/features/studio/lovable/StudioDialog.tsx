import { useEffect, useId, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

/** Portal host allows canonical time/conflict dialogs to remain above the activity. */
export function StudioDialog({ title, onClose, children, drawer = false, opaqueBackdrop = false, wide = false }: {
  title: string; onClose: () => void; children: ReactNode; drawer?: boolean; opaqueBackdrop?: boolean; wide?: boolean;
}) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const focus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const app = document.getElementById('root');
    const previousInert = app?.inert;
    if (app) app.inert = true;
    panel.current?.focus();
    const keydown = (event: KeyboardEvent) => {
      // The shared engine may own a nested confirmation dialog. Let it handle its keys.
      const dialogs = [...document.querySelectorAll<HTMLElement>('[role="dialog"], [role="alertdialog"]')]
        .filter(el => !el.closest('[inert], [hidden]') && (el === panel.current || el.getClientRects().length));
      if (dialogs.at(-1) !== panel.current) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); }
      if (event.key !== 'Tab') return;
      const items = [...(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]') ?? [])]
        .filter(el => !el.closest('[hidden], [inert]') && el.getClientRects().length);
      const first = items[0], last = items.at(-1);
      if (!first) { event.preventDefault(); panel.current?.focus(); }
      else if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', keydown);
    return () => {
      document.removeEventListener('keydown', keydown);
      document.body.style.overflow = overflow;
      if (app) app.inert = previousInert ?? false;
      if (focus?.isConnected) focus.focus();
    };
  }, []);
  return createPortal(<div className="studio-lovable studio-dialog-layer" data-studio-dialog>
    <div className="studio-dialog-backdrop" style={opaqueBackdrop ? { background: '#172c25', backdropFilter: 'none' } : undefined} aria-hidden="true" />
    <div ref={panel} role="dialog" aria-modal="true" aria-labelledby={id} tabIndex={-1}
      className={drawer ? 'studio-dialog-panel studio-drawer' : 'studio-dialog-panel'} style={wide ? { width: 'min(100%, 72rem)' } : undefined}>
      <h2 id={id} className="sr-only">{title}</h2>
      <button type="button" className="studio-dialog-close" onClick={onClose} aria-label={`Close ${title}`}><X size={18} /></button>
      {children}
    </div>
  </div>, document.body);
}
