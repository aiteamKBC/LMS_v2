import { useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowLeftToLine, ArrowRightFromLine, BarChart3, Bot, CalendarCheck2,
  ClipboardList, FileCheck2, FileSearch, GraduationCap, Headphones,
  LogOut, Menu, MessageSquare, ShieldCheck, Ticket, UserCheck, X,
} from 'lucide-react';
import type { HubCapabilities } from './contracts';
import { HUB_MODES, useHubQuery, type hubLocation } from './location';
import styles from './QualityHub.module.css';
import '../../../components/feature/WorkspaceSidebarTheme.css';

type Location = NonNullable<ReturnType<typeof hubLocation>>;
const managerSections = [
  { label: 'Your workspace', items: [
    { id: 'today', label: 'Today', icon: CalendarCheck2 },
    { id: 'tickets', label: 'Tickets', icon: Ticket },
    { id: 'plans', label: 'Action Plans', icon: ClipboardList },
  ] },
  { label: 'Reports', items: [
    { id: 'reports', label: 'PR & MCM Reviews', icon: FileCheck2 },
    { id: 'calls', label: 'Call Quality', icon: Headphones },
    { id: 'teaching', label: 'Live Teaching', icon: GraduationCap },
    { id: 'feedback', label: 'Feedback', icon: MessageSquare },
    { id: 'analytics', label: 'Analytics', icon: BarChart3 },
  ] },
];
const teamSections = [{ label: 'Your workspace', items: [
  { id: 'iqa', label: 'IQA', icon: FileCheck2 },
  { id: 'calls', label: 'Calls', icon: Headphones },
  { id: 'tickets', label: 'Team tickets', icon: Ticket },
] }];
const teamDescriptions: Record<string, string> = {
  iqa: 'Review session evidence, AI assessments and human IQA reviews.',
  calls: 'Find a call, check its evidence and follow up on quality concerns.',
  tickets: 'Keep track of team tickets, action plans and their owners.',
};
const descriptions: Record<string, string> = {
  today: 'A clear overview of quality reviews and follow-up work.',
  analytics: 'Explore session quality. AI reports and human reviews are kept separate.',
  reports: 'Review progress reviews (PR), monthly coaching (MCM) and their supporting evidence.',
  calls: 'Explore call quality and the evidence behind each rating.',
  teaching: 'Review teaching sessions, instructors and quality concerns.',
  feedback: 'Understand feedback and follow up on internal findings.',
  tickets: 'Follow corrective work, ownership and due dates.',
  plans: 'Keep track of action plans, owners and progress.',
};
const tabIcons = { ai: Bot, human: UserCheck, calls: Headphones, session: FileSearch, responses: BarChart3, findings: MessageSquare };

