import { useEffect, useRef, useState, type ReactNode } from 'react';
import { X } from 'lucide-react';

/** One mounted notebook: opening/resizing the tools never discards its edit buffer. */
export function ReadingTools({ open, onClose, children, resources = false, forceDrawer = false }: { open: boolean; onClose: () => void; children: ReactNode; resources?: boolean; forceDrawer?: boolean }) {
  const mediaQuery = '(max-width: 1023px)';
  const [compact, setCompact] = useState(() => typeof matchMedia !== 'undefined' && matchMedia(mediaQuery).matches);
  const drawer = compact || forceDrawer;
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    if (typeof matchMedia === 'undefined') return;
    const query = matchMedia(mediaQuery);
    const update = () => setCompact(query.matches);
    query.addEventListener('change', update); return () => query.removeEventListener('change', update);
  }, [mediaQuery]);
  useEffect(() => {
    if (!drawer || !open) return;
    const focus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden'; panel.current?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); }
      if (event.key !== 'Tab') return;
      const items = [...(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href], summary') ?? [])].filter(el => el.getClientRects().length);
      const first = items[0], last = items.at(-1);
      if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first?.focus(); }
    };
    document.addEventListener('keydown', key);
    return () => { document.body.style.overflow = overflow; document.removeEventListener('keydown', key); focus?.focus(); };
  }, [drawer, open]);
  return <>{drawer && open && <div className="studio-reading-tools-backdrop" aria-hidden="true" />}
    <aside ref={panel} tabIndex={-1} role={drawer && open ? 'dialog' : undefined} aria-modal={drawer && open || undefined}
      aria-label={resources ? 'Reading resources' : 'Notebook and reading settings'} className={`studio-reading-tools${resources ? ' studio-reading-resources' : ''}`} data-drawer={drawer} data-open={open}
      >
      <button className="studio-reading-tools-close" aria-label={resources ? 'Close reading resources' : 'Close reading settings and notebook'} onClick={onClose}><X size={18} /></button>
      {children}
    </aside></>;
}
