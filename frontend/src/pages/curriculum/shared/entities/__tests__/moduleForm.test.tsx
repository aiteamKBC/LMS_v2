import { emptyModuleCalendar } from './calendarPreviewFixture';
import * as calendarFixtureApi from '@/lib/curriculumApi';
import { reloadCalendarCountries } from '../useCalendarCountries';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  CurriculumCohort,
  CurriculumGroup,
  CurriculumHoliday,
  CurriculumProgramme,
} from '@/lib/curriculumApi';
import {
  CurriculumApiError,
  createGroupModule,
  previewModuleSessionPlan,
  previewTutorAvailabilityRoster,
  fetchTutorAssignmentEmailStatus,
  fetchTutorNotificationOptions,
  sendTutorAssignmentEmail,
  updateCurriculumModule,
} from '@/lib/curriculumApi';
import { createNewModule } from '@/pages/curriculum/module-builder/moduleAuthoringData';
import { ModuleFormDrawer } from '../moduleForm';
import { fetchModuleHoursTarget, saveModuleHoursTarget } from '@/api/moduleHours';
import { fetchCurriculumRecordSnapshot } from '../recordSnapshot';
import { showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';

vi.mock('@/api/moduleHours', async original => ({ ...(await original<typeof import('@/api/moduleHours')>()), fetchModuleHoursTarget: vi.fn(), saveModuleHoursTarget: vi.fn() }));
beforeEach(() => {
  vi.mocked(fetchModuleHoursTarget).mockImplementation(async moduleId => ({ moduleId, targetMinutes: null, revision: 0, canMatch: false }));
  vi.mocked(saveModuleHoursTarget).mockReset();
  vi.mocked(saveModuleHoursTarget).mockImplementation(async (moduleId, targetMinutes, revision) => ({ moduleId, targetMinutes, revision: revision + 1, canMatch: true }));
});

/**
 * The one form that creates and places a module, in place of the six-step
 * structure wizard. Which endpoint a save uses is the whole point of it: a module
 * placed in a group has to go through the group endpoint, because that is what
 * bounds the start date to the cohort, builds the session plan and refuses a
 * tutor double-booking. A module with no group yet must not.
 */

// Out of the concurrency path, which drawerRecordConcurrency covers: the server
// reports no version for these records, so their saves go unguarded.
vi.mock('../recordSnapshot', () => ({
  fetchCurriculumRecordSnapshot: vi.fn(async () => ({ revision: '', record: null })),
}));

// These cases exercise the module form and notification ledger. Calendar
// readiness is supplied by its independently tested editor.
vi.mock('../DeliveryCalendarEditor', async () => {
  const { useEffect } = await import('react');
  return { DeliveryCalendarEditor: ({ onReadyChange }: { onReadyChange: (ready: boolean) => void }) => {
    useEffect(() => { onReadyChange(true); }, [onReadyChange]);
    return null;
  } };
});

vi.mock('@/components/feature/CurriculumSweetAlert', () => ({
  showCurriculumAlert: vi.fn(async () => undefined),
  showCurriculumConfirm: vi.fn(async () => undefined),
  showCurriculumLoading: vi.fn(),
  closeCurriculumLoading: vi.fn(),
}));

vi.mock('@/lib/curriculumApi', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/curriculumApi')>()),
  createGroupModule: vi.fn(async () => ({ created: [{ moduleCatalogueId: 'MOD-NEW' }] })),
  updateCurriculumModule: vi.fn(async () => ({ updated: true })),
  sendTutorAssignmentEmail: vi.fn(async () => ({ sent: true, tutor: 'Tutor One', modules: 1 })),
  // Nothing emailed, which is what an unnotified module answers. Tests about
  // the notified states say so per case.
  fetchTutorNotificationOptions: vi.fn(async () => ({
    tutors: [{ id: 'TUTOR-1', name: 'Tutor One' }, { id: 'TUTOR-2', name: 'Tutor Two' }],
    assignments: [{ moduleId: 'MOD-1', tutorId: 'TUTOR-1' }],
  })),
  fetchTutorAssignmentEmailStatus: vi.fn(async () => ({
    tutor: { name: 'Tutor One', hasEmail: true },
    total: 1, emailed: 0, lastSentAt: null,
    deliveries: [{ moduleId: 'MOD-1', emailed: false, lastSent: null }],
  })),
  previewModuleSessionPlan: vi.fn(async (input: Parameters<typeof calendarFixtureApi.previewModuleSessionPlan>[0]) => ({ holidayCalendar: emptyModuleCalendar(input.moduleCatalogueId),
    sessions: [
      { sessionNumber: 1, date: '2026-09-02', day: 'Wednesday', skippedHolidays: [] },
      { sessionNumber: 2, date: '2026-09-09', day: 'Wednesday', skippedHolidays: [] },
      { sessionNumber: 3, date: '2026-09-16', day: 'Wednesday', skippedHolidays: [] },
      { sessionNumber: 4, date: '2026-09-23', day: 'Wednesday', skippedHolidays: [] },
      { sessionNumber: 5, date: '2026-09-30', day: 'Wednesday', skippedHolidays: [] },
      { sessionNumber: 6, date: '2026-10-07', day: 'Wednesday', skippedHolidays: [] },
    ],
    skippedHolidays: [],
    finalEndDate: '2026-10-07',
    warnings: [],
  })),
  // Nothing checked by default, so a test that is not about tutor availability
  // sees the form it always saw. The tests that are about it answer per case.
  previewTutorAvailabilityRoster: vi.fn(async () => ({
    sessionDates: [],
    startTime: '',
    endTime: '',
    bookable: false,
    results: [],
    availableCount: 0,
    busyCount: 0,
  })),
}));

vi.mock('@/pages/curriculum/module-builder/moduleAuthoringData', () => ({
  createNewModule: vi.fn(async () => ({ catalogueId: 'MOD-DRAFT', id: 'local-MOD-DRAFT' })),
}));

const programmes = [
  { id: 'program-data', sourceId: 'PROG-DATA', name: 'Data Analyst', level: '4', isActive: true, isArchived: false },
  { id: 'program-mba', sourceId: 'PROG-MBA', name: 'MBA', level: '4', isActive: false, isArchived: true, status: 'archived' },
  { id: 'program-disabled', sourceId: 'PROG-DISABLED', name: 'Disabled Programme', level: '4', isActive: false, isArchived: false },
] as CurriculumProgramme[];

const cohorts = [
  {
    id: 'COHORT-1',
    name: 'Sept 2026',
    programmeId: 'PROG-DATA',
    programme: 'Data Analyst',
    startDate: '2026-09-01',
    endDate: '2027-08-31',
    practicalEndDate: '2027-08-31',
    status: 'active',
    holidayIds: ['1', '2'],
  },
] as unknown as CurriculumCohort[];

const groups = [
  {
    id: 'GROUP-1',
    name: 'Group A',
    cohortId: 'COHORT-1',
    cohort: 'Sept 2026',
    programme: 'Data Analyst',
    weekDays: 'Wednesday',
    startTime: '10:00',
    endTime: '12:00',
  },
] as unknown as CurriculumGroup[];

const holidays = [
  { id: '1', label: 'Christmas Day', startDate: '2026-12-25', endDate: '2026-12-25', type: 'Bank holiday', source: 'gov.uk', country: 'GB' },
  { id: '2', label: "New Year's Day", startDate: '2027-01-01', endDate: '2027-01-01', type: 'Bank holiday', source: 'gov.uk', country: 'GB' },
] as CurriculumHoliday[];

const createGroupModuleMock = vi.mocked(createGroupModule);
const previewModuleSessionPlanMock = vi.mocked(previewModuleSessionPlan);
const previewTutorAvailabilityRosterMock = vi.mocked(previewTutorAvailabilityRoster);
const updateCurriculumModuleMock = vi.mocked(updateCurriculumModule);
const createNewModuleMock = vi.mocked(createNewModule);
const sendTutorAssignmentEmailMock = vi.mocked(sendTutorAssignmentEmail);
const tutorEmailStatusMock = vi.mocked(fetchTutorAssignmentEmailStatus);

