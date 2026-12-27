import type { DashboardOverviewPayload, OverviewModule } from '@/api/dashboardTabs';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { overviewModulesForDisplay } from '@/pages/workspace/learner/overviewFacts';
import { learnerKey, reviewState, type DashboardAttendance, type DashboardReviews, type Loadable } from './employerDashboardData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import { combinedModulePercent, employerModuleGroups, employerModuleSelection } from './employerModuleGroups';

export const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;
export const ratio = (done: unknown, total: unknown) => finite(done) && finite(total) && total > 0 ? Math.min(100, done / total * 100) : null;
export const mean = (values: (number | null | undefined)[]) => {
  const available = values.filter(finite);
  return { value: available.length ? available.reduce((sum, value) => sum + value, 0) / available.length : null, available: available.length };
};

function moduleKsbRate(modules: OverviewModule[]) {
  // Recorded evidence omits unattempted points. Use the assigned module
  // denominators, and never present incomplete mappings as full progress.
  if (!modules.length || modules.some(module => !finite(module.ksb?.completed) || !finite(module.ksb?.total))) return null;
  return ratio(modules.reduce((sum, module) => sum + module.ksb!.completed, 0),
    modules.reduce((sum, module) => sum + module.ksb!.total, 0));
}

export function ksbAvailability(record: Loadable<DashboardOverviewPayload> | undefined) {
  const modules = record?.status === 'ready' ? record.data?.modules || [] : [];
  const missing = modules.filter(module => !finite(module.ksb?.completed) || !finite(module.ksb?.total));
  const mapped = modules.map(module => module.ksb || (module.ksbMapping && {
    completed: module.ksbMapping.mappedCompleted, total: module.ksbMapping.mappedTotal,
  })).filter(points => finite(points?.completed) && finite(points?.total));
  const status = !record || record.status === 'loading' ? 'loading'
    : record.status === 'error' ? 'error' : !modules.length ? 'no-modules'
      : missing.length ? 'incomplete' : moduleKsbRate(modules) == null ? 'no-points' : 'ready';
  const knownCompleted = mapped.reduce((sum, points) => sum + points!.completed, 0);
  const knownTotal = mapped.reduce((sum, points) => sum + points!.total, 0);
  return { status, missing, missingActivities: missing.reduce((sum, module) =>
    sum + (finite(module.ksbMapping?.missingActivities) ? module.ksbMapping.missingActivities : 0), 0),
    knownCompleted, knownTotal, mappedPercent: ratio(knownCompleted, knownTotal) };
}

function assignmentRate(modules: OverviewModule[]) {
  // Missing fields remain unavailable, including older server responses.
  if (!modules.length || modules.some(module => !module.assignments)) return null;
  return ratio(modules.reduce((sum, module) => sum + module.assignments!.submitted, 0),
    modules.reduce((sum, module) => sum + module.assignments!.total, 0));
}

function submittedAssignments(modules: OverviewModule[]) {
  if (!modules.length || modules.some(module => !finite(module.assignments?.submitted))) return null;
  return modules.reduce((sum, module) => sum + module.assignments!.submitted, 0);
}

function chartAssignmentCounts(modules: OverviewModule[]) {
  const subjects = new Set<string>();
  return modules.flatMap(module => {
    const assignments = module.assignments;
    if (!assignments) return [null];
    const subject = assignments?.subject;
    if (assignments.total > 0 || !subject) return [assignments];
    if (subjects.has(subject.key)) return [];
    subjects.add(subject.key);
    return [subject];
  });
}

function chartAssignmentRate(modules: OverviewModule[]) {
  const counts = chartAssignmentCounts(modules);
  if (counts.some(row => row == null)) return null;
  return ratio(counts.reduce((sum, row) => sum + row!.submitted, 0), counts.reduce((sum, row) => sum + row!.total, 0));
}

