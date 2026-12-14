import type { DashboardOverviewPayload, OverviewModule } from '@/api/dashboardTabs';
import { overviewModulesForDisplay } from '@/pages/workspace/learner/overviewFacts';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import { moduleDate } from './employerModuleTimelineData';

export const employerModuleKey = (module: { id: string; title: string }) => {
  const title = module.title.trim().replace(/\s+/g, ' ').toLowerCase();
  return title ? `title:${title}` : `id:${module.id}`;
};

/** Add available progress for distinct source modules, once per learner. */
export function combinedModulePercent(values: (number | null | undefined)[]) {
  const available = values.filter((value): value is number => value != null && Number.isFinite(value));
  return available.length ? Math.min(100, available.reduce((sum, value) => sum + Math.max(0, Math.min(100, value)), 0)) : null;
}

export function employerModuleSelection(records: EmployerLearningRecords, id?: string) {
  if (!id) return '';
  const module = Object.values(records).flatMap(record => record.data?.programme || []).find(row => row.id === id);
  return module ? employerModuleKey(module) : id;
}

export function employerModuleGroups(data?: DashboardOverviewPayload) {
  const facts = new Map(overviewModulesForDisplay(data?.modules || []).map(module => [module.id, module]));
  const groups = new Map<string, { id: string; title: string; percent: number | null; start: string; end: string; facts: OverviewModule[] }>();
  const seen = new Set<string>();
  for (const row of data?.programme || []) {
    if (/\S.*ksbs/i.test(row.title.trim())) continue;
    if (seen.has(row.id)) continue;
    seen.add(row.id);
    const id = employerModuleKey(row);
    const group = groups.get(id) || { id, title: row.title.trim().replace(/\s+/g, ' '), percent: null, start: '', end: '', facts: [] };
    group.percent = combinedModulePercent([group.percent, row.percent]);
    const fact = facts.get(row.id);
    const start = moduleDate(fact?.start), end = moduleDate(fact?.end);
    if (start && (!group.start || start < group.start)) group.start = start;
    if (end && (!group.end || end > group.end)) group.end = end;
    if (fact) group.facts.push(fact);
    groups.set(id, group);
  }
  return [...groups.values()];
}

/** Raw counts in journey tooltips retain all the grouped source evidence. */
export function combinedModuleFacts(group: ReturnType<typeof employerModuleGroups>[number]): OverviewModule | undefined {
  if (!group.facts.length) return undefined;
  const sum = (get: (fact: OverviewModule) => number | null | undefined, facts = group.facts) => {
    const values = facts.map(get);
    return values.length && values.every((value): value is number => value != null && Number.isFinite(value))
      ? values.reduce((total, value) => total + value, 0) : null;
  };
  // A title-only empty placeholder is not a second source of hours. Retain
  // incomplete evidence for real activities instead of turning it into zero.
  const hoursFacts = group.facts.filter(fact => !fact.id.startsWith('unlinked:') || fact.activities.total > 0
    || fact.hoursProgress?.actual != null || fact.hoursProgress?.planned != null);
  return { id: group.id, title: group.title, start: group.start, end: group.end,
    activities: { completed: sum(fact => fact.activities.completed)!, total: sum(fact => fact.activities.total)! },
    hours: { actual: sum(fact => fact.hours.actual), planned: sum(fact => fact.hours.planned) },
    hoursProgress: { actual: sum(fact => fact.hoursProgress?.actual, hoursFacts), planned: sum(fact => fact.hoursProgress?.planned, hoursFacts) },
    attendance: group.facts.every(fact => fact.attendance) ? { attended: sum(fact => fact.attendance?.attended)!, total: sum(fact => fact.attendance?.total)! } : null,
    ksb: group.facts.every(fact => fact.ksb) ? { completed: sum(fact => fact.ksb?.completed)!, total: sum(fact => fact.ksb?.total)! } : null,
  };
}
