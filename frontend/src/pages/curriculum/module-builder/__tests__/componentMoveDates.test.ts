import { describe, expect, it } from 'vitest';
import {
  applyModuleWeekSessionPlan, cloneComponentToWeek, createEmptyComponent, createLocalModuleDraft,
  independentCopySettings, liveSessionNamesByNumber, moduleTeamsPlannedSessions, moduleUsesSessionRows, moduleWeekDeliveryDate, preserveComponentSessionSchedules, recalculateModule,
  type ModuleCatalogueItem, type ModuleWeekSessionPlan,
} from '../moduleAuthoringData';
import { moveComponentToWeek } from '../../shared/entities/liveSessionRecordingLink';

const dates = ['2026-12-16', '2026-12-23', '2026-12-30', '2027-01-06', '2027-01-13', '2027-01-20', '2027-01-27'];
const planFor = (values = dates): ModuleWeekSessionPlan => ({
  sessions: values.map((date, index) => ({ sessionNumber: index + 1, weekNumber: index + 1,
    date, day: 'Wednesday', startTime: '10:00', durationMinutes: 60, skippedHolidays: [] })),
  skippedHolidays: [], warnings: [], finalEndDate: values.at(-1)!,
});

function moduleFor(booked = false): ModuleCatalogueItem {
  const draft = createLocalModuleDraft({ programme: 'Synthetic programme', title: 'Component moves',
    description: '', weeks: dates.length, status: 'draft', startDate: dates[0], endDate: dates.at(-1) });
  return applyModuleWeekSessionPlan({ ...draft, startTime: '10:00', endTime: '11:00',
    weekStructure: draft.weekStructure.map((week, index) => {
      const live = createEmptyComponent(week.id, 'live-session', 1);
      live.settings = { ...live.settings, sessionDate: dates[index], sessionTime: '10:00',
        ...(booked ? { teamsLiveSessionId: 'synthetic-series', teamsOccurrenceId: `occurrence-${index}`,
          teamsSessionNumber: index + 1, liveSessionUrl: 'https://example.invalid/meeting' } : {}) };
      return { ...week, components: index === 1 || index === 2
        ? [createEmptyComponent(week.id, 'reading', 1)] : [live] };
    }),
  }, planFor(), { followEndDate: false });
}

const sessionsById = (module: ModuleCatalogueItem) => Object.fromEntries(module.weekStructure
  .flatMap(week => week.components.filter(component => component.type === 'live-session')
    .map(component => [component.id, component.settings.sessionDate])));

function move(module: ModuleCatalogueItem, id: string, weekId: string) {
  return preserveComponentSessionSchedules(module, { ...module,
    weekStructure: moveComponentToWeek(module.weekStructure, id, weekId, module.catalogueId) });
}

