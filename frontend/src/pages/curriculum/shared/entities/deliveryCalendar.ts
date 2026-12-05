import type { CalendarCountry, CurriculumHoliday, DeliveryCalendarPolicy, ModuleHolidayCalendar, ModuleHolidayDecision, ModuleHolidayDecisionPatch } from '@/lib/curriculumApi';

export const CALENDAR_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
export function calendarPreset(countries: CalendarCountry[], country = 'GB'): DeliveryCalendarPolicy {
  const preset = countries.find(item => item.code === country && item.isSupported);
  if (!preset) throw new Error('Choose a supported delivery calendar country.');
  return { country: preset.code, weekendDays: [...preset.weekendDays], observePublicHolidays: true, excludedHolidayIds: [], manualHolidays: [] };
}

/** Scope the existing mixed holiday response to the GB picker, as the API does. */
export function englandCalendarHolidays(rows: CurriculumHoliday[]): CurriculumHoliday[] {
  return rows.filter(row => (row.source === 'gov.uk' || (!row.source && String(row.id).startsWith('england-and-wales:')))
    && ['', 'GB'].includes((row.country || '').trim().toUpperCase()));
}

export function effectiveCalendarHolidays(policy: DeliveryCalendarPolicy | null, rows: CurriculumHoliday[]): CurriculumHoliday[] {
  // Historical manual closures remain stored, but do not close delivery dates.
  rows = rows.filter(row => policy?.country && policy.country !== 'GB'
      ? row.source === 'calendarific' && row.country === policy.country
      : englandCalendarHolidays([row]).length > 0);
  if (!policy) return rows;
  const excluded = new Set(policy.excludedHolidayIds);
  const unique = new Map<string, CurriculumHoliday>();
  rows.forEach(row => {
    const identity = row.calendarHolidayId || JSON.stringify([row.source || 'authored', row.country || '', String(row.id)]);
    if (!excluded.has(String(row.id)) && policy.observePublicHolidays) unique.set(identity, row);
  });
  return [...unique.values()];
}

export function calendarSessionClashes(dates: string[], policy: DeliveryCalendarPolicy | null, holidays: CurriculumHoliday[]) {
  if (!policy) throw new Error('Load the delivery calendar before reviewing session dates.');
  const weekends = policy.weekendDays;
  return [...new Set(dates)].sort().flatMap(day => {
    const parsed = new Date(`${day}T12:00:00Z`);
    if (Number.isNaN(parsed.getTime())) return [];
    const weekday = CALENDAR_DAYS[(parsed.getUTCDay() + 6) % 7];
    const holiday = holidays.find(row => row.startDate <= day && (row.endDate || row.startDate) >= day);
    const reason = weekends.includes(weekday) ? `${weekday}: weekly rest day` : holiday ? `${holiday.source === 'authored' ? 'Manual closure' : 'Public holiday'}: ${holiday.label}` : '';
    return reason ? [{ date: day, reason }] : [];
  });
}

/** Presentation of the server's eligibility and inheritance, without duplicating country rules. */
export function moduleCalendarRows(calendar: ModuleHolidayCalendar, decisions: ModuleHolidayDecision[]) {
  const own = new Map(decisions.map(item => [item.calendarHolidayId, item.decision]));
  return calendar.holidays.map(row => {
    const decision = row.calendarHolidayId ? own.get(row.calendarHolidayId) : undefined;
    return { ...row, moduleDecision: decision ?? null,
      effective: row.eligible && (decision === 'include' || (row.inherited && decision !== 'exclude')) };
  });
}

export function moduleDecisionPatch(before: ModuleHolidayDecision[], after: ModuleHolidayDecision[]): ModuleHolidayDecisionPatch | null {
  const old = new Map(before.map(item => [item.calendarHolidayId, item.decision]));
  const current = new Map(after.map(item => [item.calendarHolidayId, item.decision]));
  const scope = [...new Set([...old.keys(), ...current.keys()])].filter(id => old.get(id) !== current.get(id)).sort();
  return scope.length ? { holidayDecisionScope: scope,
    holidayDecisions: scope.flatMap(id => current.has(id) ? [{ calendarHolidayId: id, decision: current.get(id)! }] : []) } : null;
}

export function changeModuleDecision(decisions: ModuleHolidayDecision[], id: string, value: 'include' | 'exclude' | '') {
  const next = decisions.filter(item => item.calendarHolidayId !== id);
  if (value) next.push({ calendarHolidayId: id, decision: value });
  return next.sort((a, b) => a.calendarHolidayId.localeCompare(b.calendarHolidayId));
}

export function resetModuleDecisions(decisions: ModuleHolidayDecision[], editable: string[]) {
  const scope = new Set(editable);
  return decisions.filter(item => !scope.has(item.calendarHolidayId));
}
