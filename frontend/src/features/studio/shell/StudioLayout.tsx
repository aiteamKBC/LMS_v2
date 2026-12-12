import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection } from '@/features/learning-view/session';
import { studioPageForPath } from '../shared/navigation';
import { StudioRemindersProvider } from '../reminders/StudioRemindersProvider';
import { StudioHeader } from './StudioHeader';
import { StudioMobileNavigation } from './StudioMobileNavigation';
import { StudioNavigation } from './StudioNavigation';
import tokens from '../shared/studioTokens.module.css';
import styles from './studioShell.module.css';
import { studioHomeHref } from '../learning/model';
import { StudioCoachingProvider } from '../coaching/StudioCoachingProvider';
import { StudioRouteContent } from './StudioRouteContent';
import { StudioCommunityProvider } from '../community/StudioCommunityProvider';

export default function StudioLayout() {
  const { auth, logout } = useAuth();
  const account = auth.account;
  const location = useLocation();
  const navigate = useNavigate();
  const { kind, learnerId } = useParams<{ kind?: string; learnerId?: string }>();
  const [mobileNavigationOpen, setMobileNavigationOpen] = useState(false);
  const calendarPath = kind && learnerId ? `/studio/${kind}/${learnerId}/calendar` : '/studio/calendar';
  const isCalendar = location.pathname.replace(/\/$/, '') === calendarPath;
  const pagePath = kind && learnerId ? location.pathname.replace(`/studio/${kind}/${learnerId}`, '/studio') : location.pathname;
  const page = studioPageForPath(pagePath);

  useEffect(() => {
    if (account?.role === 'learner') rememberLearningViewSelection(account.id, 'studio');
  }, [account?.id, account?.role]);

  useEffect(() => setMobileNavigationOpen(false), [location.pathname]);

  const switchToTab = useCallback(() => {
    if (account) rememberLearningViewSelection(account.id, 'tab');
    navigate(kind && learnerId ? `/workspace/learner/${kind}/${learnerId}` : '/learner/home');
  }, [account, kind, learnerId, navigate]);

  return (
    <StudioCommunityProvider><StudioCoachingProvider><StudioRemindersProvider>
    <div data-studio-shell data-studio-page={page.id} className={[tokens.theme, styles.shell].join(' ')}>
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
        <main id="studio-main-content" className={[styles.main, isCalendar ? '!w-full !p-0' : ''].filter(Boolean).join(' ')} tabIndex={-1}>
          <StudioRouteContent />
        </main>
      </div>
      <StudioMobileNavigation
        open={mobileNavigationOpen}
        onClose={() => setMobileNavigationOpen(false)}
        onSwitchToTab={switchToTab}
      />
    </div>
    </StudioRemindersProvider></StudioCoachingProvider></StudioCommunityProvider>
  );
}

function LinkLogo() {
  return (
    <Link className={styles.logo} to={studioHomeHref()} aria-label="Transformation Studio home">
      <img src="/assets/kbc-logo-teal.png" alt="Kent Business College" width={1439} height={450} />
    </Link>
  );
}
