import { X } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { StudioNavigation } from './StudioNavigation';
import styles from './studioShell.module.css';

interface StudioMobileNavigationProps {
  open: boolean;
  onClose: () => void;
  onSwitchToTab: () => void;
}

export function StudioMobileNavigation({ open, onClose, onSwitchToTab }: StudioMobileNavigationProps) {
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    closeButton.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', closeOnEscape);
    return () => document.removeEventListener('keydown', closeOnEscape);
  }, [onClose, open]);

  if (!open) return null;

  return (
    <div className={styles.mobileOverlay}>
      <button type="button" className={styles.mobileBackdrop} aria-label="Close Studio navigation" onClick={onClose} />
      <aside className={styles.mobileDrawer} role="dialog" aria-modal="true" aria-label="Studio navigation menu">
        <div className={styles.mobileDrawerHeader}>
          <img src="/assets/kbc-logo-teal.png" alt="Kent Business College" width={1439} height={450} />
          <button ref={closeButton} type="button" onClick={onClose} aria-label="Close Studio navigation">
            <X aria-hidden="true" />
          </button>
        </div>
        <StudioNavigation onNavigate={onClose} onSwitchToTab={onSwitchToTab} />
      </aside>
    </div>
  );
}