function renderDrawer(props: Partial<Parameters<typeof ModuleFormDrawer>[0]> = {}) {
  vi.mocked(fetchTutorNotificationOptions).mockResolvedValueOnce({
    tutors: (props.tutorNames ?? ['Tutor One', 'Tutor Two']).map((name, index) => ({ id: `TUTOR-${index + 1}`, name })),
    assignments: props.module?.id ? [{ moduleId: props.module.id, tutorId: 'TUTOR-1' }] : [],
  });
  const onSaved = vi.fn(async () => undefined);
  const onClose = vi.fn();
  // The drawer offers to take the reader to the Teams Meetings page when a save
  // leaves a calendar on the old dates, so it holds the router the way it does
  // in the app.
  render(
    <MemoryRouter>
      <ModuleFormDrawer
        open
        programmes={programmes}
        cohorts={cohorts}
        groups={groups}
        holidays={holidays}
        tutorNames={['Tutor One']}
        onClose={onClose}
        onSaved={onSaved}
        {...props}
      />
    </MemoryRouter>,
  );
  // Unrelated cases explicitly answer the new required creation question.
  // The study-week suite covers leaving this choice blank.
  if (!props.module && !props.freeCourse) {
    fireEvent.click(screen.getByRole('combobox', { name: /Study week starts on/i }));
    fireEvent.click(screen.getByRole('option', { name: /^Tuesday$/ }));
  }
  return { onSaved, onClose };
}

/** Open the named combobox and pick the option whose label starts with `option`. */
async function choose(field: string, option: string) {
  const combobox = screen.getByRole('combobox', { name: new RegExp(field, 'i') });
  await userEvent.click(combobox);
  await userEvent.click(screen.getByRole('option', { name: new RegExp(`^${option}`) }));
}

