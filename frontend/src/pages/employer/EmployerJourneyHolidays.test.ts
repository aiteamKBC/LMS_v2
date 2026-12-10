import { describe, expect, it } from 'vitest';
import type { EmployerLearnerCard, EmployerLearnerSchedule } from '@/api/employerPortal';
import { annualJourneyHolidays, journeyHolidays } from './employerJourneyHolidays';
import type { JourneyModule } from './employerJourneyTimelineData';
import type { JourneySchedules } from './useEmployerJourneyHolidays';

const learner = { id: 'one', kind: 'apprenticeship', name: 'Example learner' } as EmployerLearnerCard;
const bank = { id: 'england-and-wales:2026-05-25', label: 'Spring bank holiday', startDate: '2026-05-25', endDate: '2026-05-25' };
const fanar = { id: '1077', label: 'Fanar Eid Aladha', startDate: '2026-05-14', endDate: '2026-06-07' };
const scotland = { id: 'scotland:2026-11-30', label: "St Andrew's Day", startDate: '2026-11-30', endDate: '2026-11-30' };
const module = { id: 'M1', start: '2026-01-01', end: '2026-12-31' } as JourneyModule;

function records(available: boolean): JourneySchedules {
  return { 'apprenticeship:one': { status: 'ready', data: {
    holidayCalendar: { available, holidays: [bank, fanar, scotland] },
    modules: [{ id: 'M1', start_date: module.start, end_date: module.end,
      curriculumSlots: [{ holidays: [bank, fanar, scotland] }] }],
  } as unknown as EmployerLearnerSchedule } };
}

describe('employer journey selected country holidays', () => {
  it.each([true, false])('preserves selected holidays in the annual calendar and legacy fallback (available=%s)', available => {
    const result = annualJourneyHolidays([learner], records(available), module.start, module.end);
    expect(result.map(item => item.label)).toEqual(['Spring bank holiday', 'Fanar Eid Aladha', "St Andrew's Day"]);
  });

  it('preserves selected holidays in module holiday marks', () => {
    expect(journeyHolidays(module, [learner], records(true)).map(item => item.label)).toEqual(['Spring bank holiday', 'Fanar Eid Aladha', "St Andrew's Day"]);
  });
});
