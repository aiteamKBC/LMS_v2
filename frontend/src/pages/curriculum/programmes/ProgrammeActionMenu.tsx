import { useCallback, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { AppIcon } from '@/components/feature/AppIcon';
import { focusableIn, useFloatingPanel } from '@/components/ui/floatingPanel';
import styles from './programmes.module.css';

export type ProgrammeAction = {
  label: string;
  icon: string;
  onSelect: () => void;
  title?: string;
  disabled?: boolean;
  destructive?: boolean;
};

export function ProgrammeActionMenu({ programmeName, actions }: { programmeName: string; actions: ProgrammeAction[] }) {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const focusLast = useRef(false);
  const dismiss = useCallback(() => setOpen(false), []);
  const { triggerRef, panelRef, style } = useFloatingPanel<HTMLButtonElement, HTMLDivElement>({ open, onDismiss: dismiss, maxHeight: 320 });
  const close = () => {
    setOpen(false);
    triggerRef.current?.focus({ preventScroll: true });
  };

  useLayoutEffect(() => {
    if (!open) return;
    const items = focusableIn(panelRef.current);
    (focusLast.current ? items.at(-1) : items[0])?.focus({ preventScroll: true });
  }, [open, panelRef]);

  const onMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const items = focusableIn(panelRef.current);
      if (!items.length) return;
      const index = items.indexOf(document.activeElement as HTMLElement);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
        : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    } else if (event.key === 'Tab') {
      close();
    }
  };

  return <>
    <button ref={triggerRef} type="button" className={styles.menuTrigger}
      aria-label={`Actions for ${programmeName}`} aria-haspopup="menu" aria-expanded={open}
      aria-controls={open ? menuId : undefined}
      onClick={event => { event.stopPropagation(); focusLast.current = false; setOpen(previous => !previous); }}
      onKeyDown={event => {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault(); event.stopPropagation();
          focusLast.current = event.key === 'ArrowUp'; setOpen(true);
        }
      }}>
      Actions <AppIcon className="ri-more-2-fill" />
    </button>
    {open && createPortal(<div ref={panelRef} id={menuId} role="menu" aria-label={`Actions for ${programmeName}`}
      className={styles.actionMenu} style={style} onClick={event => event.stopPropagation()} onKeyDown={onMenuKeyDown}>
      {actions.map(action => <button key={action.label} type="button" role="menuitem"
        className={`${styles.menuItem} ${action.destructive ? styles.menuDestructive : ''}`}
        disabled={action.disabled} title={action.title}
        onClick={() => { close(); action.onSelect(); }}>
        <AppIcon className={action.icon} /> {action.label}
      </button>)}
    </div>, document.body)}
  </>;
}