describe('ModuleFormDrawer', () => {
  it('uses the saved calendar-week model when increasing weeks from a stale catalogue row', async () => {
    const stale = { id: 'MOD-STUDY-EDIT', name: 'Synthetic study module', weeks: 2,
      sessionsNumber: 4, startDate: '2026-11-01', endDate: '2026-11-08',
      programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1', tutor: 'Tutor One',
      scheduleMode: 'custom' as const,
      weeklySchedule: [{ day: 'Monday', startTime: '10:00', endTime: '12:00' },
        { day: 'Wednesday', startTime: '10:00', endTime: '12:00' }] };
    vi.mocked(fetchCurriculumRecordSnapshot).mockResolvedValueOnce({ revision: '', record: {
      ...stale, weekBoundaryMode: 'calendar', weekStartsOn: 'Monday',
    } });
    renderDrawer({ module: stale });

    const weekStart = await screen.findByRole('combobox', { name: /Study week starts on/i });
    // The saved snapshot reveals the control before its form-state effect applies the value.
    await waitFor(() => expect(weekStart).toHaveTextContent('Monday'));
    expect(weekStart).toBeDisabled();
    const weeks = screen.getByRole('spinbutton', { name: /weeks/i });
    await userEvent.clear(weeks);
    await userEvent.type(weeks, '3');
    expect(screen.getByRole('combobox', { name: 'End date' })).toHaveValue('15/11/2026');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModule).toHaveBeenCalledWith('MOD-STUDY-EDIT',
      expect.objectContaining({ weeks: 3, endDate: '2026-11-15', weekBoundaryMode: 'calendar', weekStartsOn: 'Monday' })));
  });

  it.each([0, 1])('shows the verified count of%i live sessions when partial/holiday weeks reduce it', async count => {
    const previous = previewModuleSessionPlanMock.getMockImplementation();
    previewModuleSessionPlanMock.mockImplementation(async input => ({ ...{
      sessions: Array.from({ length: count }, (_, index) => ({ sessionNumber: index + 1, date: '2026-09-02', day: 'Wednesday', skippedHolidays: [] })),
      skippedHolidays: [], warnings: [], finalEndDate: count ? '2026-09-02' : '',
    }, holidayCalendar: emptyModuleCalendar(input.moduleCatalogueId) }));
    try {
      renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });
      const weeks = screen.getByRole('spinbutton', { name: /^Weeks/i });
      await userEvent.clear(weeks);
      await userEvent.type(weeks, '2');
      await choose('Study week starts on', 'Monday');
      expect(await screen.findByText(new RegExp(`${count} live session${count === 1 ? '' : 's'} planned across 2 study weeks`))).toBeInTheDocument();
      expect(screen.queryByText(/weeks Ã—/)).not.toBeInTheDocument();
    } finally {
      previewModuleSessionPlanMock.mockImplementation(previous!);
    }
  });

  beforeEach(() => {
    createGroupModuleMock.mockClear();
    previewModuleSessionPlanMock.mockClear();
    previewTutorAvailabilityRosterMock.mockClear();
    updateCurriculumModuleMock.mockClear();
    createNewModuleMock.mockClear();
    sendTutorAssignmentEmailMock.mockClear();
    tutorEmailStatusMock.mockClear();
  });

  it('creates a standalone free course without inheriting placement or scheduling defaults', async () => {
    const { onSaved } = renderDrawer({ freeCourse: true, defaults: {
      programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1',
    } });
    expect(screen.getByRole('heading', { name: 'Free course' })).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /programme|cohort|tutor/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /start date|end date/i })).not.toBeInTheDocument();
    expect(screen.queryByText('Planned finish')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Assign later|Group A/i })).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole('textbox', { name: /Course name/i }), 'Independent study');
    await userEvent.click(screen.getByRole('button', { name: 'Create free course' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(createNewModuleMock).toHaveBeenCalledWith(expect.objectContaining({
      isFreeCourse: true, learnerRosterMode: 'manual', title: 'Independent study',
      programmeId: '', cohortId: '', startDate: '', endDate: '',
    }));
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(previewModuleSessionPlanMock).not.toHaveBeenCalled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('reopens a free course as self-study even without the creation prop', () => {
    renderDrawer({ module: { id: 'MOD-FREE', name: 'Independent study', isFreeCourse: true, weeks: 3 } });
    expect(screen.getByRole('heading', { name: 'Edit free course' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: /Course name/i })).toHaveValue('Independent study');
    expect(screen.getByRole('spinbutton', { name: /weeks/i })).toHaveValue(3);
    expect(screen.queryByRole('combobox', { name: /programme|cohort|tutor/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save free course' })).toBeInTheDocument();
  });

  it('requires a positive price with at most two decimals before creating a course for sale', async () => {
    renderDrawer({ freeCourse: true });
    await userEvent.type(screen.getByRole('textbox', { name: /Course name/i }), 'Paid standalone course');
    expect(screen.queryByRole('textbox', { name: /Price \(GBP\)/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Available for sale' }));
    const price = screen.getByRole('textbox', { name: /Price \(GBP\)/ });
    for (const invalid of ['', '0', '-10', '12.345', '1e2']) {
      await userEvent.clear(price);
      if (invalid) await userEvent.type(price, invalid);
      await userEvent.click(screen.getByRole('button', { name: 'Create free course' }));
      expect(createNewModuleMock).not.toHaveBeenCalled();
      expect(screen.getByText(/Enter a GBP price between/)).toBeInTheDocument();
    }
    await userEvent.clear(price);
    await userEvent.type(price, '49.99');
    await userEvent.click(screen.getByRole('button', { name: 'Create free course' }));
    await waitFor(() => expect(createNewModuleMock).toHaveBeenCalledWith(expect.objectContaining({
      isFreeCourse: true, isForSale: true, price: '49.99', currency: 'GBP',
    })));
  });

  it('loads the saved sale price and saves an edited price without resizing weeks', async () => {
    renderDrawer({ module: { id: 'MOD-FREE', name: 'Paid course', isFreeCourse: true,
      isForSale: true, price: '49.99', currency: 'GBP', weeks: 3 } });
    expect(screen.getByRole('checkbox', { name: 'Available for sale' })).toBeChecked();
    const price = screen.getByRole('textbox', { name: /Price \(GBP\)/ });
    expect(price).toHaveValue('49.99');
    await userEvent.clear(price);
    await userEvent.type(price, '75.50');
    await userEvent.click(screen.getByRole('button', { name: 'Save free course' }));
    await waitFor(() => expect(updateCurriculumModuleMock).toHaveBeenCalledWith('MOD-FREE', expect.objectContaining({
      isForSale: true, price: '75.50', currency: 'GBP',
    })));
    expect(updateCurriculumModuleMock.mock.calls[0][1]).not.toHaveProperty('weeks');
  });

  it('clears the saved price when sale is disabled', async () => {
    renderDrawer({ module: { id: 'MOD-FREE', name: 'Paid course', isFreeCourse: true,
      isForSale: true, price: '49.99', currency: 'GBP', weeks: 3 } });
    await userEvent.click(screen.getByRole('checkbox', { name: 'Available for sale' }));
    expect(screen.queryByRole('textbox', { name: /Price \(GBP\)/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Save free course' }));
    await waitFor(() => expect(updateCurriculumModuleMock).toHaveBeenCalledWith('MOD-FREE', expect.objectContaining({
      isForSale: false, price: null, currency: 'GBP',
    })));
  });

  it('keeps pricing out of the ordinary module form', () => {
    renderDrawer({ module: { id: 'MOD-NORMAL', name: 'Normal module', weeks: 3 } });
    expect(screen.queryByRole('checkbox', { name: 'Available for sale' })).not.toBeInTheDocument();
  });

  it('reopens imported session rows as eight teaching weeks and keeps the module closure in its preview', async () => {
    const closure = { id: 'saudi', label: 'Saudi National Day', startDate: '2026-09-23', endDate: '2026-09-23' };
    renderDrawer({ module: {
      id: 'MOD-IMPORTED', name: 'PCP', programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1',
      weeks: 17, deliveryWeeks: 8, sessionsNumber: 16, startDate: '2026-09-16', endDate: '2026-11-18',
      weeklySchedule: [{ day: 'Monday', startTime: '11:00', endTime: '14:00' }, { day: 'Wednesday', startTime: '11:30', endTime: '14:30' }],
      weekDays: 'Monday, Wednesday', sessionHolidays: [closure],
    } });
    expect(screen.getByRole('spinbutton', { name: /weeks/i })).toHaveValue(8);
    await waitFor(() => expect(previewModuleSessionPlanMock).toHaveBeenCalledWith(expect.objectContaining({
      numberOfSessions: 16, holidays: expect.arrayContaining([closure]),
    })));
  });

  it('only offers active non-archived programmes in the module placement select', async () => {
    renderDrawer();

    await userEvent.click(screen.getByRole('combobox', { name: /programme/i }));

    expect(screen.getByRole('option', { name: /^Data Analyst/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^MBA/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^Disabled Programme/ })).not.toBeInTheDocument();
  });

  it('shows cohort and group names exactly as entered', async () => {
    renderDrawer();

    const cohortSelect = screen.getByRole('combobox', { name: /^Cohort/ });

    await userEvent.click(cohortSelect);
    expect(screen.getByRole('option', { name: /^Sept 2026$/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /Sept 2026.*Data Analyst/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: /^Sept 2026$/ }));

    // Groups are a tick list rather than a dropdown: the same module regularly
    // runs for more than one group of a cohort, and a closed dropdown showing one
    // name does not say that a second is allowed.
    expect(screen.getByRole('button', { name: /Group A/ })).toBeInTheDocument();
  });

  it('creates one delivery per ticked group', async () => {
    const twoGroups = [
      ...groups,
      {
        id: 'GROUP-2',
        name: 'Group B',
        cohortId: 'COHORT-1',
        cohort: 'Sept 2026',
        programme: 'Data Analyst',
        weekDays: 'Monday, Thursday',
        startTime: '14:00',
        endTime: '16:00',
      },
    ] as unknown as CurriculumGroup[];
    renderDrawer({ groups: twoGroups, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await userEvent.click(screen.getByRole('button', { name: /Group B/ }));
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(createGroupModuleMock).toHaveBeenCalledTimes(2));
    // Each group is attached on its own delivery days and times, not on the
    // first group's: a second group frequently runs a different timetable.
    expect(createGroupModuleMock).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      groupId: 'GROUP-1',
      weekDays: 'Wednesday',
      startTime: '10:00',
    }));
    expect(createGroupModuleMock).toHaveBeenCalledWith('GROUP-2', expect.objectContaining({
      groupId: 'GROUP-2',
      weekDays: 'Monday, Thursday',
      startTime: '14:00',
    }));
  });

  // Outbound mail to a real person, so the default is the part worth pinning:
  // this is the whole reason automatic assignment emails were switched off.
  it('tells nobody about the assignment unless the box is ticked', async () => {
    renderDrawer({ defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await choose('Tutor', 'Tutor One');
    // Offered, and off.
    expect(screen.getByRole('checkbox', { name: /Email Tutor One about this module/ })).not.toBeChecked();
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(createGroupModuleMock).toHaveBeenCalledTimes(1));
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('emails the tutor once about every delivery the save created', async () => {
    const twoGroups = [
      ...groups,
      {
        id: 'GROUP-2', name: 'Group B', cohortId: 'COHORT-1', cohort: 'Sept 2026',
        programme: 'Data Analyst', weekDays: 'Monday', startTime: '14:00', endTime: '16:00',
      },
    ] as unknown as CurriculumGroup[];
    // Each attach answers with its own delivery, so the ids differ.
    createGroupModuleMock
      .mockResolvedValueOnce({ created: [{ moduleCatalogueId: 'MOD-A' }] } as never)
      .mockResolvedValueOnce({ created: [{ moduleCatalogueId: 'MOD-B' }] } as never);
    renderDrawer({ groups: twoGroups, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await userEvent.click(screen.getByRole('button', { name: /Group B/ }));
    await choose('Tutor', 'Tutor One');
    await userEvent.click(screen.getByRole('checkbox', { name: /Email Tutor One/ }));
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(sendTutorAssignmentEmailMock).toHaveBeenCalledTimes(1));
    // One call naming both deliveries -- not one call per group.
    expect(sendTutorAssignmentEmailMock).toHaveBeenCalledWith(['MOD-A', 'MOD-B']);
  });

  it('still reports the module as saved when the email cannot be sent', async () => {
    sendTutorAssignmentEmailMock.mockRejectedValueOnce(new Error('Graph is unavailable.'));
    const { onSaved } = renderDrawer({ defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await choose('Tutor', 'Tutor One');
    await userEvent.click(screen.getByRole('checkbox', { name: /Email Tutor One/ }));
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    // The module is written and the caller is told, even though the mail failed.
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(createGroupModuleMock).toHaveBeenCalledTimes(1);
  });

  /** An edit-mode module with one delivery, for the notification-state tests. */
  function assignedModule(overrides: Record<string, unknown> = {}) {
    return {
      id: 'MOD-1',
      name: 'Data Foundations',
      programmeId: 'PROG-DATA',
      cohortId: 'COHORT-1',
      groupId: 'GROUP-1',
      sessionsNumber: 5,
      startDate: '2026-09-02',
      endDate: '2026-09-30',
      tutor: 'Tutor One',
      status: 'published',
      deliveryUsages: [{
        deliveryModuleId: 'MOD-1',
        programmeId: 'PROG-DATA', programme: 'Data Analyst',
        cohortId: 'COHORT-1', cohort: 'Sept 2026',
        groupId: 'GROUP-1', group: 'Group A',
        startDate: '2026-09-02', endDate: '2026-09-30', sessions: 5, tutor: 'Tutor One',
      }],
      ...overrides,
    };
  }

  const emailedStatus = {
    tutor: { name: 'Tutor One', hasEmail: true },
    total: 1, emailed: 1, lastSentAt: '2026-10-01T09:30:00Z',
    deliveries: [{ moduleId: 'MOD-1', emailed: true, lastSent: { status: 'sent', at: '2026-10-01T09:30:00Z' } }],
  };

  it('saves only the fixed hours target without rescheduling or emailing the tutor', async () => {
    vi.mocked(fetchModuleHoursTarget).mockResolvedValue({ moduleId: 'MOD-1', targetMinutes: null, revision: 0, canMatch: true });
    const { onClose } = renderDrawer({ module: assignedModule() });
    await userEvent.click(await screen.findByRole('button', { name: /Fixed planned hours/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /Set a fixed hours target/ }));
    await userEvent.type(screen.getByRole('spinbutton', { name: 'Target hours' }), '500');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(saveModuleHoursTarget).toHaveBeenCalledWith('MOD-1', 30000, 0);
    expect(updateCurriculumModuleMock).not.toHaveBeenCalled();
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('preserves an explicitly requested tutor notification when saving the hours target', async () => {
    vi.mocked(fetchModuleHoursTarget).mockResolvedValue({ moduleId: 'MOD-1', targetMinutes: null, revision: 0, canMatch: true });
    renderDrawer({ module: assignedModule() });
    await userEvent.click(await screen.findByRole('button', { name: /Fixed planned hours/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /Set a fixed hours target/ }));
    await userEvent.type(screen.getByRole('spinbutton', { name: 'Target hours' }), '500');
    await userEvent.click(screen.getByRole('checkbox', { name: /Email Tutor One about this module/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(sendTutorAssignmentEmailMock).toHaveBeenCalledWith(['MOD-1']));
    expect(saveModuleHoursTarget).toHaveBeenCalledWith('MOD-1', 30000, 0);
  });

  it('keeps a failed hours draft and reports partial success when module details saved first', async () => {
    vi.mocked(fetchModuleHoursTarget).mockResolvedValue({ moduleId: 'MOD-1', targetMinutes: null, revision: 0, canMatch: true });
    vi.mocked(saveModuleHoursTarget).mockRejectedValueOnce(new Error('Hours target unavailable'));
    const { onClose, onSaved } = renderDrawer({ module: assignedModule() });
    await userEvent.click(await screen.findByRole('button', { name: /Fixed planned hours/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /Set a fixed hours target/ }));
    await userEvent.type(screen.getByRole('spinbutton', { name: 'Target hours' }), '500');
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), ' updated');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await screen.findByText('Module details were saved, but the hours target was not saved. Hours target unavailable');
    expect(updateCurriculumModuleMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('spinbutton', { name: 'Target hours' })).toHaveValue(500);
    expect(onClose).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('uploads the cover through Edit module without replacing content or creating a module', async () => {
    const { onSaved } = renderDrawer({ module: assignedModule() });
    await userEvent.upload(screen.getByLabelText('Upload image'), new File(['cover'], 'cover.png', { type: 'image/png' }));
    const image = await screen.findByAltText('Data Foundations cover');
    const cover = image.getAttribute('src');
    expect(cover).toMatch(/^data:image\/png;base64,/);
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModuleMock).toHaveBeenCalledTimes(1));
    const [id, payload] = updateCurriculumModuleMock.mock.calls[0];
    expect(id).toBe('MOD-1');
    expect(payload).toMatchObject({ coverImage: cover });
    expect(payload).not.toHaveProperty('weekStructure');
    expect(payload).not.toHaveProperty('teamsEventId');
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(createNewModuleMock).not.toHaveBeenCalled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ catalogueId: 'MOD-1' })));
  });

  it('keeps the uploaded cover and drawer open when the module save fails', async () => {
    updateCurriculumModuleMock.mockRejectedValueOnce(new Error('Could not save the module image.'));
    const { onSaved, onClose } = renderDrawer({ module: assignedModule() });
    await userEvent.upload(screen.getByLabelText('Upload image'), new File(['cover'], 'cover.png', { type: 'image/png' }));
    const image = await screen.findByAltText('Data Foundations cover');
    const cover = image.getAttribute('src');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    expect(await screen.findByText('Could not save the module image.')).toBeInTheDocument();
    expect(screen.getByAltText('Data Foundations cover')).toHaveAttribute('src', cover);
    expect(screen.getByRole('button', { name: 'Save module' })).toBeEnabled();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('renames the same module without submitting inherited delivery fields or emailing its tutor', async () => {
    renderDrawer({ module: assignedModule() });
    const name = screen.getByPlaceholderText('e.g. Data Modelling');
    await userEvent.clear(name);
    await userEvent.type(name, 'Renamed foundations');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    await waitFor(() => expect(updateCurriculumModuleMock).toHaveBeenCalledWith('MOD-1', { name: 'Renamed foundations' }));
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('keeps distinct canonical preview identities when two tutors share a display name', async () => {
    renderDrawer({ module: assignedModule() as never, tutorNames: ['Same Tutor', 'Same Tutor'] });
    await waitFor(() => expect(tutorEmailStatusMock).toHaveBeenCalledWith(['MOD-1'], 'TUTOR-1', expect.anything()));
    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));
    const choices = screen.getAllByRole('option', { name: /^Same Tutor/ });
    expect(choices).toHaveLength(2);
    await userEvent.click(choices[1]);
    await waitFor(() => expect(tutorEmailStatusMock).toHaveBeenLastCalledWith(['MOD-1'], 'TUTOR-2', expect.anything()));
    expect(updateCurriculumModuleMock).not.toHaveBeenCalled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('still shows the tick for a tutor who has not changed, reading its state from the ledger', async () => {
    tutorEmailStatusMock.mockResolvedValue(emailedStatus as never);
    renderDrawer({ module: assignedModule() as never });

    // Asked about this delivery, for the tutor currently selected.
    await waitFor(() => expect(tutorEmailStatusMock).toHaveBeenCalledWith(['MOD-1'], 'TUTOR-1', expect.anything()));
    const box = await screen.findByRole('checkbox', { name: /Tutor One has been emailed about this module/ });
    // Checked because the ledger says so -- nothing in the drawer remembered it.
    expect(box).toBeChecked();
    // And not a control any more: there is nothing left to send, and unticking
    // cannot unsend.
    expect(box).toBeDisabled();
    expect(screen.getByText(/Last emailed 1 Oct 2026/)).toBeInTheDocument();
  });

  it('keeps unknown tutor email history distinct from unsent and retries the ledger read', async () => {
    tutorEmailStatusMock.mockRejectedValueOnce(new Error('Email ledger unavailable'));
    renderDrawer({ module: assignedModule() as never });
    const unknown = await screen.findByRole('checkbox', { name: /Tutor email history unavailable/ });
    expect(unknown).toBeDisabled();
    expect(unknown).not.toBeChecked();
    expect(screen.queryByText(/0 of .* deliveries emailed/)).not.toBeInTheDocument();
    tutorEmailStatusMock.mockResolvedValueOnce(emailedStatus as never);
    await userEvent.click(screen.getByRole('button', { name: 'Retry email history' }));
    expect(await screen.findByRole('checkbox', { name: /Tutor One has been emailed/ })).toBeChecked();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('reports tutor directory failure before offering a notification and allows retry', async () => {
    vi.mocked(fetchTutorNotificationOptions).mockRejectedValueOnce(new Error('Tutor directory unavailable'));
    tutorEmailStatusMock.mockResolvedValueOnce({ ...emailedStatus, emailed: 0, lastSentAt: null, deliveries: [{ moduleId: 'MOD-1', emailed: false, lastSent: null }] } as never);
    renderDrawer({ module: assignedModule() as never });
    expect(await screen.findByText('Tutor directory unavailable')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /Tutor email history unavailable/ })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Retry tutor directory' }));
    expect(await screen.findByRole('checkbox', { name: /Email Tutor One about this module/ })).toBeEnabled();
    expect(sendTutorAssignmentEmailMock).not.toHaveBeenCalled();
  });

  it('reads the state again for a tutor swapped in, never carrying the old one over', async () => {
    tutorEmailStatusMock.mockResolvedValue(emailedStatus as never);
    renderDrawer({ module: assignedModule() as never, tutorNames: ['Tutor One', 'Tutor Two'] });
    await screen.findByRole('checkbox', { name: /has been emailed/ });

    // The new tutor has never been written to about this module.
    tutorEmailStatusMock.mockResolvedValue({
      tutor: { name: 'Tutor Two', hasEmail: true },
      total: 1, emailed: 0, lastSentAt: null,
      deliveries: [{ moduleId: 'MOD-1', emailed: false, lastSent: null }],
    } as never);
    await choose('Tutor', 'Tutor Two');

    await waitFor(() => expect(tutorEmailStatusMock).toHaveBeenCalledWith(['MOD-1'], 'TUTOR-2', expect.anything()));
    const box = await screen.findByRole('checkbox', { name: /Email Tutor Two about this module/ });
    expect(box).not.toBeChecked();
    expect(box).toBeEnabled();
    expect(screen.queryByText(/Last emailed/)).not.toBeInTheDocument();
  });

  it('reports a partly notified module as a mix rather than either answer', async () => {
    tutorEmailStatusMock.mockResolvedValue({
      tutor: { name: 'Tutor One', hasEmail: true },
      total: 2, emailed: 1, lastSentAt: '2026-10-01T09:30:00Z',
      deliveries: [
        { moduleId: 'MOD-1', emailed: true, lastSent: { status: 'sent', at: '2026-10-01T09:30:00Z' } },
        { moduleId: 'MOD-2', emailed: false, lastSent: null },
      ],
    } as never);
    renderDrawer({ module: assignedModule() as never });

    expect(await screen.findByText(/1 of 2 deliveries emailed/)).toBeInTheDocument();
    const box = screen.getByRole('checkbox', { name: /Email Tutor One about this module/ });
    // Neither "done" nor "nothing sent": the browser's own mixed state.
    expect(box).toBePartiallyChecked();
    expect(box).toBeEnabled();
  });

  it('covers every delivery in one message when the mix is finished off', async () => {
    tutorEmailStatusMock.mockResolvedValue({
      tutor: { name: 'Tutor One', hasEmail: true },
      total: 2, emailed: 1, lastSentAt: '2026-10-01T09:30:00Z',
      deliveries: [
        { moduleId: 'MOD-1', emailed: true, lastSent: { status: 'sent', at: '2026-10-01T09:30:00Z' } },
        { moduleId: 'MOD-2', emailed: false, lastSent: null },
      ],
    } as never);
    renderDrawer({
      module: assignedModule({
        deliveryUsages: [
          { deliveryModuleId: 'MOD-1', groupId: 'GROUP-1', group: 'Group A', tutor: 'Tutor One' },
          { deliveryModuleId: 'MOD-2', groupId: 'GROUP-2', group: 'Group B', tutor: 'Tutor One' },
        ],
      }) as never,
    });

    await screen.findByText(/1 of 2 deliveries emailed/);
    await userEvent.click(screen.getByRole('checkbox', { name: /Email Tutor One/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    await waitFor(() => expect(sendTutorAssignmentEmailMock).toHaveBeenCalledTimes(1));
    // Both deliveries in the one message, not just the outstanding one.
    expect(sendTutorAssignmentEmailMock).toHaveBeenCalledWith(['MOD-1', 'MOD-2']);
  });

  it('filters a long group list without changing the selected groups', async () => {
    const manyGroups = [
      ...groups,
      ...Array.from({ length: 8 }, (_, index) => ({
        id: `GROUP-${index + 2}`,
        name: `Other delivery group ${index + 2}`,
        cohortId: 'COHORT-1',
        programmeId: 'PROG-DATA',
        weekDays: 'Wednesday',
        startTime: '10:00',
        endTime: '12:00',
      })),
    ] as unknown as CurriculumGroup[];
    renderDrawer({ groups: manyGroups, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });

    const search = screen.getByRole('searchbox', { name: 'Search options' });
    await userEvent.type(search, 'Other delivery group 4');

    expect(screen.getByRole('button', { name: /Other delivery group 4/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Other delivery group 2/ })).not.toBeInTheDocument();
    expect(screen.getByText('0 of 9 selected')).toBeInTheDocument();
  });

  it('creates a module in a locked group through the group endpoint', async () => {
    const { onSaved } = renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
    });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(createNewModuleMock).not.toHaveBeenCalled();
    expect(createGroupModuleMock).toHaveBeenCalledTimes(1);
    const [groupId, payload] = createGroupModuleMock.mock.calls[0];
    expect(groupId).toBe('GROUP-1');
    expect(payload).toMatchObject({
      moduleName: 'Data Modelling',
      cohortId: 'COHORT-1',
      groupId: 'GROUP-1',
      // Delivery days and times come off the group, not off this form.
      weekDays: 'Wednesday',
      startTime: '10:00',
      endTime: '12:00',
    });
    // The caller gets the canonical id so it can open the module straight away.
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ catalogueId: 'MOD-NEW', name: 'Data Modelling', created: true }));
  });

  it('reports saving for the full create and caller refresh lifecycle', async () => {
    let releaseCreate!: () => void;
    const createPending = new Promise<void>(resolve => { releaseCreate = resolve; });
    createGroupModuleMock.mockImplementationOnce(async () => {
      await createPending;
      return { created: [{ moduleCatalogueId: 'MOD-NEW' }] };
    });
    const onSavingChange = vi.fn();
    const onSaved = vi.fn(async () => undefined);
    renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
      onSavingChange,
      onSaved,
    });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(onSavingChange).toHaveBeenLastCalledWith(true));
    expect(onSaved).not.toHaveBeenCalled();

    releaseCreate();
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    await waitFor(() => expect(onSavingChange).toHaveBeenLastCalledWith(false));
  });

  it('shows the end date calculated from the start date and the weeks entered', async () => {
    // The end date is the module's calendar span -- the cohort's start date
    // (2026-09-01) plus the 1 default week -- not the generated plan's last
    // session, so the drawer displays it until the user picks a different date.
    renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });

    const endDate = screen.getByRole('combobox', { name: 'End date' });
    expect(endDate).toBeEnabled();
    await waitFor(() => expect(endDate).toHaveValue('07/09/2026'));
  });

  it('keeps the cohort start date but clears the calculated end date when weeks are emptied', async () => {
    renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });

    const weeks = screen.getByRole('spinbutton', { name: /weeks/i });
    const startDate = screen.getByRole('combobox', { name: 'Start date' });
    const endDate = screen.getByRole('combobox', { name: 'End date' });
    await waitFor(() => expect(endDate).toHaveValue('07/09/2026'));
    expect(startDate).toHaveValue('01/09/2026');

    await userEvent.clear(weeks);

    expect(startDate).toHaveValue('01/09/2026');
    expect(endDate).toHaveValue('');
  });

  it('keeps the weeks and moves the end date when the start date changes', async () => {
    renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });

    const weeks = screen.getByRole('spinbutton', { name: /weeks/i });
    const startDate = screen.getByRole('combobox', { name: 'Start date' });
    const endDate = screen.getByRole('combobox', { name: 'End date' });
    await userEvent.clear(weeks);
    await userEvent.type(weeks, '5');
    await waitFor(() => expect(endDate).toHaveValue('05/10/2026'));
    // An end date held by hand, as an edited module's saved one loads.
    await userEvent.clear(endDate);
    await userEvent.type(endDate, '05/10/2026');

    await userEvent.clear(startDate);
    await userEvent.type(startDate, '08/09/2026');

    expect(weeks).toHaveValue(5);
    await waitFor(() => expect(endDate).toHaveValue('12/10/2026'));
  });

  it('saves a manually adjusted module end date', async () => {
    renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });

    const endDate = screen.getByRole('combobox', { name: 'End date' });
    await waitFor(() => expect(endDate).toHaveValue('07/09/2026'));
    await userEvent.clear(endDate);
    await userEvent.type(endDate, '14/10/2026');
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Manual End');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(createGroupModuleMock).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      moduleName: 'Manual End',
      endDate: '2026-10-14',
    }));
  });

  it('has no session date preview button any more -- the Session dates panel was removed', async () => {
    renderDrawer({ lockGroup: true, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' } });

    await waitFor(() => expect(screen.getByRole('combobox', { name: 'End date' })).toHaveValue('07/09/2026'));
    expect(screen.queryByRole('button', { name: /view sessions/i })).not.toBeInTheDocument();
    expect(screen.queryByText('Session dates')).not.toBeInTheDocument();
  });

  it('hides the placement and delivery fields once Assign later is chosen', async () => {
    renderDrawer();

    // Shown up front, under the default "Assign now" -- this is the regression
    // check that the toggle did not change the pre-existing create experience.
    expect(screen.getByRole('combobox', { name: /^Programme/ })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^Tutor/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Assign later' }));

    // The placement itself goes -- Programme, Cohort, Groups -- and so does the
    // Tutor, which is the group's booking rather than the module's. An optional
    // field still reads as "something to fill in" if it stays on screen.
    expect(screen.queryByRole('combobox', { name: /^Programme/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /^Cohort/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: /^Groups/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /^Tutor/ })).not.toBeInTheDocument();
    // The module's own shape stays: its name, how many weeks it runs and the
    // window it is planned for are true of the module with or without a
    // placement. There is no "View sessions" button here at all any more.
    expect(screen.getByPlaceholderText('e.g. Data Modelling')).toBeInTheDocument();
    expect(screen.getByRole('spinbutton')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^Start date/ })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^End date/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /view sessions/i })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Assign now' }));
    expect(screen.getByRole('combobox', { name: /^Programme/ })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /^Tutor/ })).toBeInTheDocument();
  });

  it('creates a fully standalone module with no programme, cohort or group at all', async () => {
    // Two selectable programmes on purpose: with only one, the form auto-picks
    // it for convenience, which would hide the point of this case -- that none
    // of the three is chosen at all.
    const twoProgrammes = [...programmes, { id: 'program-ops', sourceId: 'PROG-OPS', name: 'Operations', level: '4', isActive: true, isArchived: false }] as CurriculumProgramme[];
    const { onSaved } = renderDrawer({ programmes: twoProgrammes });

    await userEvent.click(screen.getByRole('button', { name: 'Assign later' }));
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Bare Draft');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(createNewModuleMock).toHaveBeenCalledTimes(1);
    expect(createNewModuleMock.mock.calls[0][0]).toMatchObject({
      title: 'Bare Draft',
      programmeId: '',
      cohortId: '',
      status: 'active',
    });
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ catalogueId: 'MOD-DRAFT', name: 'Bare Draft', created: true }));
  });

  it('still blocks a standalone-looking save when Assign now is selected', async () => {
    // Default mode is 'now': leaving the cohort and group blank must refuse
    // exactly as it always has, toggle or no toggle. (The one selectable
    // programme in this fixture auto-fills, so the cohort is the first gap.)
    renderDrawer();

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Needs a home');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(await screen.findByText('Choose the cohort this module runs for.')).toBeInTheDocument();
    expect(createNewModuleMock).not.toHaveBeenCalled();
    expect(createGroupModuleMock).not.toHaveBeenCalled();
  });

  it('lets an already-unassigned module be edited without forcing a placement', async () => {
    const { onSaved } = renderDrawer({
      module: {
        id: 'MOD-DRAFT',
        name: 'Bare Draft',
        status: 'draft',
      },
    });

    // No "Assign now/later" toggle while editing -- the placement fields are
    // simply collapsed by default, since the record has never been placed, with
    // a link to bring them back rather than a forced choice up front.
    expect(screen.queryByRole('button', { name: 'Assign later' })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /^Programme/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Assign it now' })).toBeInTheDocument();
    await userEvent.clear(screen.getByPlaceholderText('e.g. Data Modelling'));
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Bare Draft Renamed');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    expect(updateCurriculumModuleMock).toHaveBeenCalledTimes(1);
    expect(updateCurriculumModuleMock.mock.calls[0][0]).toBe('MOD-DRAFT');
    expect(updateCurriculumModuleMock.mock.calls[0][1]).toMatchObject({ name: 'Bare Draft Renamed' });
    expect(onSaved).toHaveBeenCalled();
  });

  it('re-requires dates and a tutor once a group is ticked on an unassigned module', async () => {
    // Ticking a group turns the save back into a real delivery, so the fields a
    // bare draft never needed are asked for again.
    renderDrawer({
      module: {
        id: 'MOD-DRAFT',
        name: 'Bare Draft',
        status: 'draft',
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Assign it now' }));
    await choose('Programme', 'Data Analyst');
    await userEvent.click(screen.getByRole('combobox', { name: /^Cohort/ }));
    await userEvent.click(screen.getByRole('option', { name: /^Sept 2026$/ }));
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    expect(await screen.findByText('Choose the tutor who delivers this module.')).toBeInTheDocument();
    expect(updateCurriculumModuleMock).not.toHaveBeenCalled();
  });

  it('assigns an unassigned module to a programme, cohort and group through the edit flow', async () => {
    const { onSaved } = renderDrawer({
      module: {
        id: 'MOD-DRAFT',
        name: 'Bare Draft',
        status: 'draft',
        // Already dated, the way a module with no delivery yet still can be --
        // only the parent chain and tutor are missing.
        startDate: '2026-09-02',
        endDate: '2026-10-07',
        sessionsNumber: 6,
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Assign it now' }));
    await choose('Programme', 'Data Analyst');
    await userEvent.click(screen.getByRole('combobox', { name: /^Cohort/ }));
    await userEvent.click(screen.getByRole('option', { name: /^Sept 2026$/ }));
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await choose('Tutor', 'Tutor One');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    await waitFor(() => expect(updateCurriculumModuleMock).toHaveBeenCalledTimes(1));
    expect(updateCurriculumModuleMock.mock.calls[0][0]).toBe('MOD-DRAFT');
    expect(updateCurriculumModuleMock.mock.calls[0][1]).toMatchObject({
      programmeId: 'PROG-DATA',
      cohortId: 'COHORT-1',
      groupId: 'GROUP-1',
      tutor: 'Tutor One',
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it('refuses a module with no name before it calls anything', async () => {
    renderDrawer({ lockGroup: true, defaults: { groupId: 'GROUP-1' } });
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));
    expect(await screen.findByText('Give the module a name.')).toBeInTheDocument();
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(createNewModuleMock).not.toHaveBeenCalled();
  });

  it('refuses a start date before the soft-start month before it calls anything', async () => {
    // The date field blocks an out-of-range date the user *types*; a stored one
    // arrives already set, so the form has to refuse it on the way out.
    renderDrawer({
      module: {
        id: 'MOD-1',
        name: 'Data Foundations',
        programmeId: 'PROG-DATA',
        cohortId: 'COHORT-1',
        groupId: 'GROUP-1',
        sessionsNumber: 2,
        startDate: '2026-07-31',
        endDate: '2026-08-10',
        status: 'draft',
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    // Shown on the date field and again in the drawer's error line.
    expect(await screen.findAllByText(/more than one month before the cohort start date/)).not.toHaveLength(0);
    expect(updateCurriculumModuleMock).not.toHaveBeenCalled();
  });

  it('only warns about a module that finishes after the cohort has ended', async () => {
    // Dates are no longer bound to the cohort (owner, 2026-12-07): the end
    // date past the cohort's end is warned about, not refused.
    renderDrawer({
      module: {
        id: 'MOD-1',
        name: 'Data Foundations',
        programmeId: 'PROG-DATA',
        cohortId: 'COHORT-1',
        groupId: 'GROUP-1',
        sessionsNumber: 2,
        startDate: '2027-08-25',
        endDate: '2027-10-06',
        status: 'draft',
      },
    });

    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    // A warning beside the date, never the refusal it used to be (this
    // fixture has no tutor, so the save itself stops on that instead).
    expect(await screen.findAllByText(/finishes .* after the cohort end date/)).not.toHaveLength(0);
    expect(screen.queryByText(/cannot finish after the cohort end date/)).not.toBeInTheDocument();
  });

  it('only warns about a calculated end date that runs past the cohort end', async () => {
    // Nobody typed this end date: it is the module's own calendar span (start
    // date plus its weeks). It is warned about, not refused.
    renderDrawer({
      module: {
        id: 'MOD-1',
        name: 'Data Foundations',
        programmeId: 'PROG-DATA',
        cohortId: 'COHORT-1',
        groupId: 'GROUP-1',
        sessionsNumber: 2,
        startDate: '2027-08-25',
        status: 'draft',
      },
    });

    const endDate = screen.getByRole('combobox', { name: 'End date' });
    await waitFor(() => expect(endDate).toHaveValue('07/09/2027'));
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    // A warning beside the date, never the refusal it used to be (this
    // fixture has no tutor, so the save itself stops on that instead).
    expect(await screen.findAllByText(/finishes .* after the cohort end date/)).not.toHaveLength(0);
    expect(screen.queryByText(/cannot finish after the cohort end date/)).not.toBeInTheDocument();
  });

  it('patches an existing module rather than creating a second one', async () => {
    const { onSaved } = renderDrawer({
      module: {
        id: 'MOD-1',
        name: 'Data Foundations',
        programmeId: 'PROG-DATA',
        cohortId: 'COHORT-1',
        groupId: 'GROUP-1',
        sessionsNumber: 6,
        startDate: '2026-09-02',
        tutor: 'Tutor One',
        status: 'published',
      },
    });

    const name = screen.getByPlaceholderText('e.g. Data Modelling');
    await userEvent.clear(name);
    await userEvent.type(name, 'Data Foundations II');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(createNewModuleMock).not.toHaveBeenCalled();
    expect(updateCurriculumModuleMock).toHaveBeenCalledTimes(1);
    const [id, payload] = updateCurriculumModuleMock.mock.calls[0];
    expect(id).toBe('MOD-1');
    // A rename addresses the same record without re-authoring its delivery.
    expect(payload).toEqual({ name: 'Data Foundations II' });
    expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ catalogueId: 'MOD-1', name: 'Data Foundations II', created: false }));
  });

  it('restores placement fields from a saved delivery when editing from the catalogue', async () => {
    renderDrawer({
      module: {
        id: 'MOD-1',
        name: 'Data Foundations',
        programmeId: 'PROG-DATA',
        sessionsNumber: 5,
        startDate: '2026-09-02',
        endDate: '2026-09-30',
        tutor: 'Unassigned',
        status: 'published',
        notes: 'Bring calculators.',
        deliveryUsages: [{
          programmeId: 'PROG-DATA',
          programme: 'Data Analyst',
          cohortId: 'COHORT-1',
          cohort: 'Sept 2026',
          groupId: 'GROUP-1',
          group: 'Group A',
          startDate: '2026-09-02',
          endDate: '2026-09-30',
          sessions: 5,
          tutor: 'Tutor One',
        }],
      },
    });

    expect(screen.getByRole('combobox', { name: /programme/i })).toHaveTextContent('Data Analyst');
    expect(screen.getByRole('combobox', { name: /^Cohort/ })).toHaveTextContent('Sept 2026');
    expect(screen.getByRole('button', { name: /Group A/, pressed: true })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('combobox', { name: /tutor/i })).toHaveTextContent('Tutor One'));
    expect(screen.getByPlaceholderText('Optional delivery notes')).toHaveValue('Bring calculators.');

    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    expect(updateCurriculumModuleMock).toHaveBeenCalledWith('MOD-1', expect.objectContaining({
      cohortId: 'COHORT-1',
      cohortName: 'Sept 2026',
      groupId: 'GROUP-1',
      groupName: 'Group A',
      tutor: 'Tutor One',
      notes: 'Bring calculators.',
    }));
  });

  it('shows the validation remedy when group module creation fails', async () => {
    const message = 'Apply curriculum migration 0063 before saving per-day times.';
    createGroupModuleMock.mockRejectedValueOnce(new CurriculumApiError(
      'Curriculum API returned 400 for /curriculum/groups/GROUP-1/modules/',
      400,
      '/curriculum/groups/GROUP-1/modules/',
      {
        error: 'Module authoring payload is invalid.',
        validationErrors: [{ path: 'weeklySchedule', message }],
        fields: ['weeklySchedule'],
      },
    ));
    const { onSaved, onClose } = renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
    });

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Data Modelling');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(await screen.findByText(`Module authoring payload is invalid. - ${message}`)).toBeInTheDocument();
    expect(screen.queryByText(/Curriculum API returned/)).not.toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByPlaceholderText('e.g. Data Modelling')).toHaveValue('Data Modelling');
  });

  it('offers a retry with the busy tutor when an edit discovers a clash on save', async () => {
    // A real CurriculumApiError: `tutorConflictMessage` only unwraps that shape,
    // which is what keeps a generic 409 from being shown as a booking clash.
    const conflict = new CurriculumApiError(
      'Curriculum API returned 409 for /curriculum/modules/MOD-1/',
      409,
      '/curriculum/modules/MOD-1/',
      {
        error: 'Tutor One is already teaching "Data Foundations" on Wednesday at 10:00.',
        tutorConflicts: [{ moduleName: 'Data Foundations' }],
      },
    );
    updateCurriculumModuleMock.mockRejectedValueOnce(conflict);

    renderDrawer({
      module: { id: 'MOD-1', name: 'Data Foundations', groupId: 'GROUP-1', tutor: 'Tutor One', startDate: '2026-09-02' },
    });

    const name = screen.getByPlaceholderText('e.g. Data Modelling');
    await userEvent.type(name, ' edited');
    await userEvent.type(screen.getByPlaceholderText('Optional delivery notes'), 'Updated notes');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));

    expect(await screen.findByText(/You can keep this tutor for/)).toBeInTheDocument();
    expect(updateCurriculumModuleMock.mock.calls.at(-1)?.[1].allowTutorConflict).not.toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'Book anyway' }));
    await waitFor(() => expect(updateCurriculumModuleMock.mock.calls.at(-1)?.[1]).toMatchObject({ allowTutorConflict: true }));
  });
});