describe('component placement keeps the delivery timetable', () => {
  it.each([false, true])('keeps December reading weeks and January dates after a move (booked=%s)', booked => {
    const original = moduleFor(booked);
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    // The normal save/load normalization must retain the schedule binding.
    const reopened = recalculateModule(JSON.parse(JSON.stringify(moved)));
    const planned = applyModuleWeekSessionPlan(reopened, planFor(), { followEndDate: false });
    expect(planned.weekStructure.map(moduleWeekDeliveryDate)).toEqual(dates);
    expect(sessionsById(planned)).toEqual(sessionsById(original));
    expect(liveSessionNamesByNumber(planned)).toEqual(liveSessionNamesByNumber(original));
    const relocated = planned.weekStructure[2].components.find(component => component.id === live.id)!;
    expect(relocated.settings).toEqual({ ...live.settings,
      sessionScheduleWeekId: original.weekStructure[0].id, sessionScheduleSlot: 1 });
    expect(moduleTeamsPlannedSessions(planned, planFor()).map(session => session.date))
      .toEqual([dates[0], ...dates.slice(3)]);
    expect(original.weekStructure[0].components[0]).toBe(live);
    expect(original.weekStructure[0].components[0].settings.sessionScheduleWeekId).toBe('');
  });

  it('keeps each date when two live components are reordered inside a week', () => {
    const original = moduleFor();
    const first = original.weekStructure[0];
    const second = createEmptyComponent(first.id, 'live-session', 2);
    const plan = planFor();
    plan.sessions.splice(1, 0, { ...plan.sessions[0], sessionNumber: 8, date: '2026-12-18', day: 'Friday' });
    const dated = applyModuleWeekSessionPlan({ ...original,
      weekStructure: original.weekStructure.map(week => week.id === first.id
        ? { ...week, components: [...week.components, second] } : week) }, plan);
    const reordered = preserveComponentSessionSchedules(dated, { ...dated,
      weekStructure: dated.weekStructure.map(week => week.id === first.id
        ? { ...week, components: [...week.components].reverse() } : week) });
    const result = applyModuleWeekSessionPlan(reordered, plan);
    expect(result.weekStructure[0].components.map(component => component.settings.sessionDate))
      .toEqual(['2026-12-18', dates[0]]);
    expect(moduleWeekDeliveryDate(result.weekStructure[0])).toBe(dates[0]);
    expect(sessionsById(result)).toEqual(sessionsById(dated));
  });

  it('keeps the first delivery slot after repeated content moves', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const once = move(original, live.id, original.weekStructure[1].id);
    const twice = move(once, live.id, original.weekStructure[4].id);
    expect(sessionsById(applyModuleWeekSessionPlan(twice, planFor()))).toEqual(sessionsById(original));
    expect(twice.weekStructure[4].components.find(component => component.id === live.id)?.settings.sessionScheduleWeekId)
      .toBe(original.weekStructure[0].id);
  });

  it('still follows an explicit delivery-plan change from the original slot', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    const changedDates = dates.map(date => {
      const shifted = new Date(`${date}T12:00:00Z`);
      shifted.setUTCDate(shifted.getUTCDate() + 1);
      return shifted.toISOString().slice(0, 10);
    });
    const result = applyModuleWeekSessionPlan(moved, planFor(changedDates));
    expect(sessionsById(result)[live.id]).toBe(changedDates[0]);
  });

  it('retains its own date if the original week is later removed', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    const withoutSource = { ...moved, weekStructure: moved.weekStructure.slice(1) };
    expect(sessionsById(applyModuleWeekSessionPlan(withoutSource, planFor()))[live.id]).toBe(dates[0]);
  });

  it('a copy gets its own schedule rather than inheriting a moved component binding', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    const relocated = moved.weekStructure[2].components.find(component => component.id === live.id)!;
    const copy = cloneComponentToWeek(relocated, original.weekStructure[4].id, original.catalogueId);
    expect(copy.settings.sessionScheduleWeekId).toBeUndefined();
    expect(copy.settings.sessionScheduleSlot).toBeUndefined();
    expect(copy.settings.sessionDate).toBeUndefined();
    const parallel = independentCopySettings(relocated.settings, { keepDates: true });
    expect(parallel.sessionDate).toBe(dates[0]);
    expect(parallel.sessionScheduleWeekId).toBeUndefined();
    expect(parallel.sessionScheduleSlot).toBeUndefined();
  });

  it('does not change an imported module delivery mode when sessions share a content week', () => {
    const original = { ...moduleFor(), sessionsNumber: 5 };
    expect(moduleUsesSessionRows(original)).toBe(true);
    const moved = move(original, original.weekStructure[0].components[0].id, original.weekStructure[3].id);
    expect(moduleUsesSessionRows(moved)).toBe(true);
  });

  it('keeps calendar-week session names assigned to their original delivery dates', () => {
    const original = { ...moduleFor(), weekBoundaryMode: 'calendar' as const };
    const moved = move(original, original.weekStructure[0].components[0].id, original.weekStructure[3].id);
    expect(liveSessionNamesByNumber(moved)).toEqual(liveSessionNamesByNumber(original));
  });

  it('moving into holiday content keeps the original open delivery date', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    const plan = planFor();
    plan.slots = [{ slotNumber: 3, weekNumber: 3, date: dates[2], day: 'Wednesday', type: 'reading-week',
      sessionNumber: 3, holidays: [{ label: 'Synthetic closure', startDate: dates[2], endDate: dates[2] }] }];
    const result = applyModuleWeekSessionPlan(moved, plan);
    expect(sessionsById(result)[live.id]).toBe(dates[0]);
  });

  it('an explicit holiday on the original delivery slot still closes unbooked sessions', () => {
    const original = moduleFor();
    const live = original.weekStructure[0].components[0];
    const moved = move(original, live.id, original.weekStructure[2].id);
    const plan = planFor();
    plan.slots = [{ slotNumber: 1, weekNumber: 1, date: dates[0], day: 'Wednesday', type: 'reading-week',
      sessionNumber: 1, holidays: [{ label: 'Synthetic closure', startDate: dates[0], endDate: dates[0] }] }];
    expect(sessionsById(applyModuleWeekSessionPlan(moved, plan))[live.id]).toBeUndefined();
  });
});
