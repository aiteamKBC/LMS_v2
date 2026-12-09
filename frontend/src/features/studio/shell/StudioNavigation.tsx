import { ArrowLeftRight } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { STUDIO_NAVIGATION } from '../shared/navigation';
import { studioBasePath } from '../learning/model';
import styles from './studioShell.module.css';

interface StudioNavigationProps {
  onNavigate?: () => void;
  onSwitchToTab: () => void;
}

export function StudioNavigation({ onNavigate, onSwitchToTab }: StudioNavigationProps) {
  const base = studioBasePath();
  return (
    <div className={styles.navigationFrame}>
      <nav className={styles.navigation} aria-label="Studio navigation">
        {STUDIO_NAVIGATION.map(item => {
          const Icon = item.icon;
          const to = item.to === '/studio' ? base : `${base}${item.to.slice('/studio'.length)}`;
          return (
            <NavLink
              key={item.id}
              to={to}
              end={item.to === '/studio'}
              onClick={onNavigate}
              className={({ isActive }) => [styles.navigationLink, isActive ? styles.navigationLinkActive : ''].filter(Boolean).join(' ')}
            >
              <Icon aria-hidden="true" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>
      <button type="button" className={styles.switchButton} onClick={onSwitchToTab}>
        <ArrowLeftRight aria-hidden="true" />
        <span>Switch to Tab View</span>
      </button>
    </div>
  );
}