/**
 * The double-booking rule, asked before the save rather than by it.
 *
 * A refused save is the worst moment to learn that a tutor was never available:
 * the form is filled in and the choice was never going to work. So the same rule
 * is asked of the same endpoint as soon as the slot can be dated, and the answer
 * has to reach the screen as the *sessions* that collide -- the fix is to move
 * one of the two modules, which nobody can decide from a count.
 */
describe('ModuleFormDrawer tutor availability', () => {
  const BUSY_ROSTER = {
    sessionDates: ['2026-09-02', '2026-09-09', '2026-09-16'],
    startTime: '10:00',
    endTime: '12:00',
    bookable: true,
    results: [
      {
        tutor: 'Tutor One',
        available: false,
        message: 'Tutor One is already teaching "MBA-TESt" at 10:00-12:00 on 02 Sep 2026.',
        conflicts: [{
          moduleCatalogueId: 'MOD-MBA',
          moduleName: 'MBA-TESt',
          programme: 'MBA',
          cohort: 'Feb 2025',
          group: 'Group B',
          startTime: '10:00',
          endTime: '12:00',
          dates: ['2026-09-02', '2026-09-09'],
        }],
      },
      { tutor: 'Tutor Two', available: true, message: '', conflicts: [] },
    ],
    availableCount: 1,
    busyCount: 1,
  };

  beforeEach(() => {
    createGroupModuleMock.mockClear();
    previewTutorAvailabilityRosterMock.mockClear();
    previewTutorAvailabilityRosterMock.mockResolvedValue(BUSY_ROSTER);
  });

  function renderPlacedDrawer() {
    return renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
      tutorNames: ['Tutor One', 'Tutor Two'],
    });
  }

  it('asks about the slot with the cohort holidays that move its dates', async () => {
    renderPlacedDrawer();

    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());
    expect(previewTutorAvailabilityRosterMock.mock.calls[0][0]).toMatchObject({
      startDate: '2026-09-01',
      weekDays: 'Wednesday',
      startTime: '10:00',
      endTime: '12:00',
      cohortId: 'COHORT-1',
      // The cohort holidays are what shift a session onto the day the clash is
      // really about.
      holidays: expect.arrayContaining([expect.objectContaining({ label: 'Christmas Day' })]),
    });
  });

  it('names the clashing sessions as soon as the tutor is chosen', async () => {
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await choose('Tutor', 'Tutor One');

    expect(await screen.findByText(/Tutor One is already teaching in this slot/)).toBeInTheDocument();
    expect(screen.getByText('MBA-TESt')).toBeInTheDocument();
    expect(screen.getByText('MBA â€º Feb 2025 â€º Group B')).toBeInTheDocument();
    // The sessions themselves, weekday and all -- not "2 dates".
    // Sep/Sept is the platform's own en-GB abbreviation, so only the parts the
    // component decides are asserted.
    expect(screen.getByText(/^Wed 02 Sept? 2026$/)).toBeInTheDocument();
    expect(screen.getByText(/^Wed 09 Sept? 2026$/)).toBeInTheDocument();
    expect(screen.getByText(/2 of this module's 3 sessions/)).toBeInTheDocument();
  });

  it('warns about a busy tutor and allows creating the delivery with that tutor', async () => {
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Test-Conflict');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    vi.mocked(showCurriculumConfirm).mockResolvedValueOnce(true as never);
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    expect(screen.getByText(/You can keep this tutor and save anyway/)).toBeInTheDocument();
    // The clash is a heads-up before the create, never a refusal of it.
    expect(vi.mocked(showCurriculumConfirm).mock.calls.at(-1)?.[0]).toMatchObject({
      title: 'Check these dates before creating', confirmButtonText: 'Create anyway',
      text: expect.stringMatching(/Tutor One is already teaching/),
    });
    await waitFor(() => expect(createGroupModuleMock).toHaveBeenCalledWith('GROUP-1', expect.objectContaining({
      tutor: 'Tutor One', allowTutorConflict: true,
    })));
  });

  it('goes back to the form, creating nothing, when the author chooses to change the dates', async () => {
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Test-Conflict');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    vi.mocked(showCurriculumConfirm).mockResolvedValueOnce(false as never);
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(vi.mocked(showCurriculumConfirm)).toHaveBeenCalledWith(expect.objectContaining({ cancelButtonText: 'Go back and change' })));
    expect(createGroupModuleMock).not.toHaveBeenCalled();
    expect(screen.getByPlaceholderText('e.g. Data Modelling')).toHaveValue('Test-Conflict');
  });

  it('allows editing with a known clash and does not override after choosing a free tutor', async () => {
    renderDrawer({ module: { id: 'MOD-1', name: 'Data Foundations', groupId: 'GROUP-1', tutor: 'Tutor One',
      startDate: '2026-09-02' }, tutorNames: ['Tutor One', 'Tutor Two'] });
    expect(await screen.findByText(/You can keep this tutor and save anyway/)).toBeInTheDocument();
    await userEvent.type(screen.getByPlaceholderText('Optional delivery notes'), 'Updated notes');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModuleMock.mock.calls.at(-1)?.[1]).toMatchObject({
      tutor: 'Tutor One', allowTutorConflict: true,
    }));
    await choose('Tutor', 'Tutor Two');
    await userEvent.click(screen.getByRole('button', { name: 'Save module' }));
    await waitFor(() => expect(updateCurriculumModuleMock.mock.calls.at(-1)?.[1]).toMatchObject({ tutor: 'Tutor Two' }));
    expect(updateCurriculumModuleMock.mock.calls.at(-1)?.[1].allowTutorConflict).not.toBe(true);
  });

  it('offers the tutors the slot is free for as the fix', async () => {
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());
    await choose('Tutor', 'Tutor One');

    await userEvent.click(await screen.findByRole('button', { name: /Tutor Two/ }));

    expect(screen.getByRole('combobox', { name: /tutor/i })).toHaveTextContent('Tutor Two');
    expect(screen.queryByText(/is already teaching in this slot/)).not.toBeInTheDocument();
  });

  it('warns about a later group clash and retries only that delivery', async () => {
    const twoGroups = [...groups, { ...groups[0], id: 'GROUP-2', name: 'Group B' }];
    createGroupModuleMock.mockResolvedValueOnce({ created: [{ moduleCatalogueId: 'MOD-A' }] } as never)
      .mockRejectedValueOnce(new CurriculumApiError('Conflict', 409, '/groups/GROUP-2/modules/', {
        error: 'Tutor One is already teaching.', tutor: 'Tutor One', tutorConflicts: BUSY_ROSTER.results[0].conflicts,
      }));
    renderDrawer({ groups: twoGroups, defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1' } });
    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Multi group');
    await userEvent.click(screen.getByRole('button', { name: /Group A/ }));
    await userEvent.click(screen.getByRole('button', { name: /Group B/ }));
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());
    await choose('Tutor', 'Tutor One');
    expect(await screen.findByText(/You can keep this tutor and save anyway/)).toBeInTheDocument();
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    vi.mocked(showCurriculumConfirm).mockResolvedValueOnce(true as never);
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));
    expect(await screen.findByText(/You can keep this tutor for Group B/)).toBeInTheDocument();
    expect(createGroupModuleMock.mock.calls[1][1].allowTutorConflict).not.toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'Book anyway' }));
    await waitFor(() => expect(createGroupModuleMock).toHaveBeenCalledTimes(3));
    expect(createGroupModuleMock.mock.calls.filter(([id]) => id === 'GROUP-1')).toHaveLength(1);
    expect(createGroupModuleMock).toHaveBeenLastCalledWith('GROUP-2', expect.objectContaining({ allowTutorConflict: true }));
  });

  it('marks the busy names in the picker, without blocking the choice', async () => {
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));

    expect(screen.getByText('Already teaching then')).toBeInTheDocument();
    expect(screen.getByText('Free in this slot')).toBeInTheDocument();
    expect(screen.getByText('2 clashes')).toBeInTheDocument();
    // Moving the delivery day or the time is a legitimate fix, so the busy name
    // is still selectable -- it is labelled, not disabled.
    expect(screen.getByRole('option', { name: /^Tutor One/ })).toBeEnabled();
  });

  it('says nothing at all when the slot books nothing', async () => {
    previewTutorAvailabilityRosterMock.mockResolvedValue({
      ...BUSY_ROSTER,
      sessionDates: [],
      bookable: false,
    });
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await choose('Tutor', 'Tutor One');

    // An unbookable slot clashes with nothing, so a warning here would be a
    // guess -- and "everyone is free" would be a false all-clear.
    expect(screen.queryByText(/is already teaching in this slot/)).not.toBeInTheDocument();
  });

  it('lets the save through when the preview itself fails', async () => {
    // Advisory only: a preview that cannot answer must degrade to the old
    // find-out-on-save behaviour, never to a form that refuses to save.
    previewTutorAvailabilityRosterMock.mockRejectedValue(new Error('offline'));
    renderPlacedDrawer();

    await userEvent.type(screen.getByPlaceholderText('e.g. Data Modelling'), 'Test-Conflict');
    await choose('Tutor', 'Tutor One');
    if (screen.queryByRole('combobox', { name: /Study week starts on/i })?.textContent?.includes('Choose a weekday')) {
      await choose('Study week starts on', 'Tuesday');
    }
    await userEvent.click(screen.getByRole('button', { name: 'Create module' }));

    await waitFor(() => expect(createGroupModuleMock).toHaveBeenCalledTimes(1));
  });

  /** The group heading printed above an option, read back from the open menu. */
  function headingsInOrder() {
    return screen.getAllByText(/^(Free in this slot|Already teaching then|Not verified)$/).map(node => node.textContent);
  }

  it('never shows a name the roster has no answer for as free', async () => {
    // The reported case: a tutor a module carries but the directory does not,
    // which the roster used to leave out -- and the picker filed under "free".
    renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
      tutorNames: ['Tutor One', 'Tutor Two', 'kentbusinesscollege.org'],
    });
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));

    expect(screen.getByRole('option', { name: /kentbusinesscollege\.org.*Not covered by the availability check/ })).toBeEnabled();
    expect(headingsInOrder()).toEqual(['Free in this slot', 'Already teaching then', 'Not verified']);
  });

  it('shows a module-only tutor as busy, with the clashing module and time, once the roster answers', async () => {
    previewTutorAvailabilityRosterMock.mockResolvedValue({
      ...BUSY_ROSTER,
      results: [
        ...BUSY_ROSTER.results,
        {
          tutor: 'kentbusinesscollege.org',
          available: false,
          message: 'kentbusinesscollege.org is already teaching "Test-Replac" at 11:00-13:00 on 02 Sep 2026.',
          conflicts: [{
            moduleCatalogueId: 'MOD-REPLAC',
            moduleName: 'Test-Replac',
            programme: 'Final Test',
            cohort: 'Latest Temas Test',
            group: 'G1',
            startTime: '11:00',
            endTime: '13:00',
            dates: ['2026-09-02'],
          }],
        },
      ],
    });
    renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
      tutorNames: ['Tutor One', 'Tutor Two', 'kentbusinesscollege.org'],
    });
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));

    expect(screen.getByRole('option', { name: /kentbusinesscollege\.org.*Test-Replac 11:00-13:00.*1 clashes/ })).toBeInTheDocument();
    expect(screen.queryByText('Not verified')).not.toBeInTheDocument();
    // One heading per status, however the names interleave alphabetically.
    expect(headingsInOrder()).toEqual(['Free in this slot', 'Already teaching then']);
  });

  it('matches a name to its verdict the way the save matches it', async () => {
    renderDrawer({
      lockGroup: true,
      defaults: { programmeId: 'PROG-DATA', cohortId: 'COHORT-1', groupId: 'GROUP-1' },
      tutorNames: ['tutor one.', 'Tutor Two'],
    });
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));

    expect(screen.getByRole('option', { name: /^tutor one\..*MBA-TESt/ })).toBeInTheDocument();
    expect(screen.queryByText('Not verified')).not.toBeInTheDocument();
  });

  it('marks every name unverified when the check fails, and says so', async () => {
    previewTutorAvailabilityRosterMock.mockRejectedValue(new Error('offline'));
    renderPlacedDrawer();
    await waitFor(() => expect(previewTutorAvailabilityRosterMock).toHaveBeenCalled());

    expect(await screen.findByText(/Could not check who is free in this slot/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('combobox', { name: /tutor/i }));

    expect(screen.queryByText('Free in this slot')).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^Tutor One.*The availability check failed/ })).toBeEnabled();
    expect(screen.getByRole('option', { name: /^Tutor Two.*The availability check failed/ })).toBeEnabled();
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
