import { LiveHub } from './LiveHub';
import { Link, useSearchParams } from 'react-router-dom';
import { Internal } from './internal/Internal';
import { isInternal } from './internal/data';
import { useAuth } from '@/hooks/useAuth';
import { mayAccessRoute } from '@/lib/routeAccess';
import { WorkspaceSwitcher } from '@/components/feature/WorkspaceSwitcher';
import { QualityHubShell } from './QualityHubShell';
import {
  ActionsOverview,
  CallAnalytics,
  Coverage,
  ExecutiveOverview,
  FeedbackAnalytics,
  SessionAnalytics,
} from './Analytics';
import { CallQueue, Findings, PlanList, SessionWorkspace, TeachingList, TicketList } from './Operations';
import { RecordDetail } from './RecordDetail';
import type { hubLocation } from './location';
import styles from './QualityHub.module.css';
import { ManagerToday } from './ManagerToday';

export default function QualityHub({ preview = false }: { preview?: boolean } = {}) {
  const { auth, isInitialized, logout } = useAuth();
  const [params] = useSearchParams();
  if (!isInitialized)
    return (
      <main className={styles.root}>
        <div className={styles.container}>
          <p role="status">Checking workspace access…</p>
        </div>
      </main>
    );
  if (!auth.isAuthenticated || !auth.account || !mayAccessRoute('/workspace/quality-hub', auth.account)) {
    return (
      <main className={styles.root}>
        <div className={styles.container}>
          <h1>Super admin access required</h1>
          <p>Quality Hub is available to the LMS super admin.</p>
          <Link to="/choose-workspace">Back to workspaces</Link>
        </div>
      </main>
    );
  }
  if (!preview && isInternal(params)) {
    return <Internal userName={auth.account.displayName || 'Super admin'} onLogout={logout} workspaceSwitcher={<WorkspaceSwitcher />} />;
  }
  return (
    <QualityHubShell
      preview={preview}
      onLogout={logout}
      userName={auth.account.displayName || 'Super admin'}
      identity={{ email: auth.account.email, role: auth.account.role }}
      workspaceSwitcher={<WorkspaceSwitcher />}
      capabilities={{
        modes: ['executive', 'manager', 'team'],
        canAllocate: preview,
        canRequestAnalysis: false,
        canReview: preview,
      }}
    >
      {(location) =>
        !preview ? (
          <LiveHub location={location} key={location.mode + location.page + location.tab} />
        ) : (
          <>
            <HubView location={location} />
            {location.record && (
              <RecordDetail
                key={location.record}
                id={location.record}
                readOnly={location.mode === 'executive'}
              />
            )}
            {location.mode === 'executive' && (
              <footer className={styles.footer}>
                KBC Quality Hub · Sample dates use UK time · Read-only
              </footer>
            )}
          </>
        )
      }
    </QualityHubShell>
  );
}
function HubView({
  location: { mode, page, tab },
}: {
  location: NonNullable<ReturnType<typeof hubLocation>>;
}) {
  if (mode === 'executive') {
    if (page === 'sessions') return <SessionAnalytics executive human={tab === 'human'} />;
    if (page === 'coverage') return <Coverage />;
    if (page === 'calls') return <CallAnalytics />;
    if (page === 'feedback') return <FeedbackAnalytics />;
    if (page === 'actions') return <ActionsOverview />;
    return <ExecutiveOverview />;
  }
  if (page === 'teaching') return <TeachingList />;
  if (page === 'feedback') return tab === 'findings' ? <Findings /> : <FeedbackAnalytics detailed />;
  if (mode === 'team') {
    if (page === 'calls') return <CallQueue />;
    if (page === 'tickets') return <TicketList team />;
    return <SessionWorkspace team />;
  }
  if (page === 'today') return <ManagerToday preview />;
  if (page === 'calls') return <CallAnalytics manager />;
  if (page === 'reports') return tab === 'calls' ? <CallQueue embedded /> : <SessionWorkspace />;
  if (page === 'tickets') return <TicketList />;
  if (page === 'plans') return <PlanList />;
  return tab === 'calls' ? <CallAnalytics manager /> : <SessionAnalytics human={tab === 'human'} />;
}
