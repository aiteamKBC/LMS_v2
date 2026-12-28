import type { ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  LogOut,
  ShieldCheck,
  Database,
  Bot,
  UserCheck,
  FileSearch,
  BarChart3,
  ClipboardCheck,
  FileCheck2,
  Users,
  LayoutDashboard,
  PhoneCall,
  MessageSquare,
  ListChecks,
  GraduationCap,
  Presentation,
  Ticket,
  ClipboardList,
} from 'lucide-react';
import type { HubCapabilities } from './contracts';
import { changeHubLocation, HUB_MODES, HUB_PAGES, hubLocation } from './location';
import styles from './QualityHub.module.css';

export function QualityHubShell({
  preview = true,
  capabilities,
  userName,
  children,
  onLogout,
  workspaceSwitcher,
}: {
  preview?: boolean;
  capabilities: HubCapabilities;
  userName: string;
  onLogout?: () => void;
  workspaceSwitcher?: ReactNode;
  children: (location: NonNullable<ReturnType<typeof hubLocation>>) => ReactNode;
}) {
  const [params] = useSearchParams();
  const location = hubLocation(params, capabilities.modes);
  if (!location)
    return (
      <main className={styles.root}>
        <div className={styles.container}>
          <h1>Quality Hub access required</h1>
          <p>Your account has not been granted access to this workspace.</p>
          <Link to="/choose-workspace">Back to workspaces</Link>
        </div>
      </main>
    );
  const teaching = !preview && location.mode === 'manager' && location.page === 'teaching';
  const icons = { executive: BarChart3, manager: ClipboardCheck, team: Users };
  const pageIcons = {
    overview: LayoutDashboard,
    sessions: BarChart3,
    coverage: ClipboardCheck,
    calls: PhoneCall,
    feedback: MessageSquare,
    actions: ListChecks,
    analytics: BarChart3,
    reports: FileCheck2,
    teaching: teaching ? Presentation : GraduationCap,
    tickets: Ticket,
    plans: ClipboardList,
    iqa: FileCheck2,
  };
  const href = (changes: Record<string, string | null>) => `?${changeHubLocation(params, changes)}`;
  const executive = location.mode === 'executive';
  const manager = location.mode === 'manager';
  const modes = (
    <nav className={styles.modeNav} aria-label="Quality workspace">
      {HUB_MODES.filter((row) => capabilities.modes.includes(row.id)).map((row) => {
        const Icon = icons[row.id];
        return (
          <Link
            key={row.id}
            to={href({ mode: row.id, page: null })}
            aria-current={location.mode === row.id ? 'page' : undefined}
          >
            <Icon size={15} aria-hidden="true" />
            {row.label}
          </Link>
        );
      })}
    </nav>
  );
  const pages = (
    <nav className={executive || teaching ? styles.pageNav : styles.tabNav} aria-label="Quality Hub pages">
      {HUB_PAGES[location.mode].map((row) => {
        const Icon = pageIcons[row.id];
        return (
          <Link
            key={row.id}
            to={href({ page: row.id })}
            aria-current={location.page === row.id ? 'page' : undefined}
          >
            <Icon size={executive ? 17 : 15} aria-hidden="true" />
            {row.label}
          </Link>
        );
      })}
    </nav>
  );
  const logout = onLogout && (
    <button type="button" className={styles.secondaryButton} onClick={onLogout}>
      <LogOut size={14} /> Sign out
    </button>
  );
  return (
    <div className={styles.root} data-mode={location.mode} data-page={location.page}>
      <a className={styles.skip} href="#quality-hub-content">
        Skip to content
      </a>
      <header className={styles.header}>
        <div className={styles.container}>
          <div className={styles.topbar}>
            <Link className={styles.brand} to="/choose-workspace" aria-label="LMS workspaces">
              <span className={styles.brandIcon}>
                <FileCheck2 size={20} />
              </span>
              <div>
                <strong>{executive ? 'KBC Quality Hub' : 'Quality Management'}</strong>
                <span>Kent Business College</span>
              </div>
            </Link>
            {workspaceSwitcher && <div className={styles.workspaceControl}>{workspaceSwitcher}</div>}
            {teaching ? (
              <div className={styles.roleRow}>{modes}</div>
            ) : executive ? (
              modes
            ) : (
              <span className={styles.sourceChip}>
                <Database size={13} /> {preview ? 'Sample data' : 'Quality Hub'}
              </span>
            )}
            {teaching ? <span className={styles.sourceChip}><Database size={13} />Live data</span> : <div className={styles.account}>
              <span className={styles.avatar} aria-hidden="true">
                {executive
                  ? userName
                      .split(/\s+/)
                      .filter(Boolean)
                      .slice(0, 2)
                      .map((word) => word[0])
                      .join('')
                      .toUpperCase()
                  : manager
                    ? 'QM'
                    : 'QT'}
              </span>
              <div>
                <strong>{executive ? userName : manager ? 'Quality Manager' : 'Quality Team'}</strong>
                <span>{executive ? 'Signed in' : manager ? 'Manager view' : 'Quality Team view'}</span>
              </div>
            </div>}
          </div>
          {teaching ? null : executive ? (
            pages
          ) : (
            <>
              <div className={styles.roleRow}>
                <span>Workspace</span>
                {modes}
              </div>
              <div className={styles.identity}>
                <span>
                  Signed in as <b>{userName}</b>
                </span>
                {logout}
              </div>
            </>
          )}
        </div>
      </header>
      <main className={styles.container} id="quality-hub-content" tabIndex={-1}>
        {teaching ? (
          <div className={styles.teachingNav}>
            {pages}
            <div className={styles.identity}>
              <strong><ShieldCheck size={15} /> Super Admin · Read-only</strong>
              <span>{userName}</span>
              {logout}
            </div>
          </div>
        ) : !executive && (
          <>
            {pages}
            <div className={styles.previewNotice}>
              <ShieldCheck size={15} />
              {preview ? (
                <>
                  <strong>UI preview</strong> · Sample data only
                </>
              ) : (
                <>
                  <strong>Live sources</strong> · Read-only
                </>
              )}
              <span>
                Signed in as <b>Super Admin</b>
              </span>
              {logout}
            </div>
          </>
        )}
        {manager && location.page === 'analytics' && (
          <div className={styles.sectionHeading}>
            <div>
              <h1>Quality analytics</h1>
              <p>Session and call quality · AI assessments and human reviews are shown separately.</p>
            </div>
          </div>
        )}
        {manager && location.page === 'reports' && (
          <div className={styles.sectionHeading}>
            <div>
              <h1>Detailed Reports</h1>
              <p>
                {location.tab === 'calls'
                  ? 'Inspect call evidence and monitor human reviews.'
                  : preview
                    ? 'Allocate coaches, inspect source evidence and monitor the team’s IQA reviews.'
                    : 'Inspect session evidence and review progress.'}
              </p>
            </div>
          </div>
        )}
        {!executive && location.tabs.length > 0 && (
          <nav className={styles.tabNav} aria-label="Report category">
            {location.tabs.map((row) => {
              const Icon = {
                ai: Bot,
                human: UserCheck,
                calls: PhoneCall,
                session: FileSearch,
                responses: BarChart3,
                findings: MessageSquare,
              }[row.id as 'ai' | 'human' | 'calls' | 'session' | 'responses' | 'findings'];
              return (
                <Link
                  key={row.id}
                  to={href({ tab: row.id })}
                  aria-current={location.tab === row.id ? 'page' : undefined}
                >
                  {Icon && <Icon size={15} />}
                  {row.label}
                </Link>
              );
            })}
          </nav>
        )}
        {children(location)}
      </main>
    </div>
  );
}
