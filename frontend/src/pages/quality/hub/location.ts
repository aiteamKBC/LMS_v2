import type { AssessmentKind, HubMode } from './contracts';
import { useLocation, useSearchParams } from 'react-router-dom';

// Keep dashboard filters in navigation state, separate from the Team query.
// Only ever return to a search string on this same route.
export function useReportOrigin() {
  const { state, search } = useLocation();
  if (typeof state?.reportOrigin !== 'string') return;
  const current = new URLSearchParams(search);
  if (current.get('mode') !== 'team' || current.get('page') !== 'iqa') return;
  const source = new URLSearchParams(state.reportOrigin);
  const label = source.has('record') ? 'Back to report'
    : source.get('focus') === 'highlights' ? 'Back to Quality & Impact'
    : source.get('mode') === 'executive' && !source.has('classic') ? 'Back to Internal Quality'
    : 'Back to session list';
  return { search: '?' + source.toString(), label, direct: state.direct === true };
}

export function useHubQuery() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const inspectionNav = useReportOrigin() ? { state, replace: true } : undefined;
  return { params, inspectionNav, update: (values: Record<string, string | null>) => setParams(changeHubLocation(params, values), inspectionNav),
    href: (values: Record<string, string | null>) => `?${changeHubLocation(params, values)}` };
}

/** Start a fresh Team query so legacy criteria and dashboard filters cannot change the report. */
export function teamReports(kind?: AssessmentKind, record?: string) {
  const query = new URLSearchParams({ mode: 'team', page: 'iqa', status: 'completed', meetings: 'any' });
  if (kind) query.set('kind', kind);
  if (record) {
    query.set('record', record);
    query.set('detail', 'ai-report');
  }
  return '?' + query;
}

export const HUB_MODES: { id: HubMode; label: string }[] = [
  { id: 'executive', label: 'Executive' },
  { id: 'manager', label: 'Quality Manager' },
  { id: 'team', label: 'Quality Team' },
];

const teachingAndFeedback = [
  { id: 'teaching', label: 'Live Teaching' }, { id: 'feedback', label: 'Feedback' },
];
export const HUB_PAGES: Record<HubMode, { id: string; label: string }[]> = {
  executive: [
    { id: 'overview', label: 'Overview' }, { id: 'sessions', label: 'Session Quality' },
    { id: 'coverage', label: 'IQA Coverage' }, { id: 'calls', label: 'Call Quality' },
    { id: 'feedback', label: 'Feedback' }, { id: 'actions', label: 'Actions' },
  ],
  manager: [
    { id: 'today', label: 'Today' },
    { id: 'analytics', label: 'Analytics' }, { id: 'reports', label: 'Detailed Reports' },
    { id: 'calls', label: 'Call Quality' },
    ...teachingAndFeedback,
    { id: 'tickets', label: 'Tickets' }, { id: 'plans', label: 'Action Plans' },
  ],
  team: [
    { id: 'iqa', label: 'IQA' }, { id: 'calls', label: 'Calls' },
    ...teachingAndFeedback, { id: 'tickets', label: 'Team tickets' },
  ],
};

const feedbackTabs = [{ id: 'responses', label: 'Feedback responses' }, { id: 'findings', label: 'Internal findings' }];
export const HUB_TABS: Record<string, { id: string; label: string }[]> = {
  'manager/analytics': [
    { id: 'ai', label: 'AI session reports' }, { id: 'human', label: 'Human IQA reviews' },
    { id: 'calls', label: 'Call quality' },
  ],
  'manager/reports': [{ id: 'session', label: 'Session IQA' }, { id: 'calls', label: 'Call Quality' }],
  'manager/feedback': feedbackTabs,
  'team/feedback': feedbackTabs,
  'executive/sessions': [{ id: 'ai', label: 'AI Assessment' }, { id: 'human', label: 'Historical Human IQA' }],
};

export function hubLocation(params: URLSearchParams, allowedModes: HubMode[]) {
  const allowed = HUB_MODES.map(row => row.id).filter(id => allowedModes.includes(id));
  if (!allowed.length) return null;
  const fallback = allowed.includes('manager') ? 'manager' : allowed.includes('team') ? 'team' : allowed[0];
  const requestedMode = params.get('mode') as HubMode | null;
  const mode = requestedMode && allowed.includes(requestedMode) ? requestedMode : fallback;
  const pages = HUB_PAGES[mode];
  const page = pages.find(item => item.id === params.get('page'))?.id ?? pages[0].id;
  const tabs = HUB_TABS[`${mode}/${page}`] ?? [];
  const tab = tabs.find(item => item.id === params.get('tab'))?.id ?? tabs[0]?.id ?? '';
  return { mode, page, tab, tabs, record: params.get('record'), detailTab: params.get('detail') ?? 'summary' };
}

/** Retain filters in the URL. Scope changes close a record from the old scope. */
export function changeHubLocation(current: URLSearchParams, changes: Record<string, string | null>) {
  const next = new URLSearchParams(current);
  if (['mode','page','tab','record','detail'].some(key => Object.hasOwn(changes, key))) next.delete('criterion');
  if (['mode','page','tab'].some(key => Object.hasOwn(changes, key))) next.delete('list');
  if (Object.hasOwn(changes, 'mode') || Object.hasOwn(changes, 'page')) {
    for (const key of ['record', 'detail', 'tab', 'offset']) next.delete(key);
  } else if (Object.hasOwn(changes, 'tab')) {
    for (const key of ['record', 'detail', 'offset']) next.delete(key);
  }
  for (const [key, value] of Object.entries(changes)) {
    if (value === null || value === '') next.delete(key);
    else next.set(key, value);
  }
  return next;
}
