import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode, type KeyboardEvent } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import type { DashboardPlanState } from './useDashboardPlan';
import type { Subject } from '@/pages/learner/my-learning/SubjectWorkspace';
import styles from './DashboardTabs.module.css';
import { initialDashboardTab, type DashboardTabId } from './initialDashboardTab';
import type { DashboardTabSnapshots } from '@/hooks/useDashboardTabsData';
import type { AttendanceWorkspace } from '@/api/attendanceLectures';
import type { CanonicalModuleProgress } from '@/api/moduleProgress';

const OverviewTab = lazy(() => import('./tabs/DashboardOverviewTab'));
const WeeklyTab = lazy(() => import('./tabs/DashboardWeeklyTab'));
const MonthlyTab = lazy(() => import('./tabs/DashboardMonthlyTab'));
const TrainingTab = lazy(() => import('./tabs/DashboardTrainingTab'));
const RewardsTab = lazy(() => import('./tabs/DashboardRewardsTab'));

export type { DashboardTabId };
const tabs: { id: DashboardTabId; label: string }[] = [
  { id: 'weekly', label: 'Weekly Learning' }, { id: 'monthly', label: 'Monthly Plan' }, { id: 'training', label: 'Training Plan' },
  { id: 'overview', label: 'Overview' }, { id: 'rewards', label: 'Rewards' },
];

export type DashboardTabsProps = {
  kind: LearnerKind; learnerId: string; plan: DashboardPlanState; programmeStartDate?: string | null; programmeEndDate?: string | null;
  canOpenRewards?: boolean; real?: { programmeStatus?: string }; canSeeNavItem: (id: string) => boolean;
  pageError?: string | null;
  initialWeeklyModuleId?: string;
  currentWeeklyModules?: {
    modules?: { id: string; title: string }[];
    loading: boolean; error: string; refresh: () => void;
  };
  metrics: { programmeValue?: string; programmeSummary?: string; programmePercent?: number | null; attendanceValue: string; attendanceSummary: string; attendanceTotalValue: string; attendancePercent: number | null; otjActualValue: string; otjSummary: string; otjTargetValue: string; otjTargetHours: number | null; otjPercent: number | null; ksbValue: string; ksbSummary: string; ksbPercent: number | null;
    /** First reads still pending: the stat cards show placeholders until they land. */
    attendanceLoading?: boolean; metricsLoading?: boolean };
  learningSubjects?: Subject[]; learningSubjectsLoading?: boolean; learningSubjectsError?: string | null;
  onRetryLearningSubjects?: () => void;
  overviewExtra?: ReactNode;
  /** Called when a tab is opened, so the page can start that tab's reads on demand. */
  onTabOpen?: (id: DashboardTabId) => void;
  tabData?: DashboardTabSnapshots;
  monthlyDataEnabled?: boolean;
  /** Hidden visited panels retain selection and snapshots but defer network work. */
  active?: boolean;
  attendanceWorkspace?: AttendanceWorkspace;
  programmeProgress?: CanonicalModuleProgress[];
};

export function DashboardTabs(props: DashboardTabsProps) {
  const [active, setActive] = useState<DashboardTabId>(initialDashboardTab);
  const [visited, setVisited] = useState<Set<DashboardTabId>>(() => new Set([initialDashboardTab()]));
  useEffect(() => { setVisited(current => current.has(active) ? current : new Set(current).add(active)); }, [active]);
  const activeIndex = tabs.findIndex(tab => tab.id === active);
  const activate = (id: DashboardTabId) => { props.onTabOpen?.(id); setActive(id); };
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (activeIndex + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
    activate(tabs[next].id);
    document.getElementById(`learner-dashboard-tab-${tabs[next].id}`)?.focus();
  };
  const panelProps = useMemo(() => props, [props]);
  const propsFor = (id: DashboardTabId): DashboardTabsProps => {
    const snapshot = id === 'overview' ? props.tabData?.[id] : undefined;
    return { ...panelProps, ...(snapshot ? { plan: snapshot.plan } : {}), active: active === id };
  };
  return <section className={styles.tabs} aria-label="Learner dashboard sections">
    <div className={styles.tabList} role="tablist" aria-label="Dashboard tabs">
      {tabs.map(tab => <button key={tab.id} id={`learner-dashboard-tab-${tab.id}`} type="button" role="tab" className={styles.tab}
        aria-selected={active === tab.id} aria-controls={`learner-dashboard-panel-${tab.id}`} tabIndex={active === tab.id ? 0 : -1}
        onClick={() => activate(tab.id)} onKeyDown={onKeyDown}>{tab.label}</button>)}
    </div>
    {tabs.filter(tab => visited.has(tab.id)).map(tab => <div key={tab.id} id={`learner-dashboard-panel-${tab.id}`} role="tabpanel" aria-labelledby={`learner-dashboard-tab-${tab.id}`} hidden={active !== tab.id} className={styles.panel}>
      <Suspense fallback={<div  className={styles.loading}><LoadingSkeleton label={("Loading " + String(tab.label.toLowerCase()) + "…").trim()} variant="rows" /></div>}>
        {tab.id === 'overview' && <OverviewTab {...propsFor(tab.id)} />}
        {tab.id === 'weekly' && <WeeklyTab {...propsFor(tab.id)} />}
        {tab.id === 'monthly' && <MonthlyTab {...propsFor(tab.id)} />}
        {tab.id === 'training' && <TrainingTab {...propsFor(tab.id)} />}
        {tab.id === 'rewards' && <RewardsTab {...panelProps} />}
      </Suspense>
    </div>)}
  </section>;
}
