import type { ModuleCatalogueItem, ModuleComponent, ModuleWeek, ModuleWeekSessionPlan } from './moduleAuthoringData';

export function exceptionalDate(component: ModuleComponent, includeDraft = false, module?: ModuleCatalogueItem): string {
  const { readingWeekApproval, readingWeekRequest, sessionDate } = component.settings || {};
  if (!sessionDate || component.type !== 'live-session') return '';
  if (includeDraft && readingWeekRequest === component.id) return String(sessionDate);
  if (typeof readingWeekApproval !== 'string' || !readingWeekApproval) return '';
  // For presentation only. The server verifies the signature and stored scope.
  try {
    const { scope } = JSON.parse(readingWeekApproval.slice(0, readingWeekApproval.lastIndexOf(':')));
    if (module && (scope?.[0] !== module.catalogueId || scope[1] !== (module.cohortId || '') || scope[2] !== (module.groupId || ''))) return '';
    return scope?.[3] === component.weekId && scope[4] === component.id && scope[5] === sessionDate ? String(sessionDate) : '';
  } catch {
    return '';
  }
}

export function nextReadingWeekDate(
  module: ModuleCatalogueItem, week: ModuleWeek, plan: ModuleWeekSessionPlan, number: number,
) {
  const window = plan.closedWeeks?.find(item => item.weekNumber === number);
  if (!window) return null;
  const used = new Set([...module.weekStructure.flatMap(item => item.components), ...week.components].filter(item => item.type === 'live-session')
    .map(item => String(item.settings.sessionDate || '')));
  const candidates = (plan.slots?.length ? plan.slots : plan.sessions)
    .filter(slot => slot.weekNumber === number && slot.date >= window.startDate && slot.date <= window.endDate);
  const slot = candidates.find(item => !used.has(item.date)
    && !window.holidays.some(h => h.startDate <= item.date && item.date <= (h.endDate || h.startDate))
    && !(module.calendarPolicy?.weekendDays || []).includes(item.day));
  return { window, slot };
}

export function blockedException(plan: ModuleWeekSessionPlan | null | undefined, date: string) {
  if (!plan || !date) return true;
  const window = plan.closedWeeks?.find(item => date >= item.startDate && date <= item.endDate);
  return !plan.sessions.some(item => item.date === date)
    || Boolean(window?.holidays.some(h => h.startDate <= date && date <= (h.endDate || h.startDate)));
}

export function exceptionBooked(component: ModuleComponent) {
  const s = component.settings;
  return Boolean(s.teamsLiveSessionId || s.teamsEventId || s.teamsOccurrenceId || s.extraTeamsMeetingUrl
    || s.teamsMeetingUrl || s.liveSessionUrl || s.liveSessionLinkOverride || Number(s.teamsSessionNumber || 0) > 0);
}

export function assertSavedExceptions(sent: ModuleCatalogueItem, saved: ModuleCatalogueItem) {
  const received = new Map(saved.weekStructure.flatMap(week => week.components.map(item => [item.id, item] as const)));
  for (const week of sent.weekStructure) {
    for (const item of week.components) {
      if (item.type !== 'live-session' || !item.settings.readingWeekRequest) continue;
      const stored = received.get(item.id);
      if (!stored || exceptionalDate(stored, false, saved) !== item.settings.sessionDate) {
        throw new Error('The reading week exception could not be confirmed. Reload the schedule before trying again.');
      }
    }
  }
}
