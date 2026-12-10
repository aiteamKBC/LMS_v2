import { ArrowLeftRight, FileText, ChevronDown, LogOut, Menu } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { StudioReminderBell } from '../reminders/StudioReminderSummary';
import { StudioCoachingDropdown } from '../coaching/StudioCoachingDropdown';
import styles from './studioShell.module.css';
import { studioHomeHref } from '../learning/model';

interface StudioHeaderProps {
  pageLabel: string;
  displayName: string | null | undefined;
  email?: string | null;
  onOpenNavigation: () => void;
  onLogout: () => void;
}

function initialsFor(name: string | null | undefined): string {
  const parts = (name || 'Learner').trim().split(/\s+/).filter(Boolean);
  return parts.slice(0, 2).map(part => part[0]?.toUpperCase()).join('') || 'L';
}

export function StudioHeader({
  pageLabel,
  displayName,
  email,
  onOpenNavigation,
  onLogout,
}: StudioHeaderProps) {
  const { kind, learnerId } = useParams<{ kind?: string; learnerId?: string }>();
  const viewSwitchHref = kind && learnerId ? `/workspace/learner/${kind}/${learnerId}` : '/learning-view';
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const closeOnOutside = (event: MouseEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', closeOnOutside);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('mousedown', closeOnOutside);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [open]);

  return (
    <header className={styles.header}>
      <div className={styles.mobileBrand}>
        <button type="button" className={styles.mobileMenuButton} onClick={onOpenNavigation}
          aria-label="Open Studio navigation">
          <Menu aria-hidden="true" />
        </button>
        <img src="/assets/kbc-logo.png" alt="Kent Business College" />
      </div>
      <nav className={styles.breadcrumbs} aria-label="Breadcrumb">
        <Link to={studioHomeHref()}>Transformation Studio</Link>
        {pageLabel !== 'Home' && <><span aria-hidden="true">/</span><span aria-current="page">{pageLabel}</span></>}
      </nav>
      <div className={`${styles.account} flex items-center gap-1`} ref={container}>
        <StudioCoachingDropdown onOpen={() => setOpen(false)} />
        <StudioReminderBell onOpen={() => setOpen(false)} />
        <Link to={`${studioHomeHref()}/learning-record`} className="rounded-xl p-3 hover:bg-[var(--studio-accent-surface)]" aria-label="Open learning record"><FileText size={20} aria-hidden="true" /></Link>
        <button type="button" className={styles.accountButton} aria-expanded={open}
          aria-controls={menuId} onClick={() => setOpen(value => !value)}>
          <span className={styles.avatar} aria-hidden="true">{initialsFor(displayName)}</span>
          <span className={styles.accountName}>{displayName || 'Learner account'}</span>
          <ChevronDown aria-hidden="true" />
        </button>
        {open && (
          <div className={styles.accountMenu} id={menuId} role="menu" aria-label="Studio account">
            <div className={styles.accountIdentity}>
              <strong>{displayName || 'Learner account'}</strong>
              {email && <span>{email}</span>}
            </div>
            <Link role="menuitem" to={viewSwitchHref} onClick={() => setOpen(false)}>
              <ArrowLeftRight aria-hidden="true" />Switch learning view
            </Link>
            <button type="button" role="menuitem" onClick={() => { setOpen(false); onLogout(); }}>
              <LogOut aria-hidden="true" />Sign out
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