export function ManagerWorkspace({ location, preview, capabilities, userName, onLogout, workspaceSwitcher, children }: {
  location: Location;
  preview: boolean;
  capabilities: HubCapabilities;
  userName: string;
  onLogout?: () => void;
  workspaceSwitcher?: ReactNode;
  children: ReactNode;
}) {
  const { href } = useHubQuery();
  const team = location.mode === 'team';
  const sections = team ? teamSections : managerSections;
  const workspaceName = team ? 'Quality Team' : 'Quality Manager';
  const navigationId = team ? 'quality-team-navigation' : 'quality-manager-navigation';
  const [collapsed, setCollapsed] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  function closeMenu() {
    if (menuOpen) {
      setMenuOpen(false);
      menuButton.current?.focus();
    }
  }
  const active = location.page === 'reports' && location.tab === 'calls' ? 'calls' : location.page;
  const title = sections.flatMap(section => section.items).find(item => item.id === active)?.label ?? 'Today';
  const date = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/London', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
  }).format(new Date());
  const initials = userName.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join('').toUpperCase();
  return (
    <div className={`${styles.root} ${styles.managerWorkspace}`} data-mode={location.mode} data-page={location.page}
      data-collapsed={collapsed} data-menu-open={menuOpen}>
      <a className={styles.skip} href="#quality-hub-content">Skip to content</a>
      <aside className={`${styles.managerSidebar} kbc-workspace-sidebar`} id={navigationId} aria-label={`${workspaceName} navigation`}
        onKeyDown={event => { if (event.key === 'Escape' && menuOpen) { event.preventDefault(); closeMenu(); } }}>
        <div className={styles.managerSidebarPattern} aria-hidden="true" />
        <Link className={styles.managerBrand} to="/choose-workspace" aria-label="LMS workspaces">
          <img className={styles.managerLogo} src="/assets/kbc-sidebar-logo.svg" alt="Kent Business College" />
          <span className={styles.managerMonogram} aria-hidden="true">KBC</span>
          <span className={styles.managerSidebarLabel}><strong>Quality Management</strong></span>
        </Link>
        <nav className={styles.managerNavigation} aria-label="Quality Hub pages">
          {sections.map(section => <div className={styles.managerNavGroup} key={section.label}>
            <p className={styles.managerSidebarLabel}>{section.label}</p>
            {section.items.map(({ id, label, icon: Icon }) => <Link key={id}
              to={href({ page: id })} aria-current={active === id ? 'page' : undefined}
              aria-label={label} title={collapsed ? label : undefined} onClick={closeMenu}>
              <Icon size={20} aria-hidden="true" /><span className={styles.managerSidebarLabel}>{label}</span>
            </Link>)}
          </div>)}
        </nav>
        <div className={styles.managerSidebarFooter}>
          <button className={styles.managerCollapse} type="button" onClick={() => setCollapsed(value => !value)}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed}>
            {collapsed ? <ArrowRightFromLine size={19} aria-hidden="true" /> : <ArrowLeftToLine size={19} aria-hidden="true" />}
            <span className={styles.managerSidebarLabel}>Collapse sidebar</span>
          </button>
          <div className={styles.managerProfile}>
            <span className={styles.managerAvatar} aria-hidden="true">{initials || (team ? 'QT' : 'QM')}</span>
            <span className={styles.managerSidebarLabel}><strong>{userName}</strong><small>{workspaceName} view</small></span>
          </div>
          {onLogout && <button className={styles.managerSignOut} type="button" onClick={onLogout} aria-label="Sign out">
            <LogOut size={18} aria-hidden="true" /><span className={styles.managerSidebarLabel}>Sign out</span>
          </button>}
        </div>
      </aside>
      <header className={styles.managerHeader}>
        <div className={styles.managerTitle}>
          <button ref={menuButton} className={styles.managerMenu} type="button" aria-label={menuOpen ? 'Close navigation' : 'Open navigation'}
            aria-expanded={menuOpen} aria-controls={navigationId} onClick={() => setMenuOpen(value => !value)}>
            {menuOpen ? <X size={22} /> : <Menu size={22} />}
          </button>
          <h1>{title}</h1>
        </div>
        <div className={styles.managerHeaderTools}>
          <span className={styles.managerDate}>{date} <small>UK</small></span>
          {workspaceSwitcher && <div className={styles.workspaceControl}>{workspaceSwitcher}</div>}
          <nav className={styles.managerModes} aria-label="Quality workspace">
            {HUB_MODES.filter(mode => capabilities.modes.includes(mode.id)).map(mode => <Link key={mode.id}
              to={href({ mode: mode.id, page: null })} aria-current={mode.id === location.mode ? 'page' : undefined}>
              {mode.label}
            </Link>)}
          </nav>
        </div>
      </header>
      <main className={styles.managerMain} id="quality-hub-content" tabIndex={-1}>
        <div className={styles.managerIntro}>
          <p>{(team ? teamDescriptions : descriptions)[active]}</p>
          <span className={styles.managerSource}><ShieldCheck size={15} aria-hidden="true" />
            {preview ? <><strong>UI preview</strong> · Sample data only</> : <>Live sources · Read-only</>}
          </span>
        </div>
        {location.tabs.length > 0 && <nav className={`${styles.tabNav} ${styles.managerCategories}`} aria-label="Report category">
          {location.tabs.map(tab => {
            const Icon = tabIcons[tab.id as keyof typeof tabIcons];
            return <Link key={tab.id} to={href({ tab: tab.id })} aria-current={tab.id === location.tab ? 'page' : undefined}>
              {Icon && <Icon size={17} aria-hidden="true" />}{tab.label}
            </Link>;
          })}
        </nav>}
        {children}
      </main>
    </div>
  );
}
