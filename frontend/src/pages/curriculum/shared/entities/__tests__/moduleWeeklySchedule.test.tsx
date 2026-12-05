import { emptyModuleCalendar } from './calendarPreviewFixture';
import * as calendarFixtureApi from '@/lib/curriculumApi';
import { reloadCalendarCountries } from '../useCalendarCountries';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createGroupModule, previewModuleSessionPlan, previewTutorAvailabilityRoster, fetchTutorNotificationOptions, updateCurriculumModule } from '@/lib/curriculumApi';
import type { CurriculumGroup, CurriculumModule } from '@/lib/curriculumApi';
import { ModuleFormDrawer, type ModuleFormTarget } from '../moduleForm';
import { moduleFormTarget } from "../moduleForm.helpers";
import { showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';

// Out of the concurrency path, which drawerRecordConcurrency covers: the server
// reports no version for these records, so their saves go unguarded.
vi.mock('../recordSnapshot', () => ({
  fetchCurriculumRecordSnapshot: vi.fn(async () => ({ revision: '', record: null })),
}));

vi.mock('@/components/feature/CurriculumSweetAlert', () => ({
  showCurriculumAlert: vi.fn(), showCurriculumConfirm: vi.fn(),
}));
vi.mock('@/lib/curriculumApi', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/curriculumApi')>()),
  createGroupModule: vi.fn(), updateCurriculumModule: vi.fn(),
  previewModuleSessionPlan: vi.fn(), previewTutorAvailabilityRoster: vi.fn(),
  fetchTutorNotificationOptions: vi.fn(),
}));

const group = {
  id: 'GROUP-1', name: 'Group A', cohortId: 'COHORT-1', programmeId: 'PROG-1',
  weekDays: 'Wednesday', startTime: '10:00', endTime: '12:00',
  startDate: '2026-09-02', endDate: '2027-08-31',
} as CurriculumGroup;

function drawer(module?: ModuleFormTarget, extraGroups: CurriculumGroup[] = []) {
  return render(<MemoryRouter><ModuleFormDrawer
    open module={module}
    programmes={[{ id: 'PROG-1', sourceId: 'PROG-1', name: 'Programme', isActive: true }] as never}
    cohorts={[{ id: 'COHORT-1', name: 'September', programmeId: 'PROG-1', startDate: '2026-09-01', endDate: '2027-08-31' }] as never}
    groups={[group, ...extraGroups]} tutorNames={['Tutor One']}
    defaults={{ programmeId: 'PROG-1', cohortId: 'COHORT-1', groupId: 'GROUP-1' }}
    onClose={vi.fn()} onSaved={vi.fn()}
  /></MemoryRouter>);
}

async function choose(field: string, value: string) {
  await userEvent.click(screen.getByRole('combobox', { name: new RegExp(field, 'i') }));
  await userEvent.click(screen.getByRole('option', { name: new RegExp('^' + value + '$') }));
}

