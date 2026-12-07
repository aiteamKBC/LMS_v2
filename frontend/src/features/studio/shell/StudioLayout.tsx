import { useCallback, useEffect, useState } from 'react';
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection } from '@/features/learning-view/session';
import { studioPageForPath } from '../shared/navigation';
import { StudioHeader } from './StudioHeader';
import { StudioMobileNavigation } from './StudioMobileNavigation';
import { StudioNavigation } from './StudioNavigation';
import tokens from '../shared/studioTokens.module.css';
import styles from './studioShell.module.css';

export default function StudioLayout() {
  const { auth, logout } = useAuth();
  const account = auth.account;
  const location = useLocation();
  const navigate = useNavigate();
  const [mobileNavigationOpen, setMobileNavigationOpen] = useState(false);
  const page = studioPageForPath(location.pathname);

  useEffect(() => {
    if (account?.role === 'learner') rememberLearningViewSelection(account.id, 'studio');
  }, [account?.id, account?.role]);

  useEffect(() => setMobileNavigationOpen(false), [location.pathname]);

  const switchToTab = useCallback(() => {
    if (account) rememberLearningViewSelection(account.id, 'tab');
    navigate('/learner/home');
  }, [account, navigate]);

  return (
    <div className={[tokens.theme, styles.shell].join(' ')}>
      <a className={styles.skipLink} href="#studio-main-content">Skip to Studio content</a>
      <aside className={styles.sidebar}>
        <LinkLogo />
        <StudioNavigation onSwitchToTab={switchToTab} />
      </aside>
      <div className={styles.workspace}>
        <StudioHeader
          pageLabel={page.label}
          displayName={account?.displayName}
          email={account?.email}
          onOpenNavigation={() => setMobileNavigationOpen(true)}
          onLogout={logout}
        />
        <main id="studio-main-content" className={styles.main} tabIndex={-1}>
          <Outlet />
        </main>
      </div>
      <StudioMobileNavigation
        open={mobileNavigationOpen}
        onClose={() => setMobileNavigationOpen(false)}
        onSwitchToTab={switchToTab}
      />
    </div>
  );
}

function LinkLogo() {
  return (
    <Link className={styles.logo} to="/studio" aria-label="Transformation Studio home">
      <img src="/assets/kbc-logo.png" alt="Kent Business College" />
      <span>Transformation Studio</span>
    </Link>
  );
}