export function employerPerformance(learners: EmployerLearnerCard[], records: EmployerLearningRecords,
  attendance: DashboardAttendance, reviews: DashboardReviews) {
  const rows = learners.map(learner => {
    const key = learnerKey(learner);
    const payload = records[key]?.data;
    const register = attendance[key]?.data;
    return { learner, attendance: register && register.sessions > 0 && finite(register.attendanceRate) ? register.attendanceRate : null,
      assignments: assignmentRate(payload?.modules || []), submittedAssignments: submittedAssignments(payload?.modules || []),
      hours: finite(learner.otjhProgress?.actual) ? learner.otjhProgress.actual : null,
      otj: ratio(learner.otjhProgress?.actual, learner.otjhProgress?.planned),
      ksb: moduleKsbRate(payload?.modules || []),
      ksbAvailability: ksbAvailability(records[key]),
      reviews: ratio(payload?.reviews?.completed, payload?.reviews?.total) };
  });
  const rates = [mean(rows.map(row => row.attendance)), mean(rows.map(row => row.assignments)),
    mean(rows.map(row => row.otj)), mean(rows.map(row => row.ksb)), mean(rows.map(row => row.reviews))];
  const events = learners.flatMap(learner => {
    const resource = reviews[learnerKey(learner)];
    return resource?.status === 'ready' ? resource.data || [] : [];
  });
  const submissions = rows.map(row => row.submittedAssignments).filter(finite);
  // Give all five indicators equal weight; assignment and review cards still show counts.
  const performance = mean(rates.map(rate => rate.value));
  // The card can show known progress while incomplete KSB results remain
  // excluded from the full-performance indicator.
  const mappedKsbs = { ...mean(rows.map(row => row.ksbAvailability.mappedPercent)),
    partialLearners: rows.filter(row => row.ksbAvailability.status === 'incomplete'
      && row.ksbAvailability.mappedPercent != null).length };
  return { rows, rates, performance, hours: mean(rows.map(row => row.hours)),
    mappedKsbs,
    submissions: { value: submissions.length ? submissions.reduce((sum, value) => sum + value, 0) : null, available: submissions.length },
    reviewCount: events.length, completedReviews: events.filter(event => reviewState(event) === 'completed').length,
    reviewsAvailable: learners.filter(learner => reviews[learnerKey(learner)]?.status === 'ready').length };
}

export function modulePerformance(learners: EmployerLearnerCard[], records: EmployerLearningRecords, selected: string) {
  const selectedKey = employerModuleSelection(records, selected);
  const rows = learners.flatMap(learner => {
    if (selectedKey) {
      const group = employerModuleGroups(records[learnerKey(learner)]?.data).find(module => module.id === selectedKey);
      if (!group?.facts.length) return [];
      return [{ learner, values: [
        combinedModulePercent(group.facts.map(module => ratio(module.hours.actual, module.hours.planned))),
        combinedModulePercent(group.facts.map(module => ratio(module.ksb?.completed, module.ksb?.total))),
        combinedModulePercent(chartAssignmentCounts(group.facts).map(row => row ? ratio(row.submitted, row.total) : null)),
        combinedModulePercent(group.facts.map(module => ratio(module.attendance?.attended, module.attendance?.total))),
      ] }];
    }
    const modules = overviewModulesForDisplay(records[learnerKey(learner)]?.data?.modules || [])
      .filter(module => !selected || module.id === selected);
    if (!modules.length) return [];
    const sum = (get: (module: OverviewModule) => number | null | undefined) => {
      const values = modules.map(get);
      return values.every(finite) ? values.reduce<number>((total, value) => total + value!, 0) : null;
    };
    return [{ learner, values: [
      ratio(sum(module => module.hours.actual), sum(module => module.hours.planned)),
      moduleKsbRate(modules),
      chartAssignmentRate(modules),
      ratio(sum(module => module.attendance?.attended), sum(module => module.attendance?.total)),
    ] }];
  });
  return { rows, measures: ['Off-the-job hours', 'KSBs', 'Assignment submission', 'Attendance'].map((label, index) => ({
    label, ...mean(rows.map(row => row.values[index])),
  })) };
}