describe('module drawer group-owned scheduling', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(fetchTutorNotificationOptions).mockResolvedValue({ tutors: [{ id: 'TUTOR-1', name: 'Tutor One' }], assignments: [] });
    vi.mocked(createGroupModule).mockResolvedValue({ created: [{ moduleCatalogueId: 'MOD-NEW' }] } as never);
    vi.mocked(updateCurriculumModule).mockResolvedValue({ updated: true } as never);
    vi.mocked(previewModuleSessionPlan).mockImplementation(async input => ({ ...{ sessions: [], finalEndDate: '', warnings: [], skippedHolidays: [] }, holidayCalendar: { ...emptyModuleCalendar(input.moduleCatalogueId), effectivePolicy: input.calendarPolicy ?? emptyModuleCalendar(input.moduleCatalogueId).effectivePolicy } }));
    vi.mocked(previewTutorAvailabilityRoster).mockResolvedValue({ sessionDates: [], startTime: '', endTime: '', bookable: false, results: [], availableCount: 0, busyCount: 0 });
  });

  it('shows module dates and a read-only summary of the selected Group schedule', () => {
    drawer();

    expect(screen.getByRole('combobox', { name: /Sessions per week/i })).toHaveTextContent('1');
    expect(screen.queryByRole('group', { name: /Delivery days/i })).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /Study week starts on/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/^Start date/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^End date/i)).toBeInTheDocument();
    expect(screen.getByText(/The selected Group supplies the delivery days and session times/i)).toBeInTheDocument();
    expect(screen.getByText(/Group A delivers Wednesday, 10:00 AM - 12:00 PM/i)).toBeInTheDocument();
  });

  it('reviews affected dates before saving a module-only calendar change and respects cancellation', async () => {
    vi.mocked(showCurriculumConfirm).mockResolvedValue(false);
    vi.mocked(previewModuleSessionPlan).mockImplementation(async input => ({ ...{
      sessions: [{ sessionNumber: 1, date: '2026-09-02', day: 'Wednesday', skippedHolidays: [] }],
      finalEndDate: '2026-09-02', warnings: [], skippedHolidays: [],
    }, holidayCalendar: { ...emptyModuleCalendar(input.moduleCatalogueId), effectivePolicy: input.calendarPolicy ?? emptyModuleCalendar(input.moduleCatalogueId).effectivePolicy } }));
    drawer(moduleFormTarget({ id: 'MOD-CALENDAR', name: 'Calendar review', programmeId: 'PROG-1', cohortId: 'COHORT-1',
      groupId: 'GROUP-1', weeks: 4, sessionsNumber: 4, startDate: '2026-09-01', endDate: '2026-09-28', tutor: 'Tutor One' } as CurriculumModule)!);
    await userEvent.click(screen.getByRole('button', { name: 'Customize this module' }));
    await userEvent.click(screen.getByLabelText('Wednesday'));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(showCurriculumConfirm).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Review module calendar changes', text: expect.stringContaining('2026-09-02: Wednesday: weekly rest day'),
    })));
    expect(updateCurriculumModule).not.toHaveBeenCalled();
  });

  it('creates the module with its own date window and the selected Group schedule', async () => {
    drawer();
    await choose('Study week starts on', 'Tuesday');
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Group-owned schedule');
    fireEvent.change(screen.getByRole('spinbutton', { name: /^Weeks/ }), { target: { value: '4' } });
    await choose('Tutor', 'Tutor One');
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(createGroupModule).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      weeks: 4,
      sessionsNumber: 4,
      weekDays: 'Wednesday',
      startTime: '10:00',
      endTime: '12:00',
      startDate: '2026-09-01',
      endDate: '2026-09-28',
      weeklySchedule: [{ day: 'Wednesday', startTime: '10:00', endTime: '12:00' }],
    })));
  });

  it('uses the selected Group when editing a module with stale schedule fields', async () => {
    const module = moduleFormTarget({
      id: 'MOD-SAVED', name: 'Saved module', programmeId: 'PROG-1', cohortId: 'COHORT-1', groupId: 'GROUP-1',
      weeks: 4, sessionsNumber: 4, weekDays: 'Monday', startTime: '09:00', endTime: '11:00',
      startDate: '2026-09-07', endDate: '2026-10-01', tutor: 'Tutor One',
    } as CurriculumModule)!;
    drawer(module);

    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    await waitFor(() => expect(updateCurriculumModule).toHaveBeenCalledWith('MOD-SAVED', expect.objectContaining({
      sessionsNumber: 4,
      weekDays: 'Wednesday',
      startTime: '10:00',
      endTime: '12:00',
       startDate: '2026-09-07',
       endDate: '2026-10-01',
      weeklySchedule: [{ day: 'Wednesday', startTime: '10:00', endTime: '12:00' }],
    })));
  });

  it.each([2, 3, 7])('creates %i sessions per week without multiplying the authored weeks', async count => {
    drawer();
    await choose('Study week starts on', 'Tuesday');
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Custom delivery');
    fireEvent.change(screen.getByRole('spinbutton', { name: /^Weeks/ }), { target: { value: '4' } });
    await choose('Sessions per week', String(count));
    const extraDays = ['Mon', 'Tue', 'Thu', 'Fri', 'Sat', 'Sun'].slice(0, count - 1);
    for (const day of extraDays) await userEvent.click(screen.getByRole('button', { name: day }));
    await choose('Tutor', 'Tutor One');
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(createGroupModule).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      scheduleMode: 'custom', weeks: 4, sessionsNumber: 4 * count,
      weekStartsOn: 'Tuesday', weekBoundaryMode: 'calendar',
      weeklySchedule: expect.any(Array),
    })));
    expect(vi.mocked(createGroupModule).mock.calls[0][1].weeklySchedule).toHaveLength(count);
    expect(group.weekDays).toBe('Wednesday');
  });

  it('checks the tutor against every custom day and its independent time', async () => {
    drawer();
    await choose('Study week starts on', 'Tuesday');
    await choose('Sessions per week', '2');
    await userEvent.click(screen.getByRole('button', { name: 'Thu' }));
    fireEvent.change(screen.getByLabelText('Thursday start time', { exact: false }), { target: { value: '18:00' } });
    fireEvent.change(screen.getByLabelText('Thursday end time', { exact: false }), { target: { value: '19:00' } });
    await waitFor(() => expect(previewTutorAvailabilityRoster).toHaveBeenLastCalledWith(expect.objectContaining({
      startDate: '2026-09-01', sessionsNumber: 2, weekDays: 'Wednesday, Thursday',
      weekStartsOn: 'Tuesday', weekBoundaryMode: 'calendar',
      weeklySchedule: [
        { day: 'Wednesday', startTime: '10:00', endTime: '12:00' },
        { day: 'Thursday', startTime: '18:00', endTime: '19:00' },
      ],
    })));
  });

  it('blocks a custom count with missing days before saving', async () => {
    drawer();
    await choose('Study week starts on', 'Tuesday');
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Missing day');
    await choose('Tutor', 'Tutor One');
    await choose('Sessions per week', '2');
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));
    expect(screen.getByText('Choose 2 delivery days to match the sessions per week.')).toBeInTheDocument();
    expect(createGroupModule).not.toHaveBeenCalled();
  });

  it('keeps the saved module date window when choosing custom sessions and days', async () => {
    drawer(moduleFormTarget({
      id: 'MOD-WINDOW', name: 'Module date window', programmeId: 'PROG-1', cohortId: 'COHORT-1', groupId: 'GROUP-1',
      weeks: 4, sessionsNumber: 4, weekDays: 'Wednesday',
      startDate: '2026-09-07', endDate: '2026-10-01', tutor: 'Tutor One',
    } as CurriculumModule)!);
    await choose('Sessions per week', '2');
    await userEvent.click(screen.getByRole('button', { name: 'Thu' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModule).toHaveBeenCalledWith('MOD-WINDOW', expect.objectContaining({
      scheduleMode: 'custom', startDate: '2026-09-07', endDate: '2026-10-01',
      weekStartsOn: 'Wednesday',
    })));
  });

  it('reopens Custom and returns to the original once-weekly Group flow when 1 is chosen', async () => {
    drawer(moduleFormTarget({
      id: 'MOD-CUSTOM', name: 'Custom module', programmeId: 'PROG-1', cohortId: 'COHORT-1', groupId: 'GROUP-1',
      scheduleMode: 'custom', weeks: 4, sessionsNumber: 8, weekDays: 'Monday, Thursday',
      weekStartsOn: 'Monday',
      weeklySchedule: [{ day: 'Monday', startTime: '09:00', endTime: '11:00' }, { day: 'Thursday', startTime: '18:00', endTime: '19:00' }],
      startDate: '2026-09-07', endDate: '2026-10-01', tutor: 'Tutor One',
    } as CurriculumModule)!);
    expect(screen.getByRole('combobox', { name: /Sessions per week/i })).toHaveTextContent('2');
    expect(screen.getByText(/Each week starts with its first live session \(Monday\)/)).toBeInTheDocument();
    expect(screen.getByLabelText('Thursday start time', { exact: false })).toHaveValue('18:00');
    await choose('Sessions per week', '1');
    expect(screen.queryByRole('combobox', { name: /Week starts on/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: /Delivery days/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModule).toHaveBeenCalledWith('MOD-CUSTOM', expect.objectContaining({
      scheduleMode: 'group', sessionsNumber: 4, weekDays: 'Wednesday', startTime: '10:00', endTime: '12:00', endDate: '2026-10-01',
      weekStartsOn: null,
    })));
    expect(vi.mocked(updateCurriculumModule).mock.calls[0][1]).not.toHaveProperty('weeks');
  });

  it('requires a study-week choice and keeps it independent of live weekdays', async () => {
    drawer();
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Independent week');
    await choose('Tutor', 'Tutor One');
    await choose('Sessions per week', '2');
    await userEvent.click(screen.getByRole('button', { name: 'Thu' }));
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));
    expect(createGroupModule).not.toHaveBeenCalled();
    expect(screen.getByText('Choose the first day of the study week.')).toBeInTheDocument();
    await choose('Study week starts on', 'Monday');
    expect(screen.getByText(/Study week: Monday.Sunday/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));
    await waitFor(() => expect(createGroupModule).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      weekStartsOn: 'Monday', weekBoundaryMode: 'calendar', startDate: '2026-09-01', endDate: '2026-09-06',
    })));
  });
});

// Current drawers require the bounded country reference before they can save.
beforeEach(async () => {
  vi.spyOn(calendarFixtureApi, 'fetchCountryCalendars').mockResolvedValue({
    countries: [{ code: 'GB', label: 'United Kingdom', coverageLabel: 'England', isSupported: true, weekendDays: ['Saturday', 'Sunday'] }],
    calendars: [],
  });
  await reloadCalendarCountries();
});
