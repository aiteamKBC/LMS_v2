import type { OverviewModule } from '@/api/dashboardTabs';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { learnerKey } from './employerDashboardData';
import { combinedModuleFacts, employerModuleGroups, employerModuleKey } from './employerModuleGroups';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';

export type JourneyEntry = {
  id: string; title: string; percent: number | null; start: string; end: string; facts?: OverviewModule;
  hoursPercent?: number | null;
};
export type JourneyPin = JourneyEntry & {
  state: 'current' | 'next' | 'skipped' | 'complete' | 'unplaced' | 'parallel';
  label: string; ahead?: string; parallelWith?: JourneyEntry[];
};
export type JourneyModule = {
  id: string; title: string; start: string; end: string; hue: number;
  programmes: Set<string>; entries: JourneyEntry[];
};

/** Completion uses the recorded hours, before any percentage display rounding. */
export function journeyHoursProgress(hours: OverviewModule['hoursProgress']): {
  percent: number | null; status: 'Complete' | 'In progress' | 'Not started' | 'Hours unavailable';
} {
  const actual = hours?.actual, planned = hours?.planned;
  if (actual == null || !Number.isFinite(actual) || actual < 0
    || planned == null || !Number.isFinite(planned) || planned <= 0) {
    return { percent: null, status: 'Hours unavailable' };
  }
  return { percent: Math.min(100, actual / planned * 100),
    status: actual >= planned ? 'Complete' : actual > 0 ? 'In progress' : 'Not started' };
}

const hoursStatus = (entry: JourneyEntry) => journeyHoursProgress(entry.facts?.hoursProgress).status;
const hasProgress = (entry: JourneyEntry) => (entry.percent ?? 0) > 0
  || (entry.facts?.hoursProgress?.actual ?? 0) > 0;
const progressLabel = (entry: JourneyEntry) => hoursStatus(entry) !== 'Hours unavailable' ? hoursStatus(entry)
  : entry.percent == null ? 'Progress unavailable' : entry.percent > 0 ? 'In progress' : 'Not started';

/** Schedule dates establish sequence. Percentages never establish an activity timestamp. */
export function journeyPins(entries: JourneyEntry[]): JourneyPin[] {
  // One current marker per learner. Completed modules keep their shading,
  // while unfinished earlier/parallel modules retain their header percentages.
  const unfinished = entries.filter(entry => hoursStatus(entry) !== 'Complete');
  const dated = unfinished.filter(entry => entry.start).sort((a, b) => a.start.localeCompare(b.start)
    || a.end.localeCompare(b.end) || a.id.localeCompare(b.id));
  const undated = unfinished.filter(entry => !entry.start);
  const unplaced = [...undated].reverse().find(hasProgress) || undated[0];
  if (!dated.length) return unplaced ? [{ ...unplaced, state: 'unplaced', label: progressLabel(unplaced) }] : [];
  const last = [...dated].reverse().find(hasProgress);
  if (!last && unplaced && hasProgress(unplaced)) {
    return [{ ...unplaced, state: 'unplaced', label: progressLabel(unplaced) }];
  }
  const current = last || dated[0];
  return [{ ...current, state: 'current', label: progressLabel(current) }];
}

export function buildJourneyTimeline(allLearners: EmployerLearnerCard[], learners: EmployerLearnerCard[], records: EmployerLearningRecords) {
  // Assign colours before filtering so a module keeps its colour across learner/module filters.
  const ids = [...new Set(allLearners.flatMap(learner => records[learnerKey(learner)]?.data?.programme.map(employerModuleKey) || []))].sort();
  const palette = [310, 65, 264, 187];
  const hues = new Map(ids.map((id, index) => [id, palette[index % palette.length]]));
  const modules = new Map<string, JourneyModule>();
  const rows = learners.map(learner => {
    const resource = records[learnerKey(learner)];
    const entries = employerModuleGroups(resource?.data).map(row => {
      // Pins show activity progress. Hours compare the combined actual and
      // planned totals, so duplicate sources cannot add up to false completion.
      const facts = combinedModuleFacts(row);
      const entry: JourneyEntry = { id: row.id, title: row.title, percent: row.percent,
        hoursPercent: journeyHoursProgress(facts?.hoursProgress).percent,
        start: row.start, end: row.end, facts };
      const group = modules.get(row.id) || { id: row.id, title: row.title, start: '', end: '',
        hue: hues.get(row.id) ?? 270, programmes: new Set<string>(), entries: [] };
      if (entry.start && (!group.start || entry.start < group.start)) group.start = entry.start;
      if (entry.end && (!group.end || entry.end > group.end)) group.end = entry.end;
      if (learner.programme) group.programmes.add(learner.programme);
      group.entries.push(entry);
      modules.set(row.id, group);
      return entry;
    });
    const pins = journeyPins(entries);
    const parallelPins: JourneyPin[] = [];
    return { learner, status: resource?.status || 'loading', entries, pins, parallelPins };
  });
  const compare = (a: JourneyModule, b: JourneyModule) => (a.start || '9999').localeCompare(b.start || '9999')
    || a.title.localeCompare(b.title) || a.id.localeCompare(b.id);
  // Cohorts can have different dates. Preserve each known non-overlapping sequence
  // instead of letting one cohort's early start reverse everyone else's module order.
  const following = new Map([...modules.keys()].map(id => [id, new Set<string>()]));
  const incoming = new Map([...modules.keys()].map(id => [id, 0]));
  for (const { entries } of rows) {
    for (const before of entries) for (const after of entries) {
      if (before.id === after.id || !before.start || !before.end || !after.start || before.end >= after.start) continue;
      if (!following.get(before.id)!.has(after.id)) {
        following.get(before.id)!.add(after.id);
        incoming.set(after.id, incoming.get(after.id)! + 1);
      }
    }
  }
  const remaining = new Map(modules);
  const ordered: JourneyModule[] = [];
  while (remaining.size) {
    const available = [...remaining.values()].filter(module => incoming.get(module.id) === 0).sort(compare);
    // Conflicting learner schedules have no shared sequence; dates break the tie.
    const next = available[0] || [...remaining.values()].sort(compare)[0];
    ordered.push(next);
    remaining.delete(next.id);
    for (const id of following.get(next.id)!) incoming.set(id, incoming.get(id)! - 1);
  }
  return { rows, modules: ordered };
}
