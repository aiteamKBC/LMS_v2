import { describe, expect, it } from 'vitest';
import { liveSessionPlan } from '../../shared/entities/liveSessionMeetingScope';
import { prepareLinkedRecording, linkedLiveSessionOf } from '../../shared/entities/liveSessionRecordingLink';
import { applyModuleWeekSessionPlan, createEmptyComponent, createLocalModuleDraft, independentCopySettings,
  moduleTeamsPlannedSessions, type ModuleWeekSessionPlan } from '../moduleAuthoringData';
import { assertSavedExceptions, exceptionalDate, nextReadingWeekDate } from '../readingWeek';

function setup() {
  const module = createLocalModuleDraft({ programme: 'Synthetic', title: 'Study', description: '',
    weeks: 2, status: 'draft', startDate: '2027-03-29', endDate: '2027-04-11' });
  const [week] = module.weekStructure;
  const date = '2027-03-31';
  const holiday = { label: 'Easter Monday', startDate: '2027-03-29', endDate: '2027-03-29' };
  const plan: ModuleWeekSessionPlan = {
    closedWeeks: [{ weekNumber: 1, startDate: holiday.startDate, endDate: '2027-04-04', holidayWeek: true, holidays: [holiday] }],
    sessions: [holiday.startDate, date, '2027-04-07'].map((day, i) => ({
      weekNumber: i === 2 ? 2 : 1, sessionNumber: i + 1, date: day,
      day: i ? 'Wednesday' : 'Monday', startTime: '12:00', skippedHolidays: [],
    })),
    warnings: [], skippedHolidays: [], finalEndDate: '2027-04-07',
  };
  const live = createEmptyComponent(week.id, 'live-session', 1);
  Object.assign(live.settings, { sessionDate: date, readingWeekRequest: live.id });
  const recording = prepareLinkedRecording(createEmptyComponent(week.id, 'recording-placeholder', 2), live);
  const approve = () => {
    delete live.settings.readingWeekRequest;
    live.settings.readingWeekApproval = JSON.stringify({ scope: [module.catalogueId, '', '', week.id, live.id, date] }) + ':signature';
  };
  return { module, plan, date, week, live, recording, approve };
}

describe('Exceptional reading week delivery', () => {
  it('offers a teaching date, never the holiday or a second booking on the same day', () => {
    const { module, plan, week, live, date } = setup();
    expect(nextReadingWeekDate(module, week, plan, 1)?.slot?.date).toBe(date);
    week.components = [live];
    expect(nextReadingWeekDate(module, week, plan, 1)?.slot).toBeUndefined();
    expect(nextReadingWeekDate(module, week, plan, 2)).toBeNull();
  });

  it('keeps the linked draft but only sends confirmed dates to Teams', () => {
    const { module, plan, week, live, date, recording, approve } = setup();
    week.components = [live, recording];
    const draft = applyModuleWeekSessionPlan(module, plan).weekStructure[0];
    expect(draft.liveSessionsClosed).toBe(true);
    expect(linkedLiveSessionOf(draft.components, recording)?.id).toBe(live.id);
    expect(liveSessionPlan(module, plan)).toEqual([]);
    expect(() => assertSavedExceptions(module, module)).toThrow(/not be confirmed/);
    approve();
    expect(applyModuleWeekSessionPlan(module, plan).weekStructure[0].components[0].settings.sessionDate).toBe(date);
    expect(liveSessionPlan(module, plan).map(s => s.date)).toEqual([date]);
    expect(moduleTeamsPlannedSessions(module, plan).map(s => s.date)).toEqual([date]);
    expect(liveSessionPlan(module, { ...plan, sessions: plan.sessions.slice(2) })).toEqual([]);
  });

  it('keeps booked history and drops authorisation on date changes or copies', () => {
    const { module, plan, week, live, approve } = setup();
    approve();
    const copy = independentCopySettings(live.settings, { keepDates: true });
    expect(copy.readingWeekApproval).toBeUndefined();
    expect(exceptionalDate({ ...live, id: 'another' })).toBe('');
    live.settings.sessionDate = '2027-04-01';
    expect(exceptionalDate(live)).toBe('');
    live.settings.teamsOccurrenceId = 'preserved';
    week.components = [live];
    expect(applyModuleWeekSessionPlan(module, plan).weekStructure[0].components[0].id).toBe(live.id);
  });

  it('withholds another group and a newly closed date from both calendar previews', () => {
    const { module, plan, week, live, recording, approve, date } = setup();
    week.components = [live, recording];
    approve();
    const other = { ...module, groupId: 'other' };
    expect(moduleTeamsPlannedSessions(other, plan)).toEqual([]);
    expect(liveSessionPlan(other, plan)).toEqual([]);
    plan.closedWeeks![0].holidays.push({ startDate: date, endDate: date, label: 'New closure' });
    expect(moduleTeamsPlannedSessions(module, plan)).toEqual([]);
    expect(liveSessionPlan(module, plan)).toEqual([]);
    expect(applyModuleWeekSessionPlan(module, plan).weekStructure[0].components).toHaveLength(2);
  });

  it('does not erase stored components when a new holiday arrives', () => {
    const { module, plan, week, live, recording } = setup();
    delete live.settings.readingWeekRequest;
    week.components = [live, recording];
    expect(applyModuleWeekSessionPlan(module, plan, { stored: { [live.id]: {} } }).weekStructure[0].components).toHaveLength(2);
    const filtered = applyModuleWeekSessionPlan(module, plan).weekStructure[0].components;
    expect(filtered[0].settings.linkedLiveSessionComponentId).toBe('');
  });
});
