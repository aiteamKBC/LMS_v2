import { useState } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/curriculumApi';
import { CohortFormDrawer } from '../forms';
import { ModuleFormDrawer } from '../moduleForm';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { privateClosureSaveError } from '../calendarSaveSafety';
import { reloadCalendarCountries } from '../useCalendarCountries';

vi.mock('../recordSnapshot', () => ({ fetchCurriculumRecordSnapshot: vi.fn(async () => ({ revision: '', record: null })) }));
vi.mock('@/components/feature/CurriculumSweetAlert', () => ({ showCurriculumAlert: vi.fn(), showCurriculumConfirm: vi.fn() }));
vi.mock('@/lib/curriculumApi', async original => ({ ...(await original<typeof api>()),
  fetchCountryCalendars: vi.fn(), importCountryCalendar: vi.fn(async () => ({ holidays: [] })),
  createCurriculumCohort: vi.fn(), updateCurriculumCohort: vi.fn(async () => ({ updated: true })),
  updateCurriculumModule: vi.fn(), createGroupModule: vi.fn(),
  previewCohortEndDate: vi.fn(async () => ({ endDate: '2026-12-31', practicalEndDate: '2026-12-31', baseEndDate: '2026-12-31', warnings: [] })),
  previewModuleSessionPlan: vi.fn(async () => ({ sessions: [], finalEndDate: '', warnings: [], skippedHolidays: [] })),
  previewTutorAvailabilityRoster: vi.fn(async () => ({ sessionDates: [], startTime: '', endTime: '', bookable: false, results: [], availableCount: 0, busyCount: 0 })),
}));
const closure: api.CurriculumHoliday = { id: 'manual:synthetic', label: 'Draft break', startDate: '2026-10-01', endDate: '2026-10-01', source: 'authored' };
const holiday: api.CurriculumHoliday = { id: 'local:synthetic', label: 'Existing holiday', startDate: '2026-11-01', endDate: '2026-11-01', source: 'authored' };
const policy: api.DeliveryCalendarPolicy = { country: 'GB', weekendDays: ['Saturday', 'Sunday'], observePublicHolidays: true, manualHolidays: [], excludedHolidayIds: [] };
const programmes = [{ id: 'P', name: 'Synthetic programme' }] as api.CurriculumProgramme[];
const cohort = { id: 'C', name: 'Synthetic cohort', programmeId: 'P', startDate: '2026-09-01', endDate: '2026-12-31', durationMonths: 4, calendarPolicy: policy } as api.CurriculumCohort;

function renderCohort(calendarPolicy: api.DeliveryCalendarPolicy | null = policy, excludedHolidayIds?: string[]) {
  const onSaved = vi.fn();
  render(<CohortFormDrawer open cohort={{ ...cohort, calendarPolicy, excludedHolidayIds }} programmes={programmes} holidays={[holiday]} onClose={vi.fn()} onSaved={onSaved} />);
  return onSaved;
}

function Preview() {
  const [value, setValue] = useState<api.DeliveryCalendarPolicy | null>({ ...policy, manualHolidays: [closure] });
  return <><DeliveryCalendarEditor value={value} onChange={setValue} legacyHolidays={[holiday]} startDate="2026-09-01" endDate="2026-12-31" onReadyChange={() => {}} onHolidaysChange={() => {}} />
    <output>{JSON.stringify(value)}</output></>;
}

describe('calendar persistence contract', () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    vi.mocked(api.fetchCountryCalendars).mockResolvedValue({ countries: [{ code: 'GB', label: 'United Kingdom', isSupported: true, weekendDays: ['Saturday','Sunday'], coverageLabel: 'England' }], calendars: [] });
    await reloadCalendarCountries();
  });

  it('retains manual and session closure values when reporting unsupported persistence', () => {
    const value = { ...policy, manualHolidays: [closure] };
    expect(privateClosureSaveError(value)).toContain('preview-only');
    expect(privateClosureSaveError(null, [closure])).toContain('preview-only');
    expect(privateClosureSaveError(policy, [])).toBe('');
    expect(value.manualHolidays).toEqual([closure]);
  });

  it('blocks Cohort save and success notification without losing the preview closure', async () => {
    const saved = renderCohort({ ...policy, manualHolidays: [closure] });
    fireEvent.click(screen.getByRole('button', { name: /Save cohort/i }));
    expect(await screen.findAllByText(/Your draft has been kept/)).not.toHaveLength(0);
    expect(screen.getByRole('checkbox', { name: /Draft break/ })).toBeVisible();
    expect(api.updateCurriculumCohort).not.toHaveBeenCalled();
    expect(saved).not.toHaveBeenCalled();
  });

  it('keeps an unfinished hidden draft and refuses a save until explicitly discarded', async () => {
    renderCohort();
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'Unfinished' } });
    fireEvent.click(screen.getByRole('button', { name: 'Hide custom holiday form' }));
    fireEvent.click(screen.getByRole('button', { name: /Save cohort/i }));
    expect(api.updateCurriculumCohort).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    expect(screen.getByRole('textbox', { name: 'Holiday name' })).toHaveValue('Unfinished');
    fireEvent.click(screen.getByRole('button', { name: 'Discard unfinished holiday draft' }));
    fireEvent.click(screen.getByRole('button', { name: /Save cohort/i }));
    await waitFor(() => expect(api.updateCurriculumCohort).toHaveBeenCalled());
  });

  it('saves supported settings and Cohort exclusions through their existing relationship fields', async () => {
    renderCohort();
    const editor = within(screen.getByRole('region', { name: 'Delivery calendar' }));
    fireEvent.click(editor.getByRole('checkbox', { name: /Existing holiday/ }));
    fireEvent.click(editor.getByLabelText('Apply public holidays'));
    fireEvent.click(editor.getByLabelText('Saturday'));
    fireEvent.click(editor.getByLabelText('Sunday'));
    fireEvent.click(screen.getByRole('button', { name: /Save cohort/i }));
    await waitFor(() => expect(api.updateCurriculumCohort).toHaveBeenCalledWith('C', expect.objectContaining({
      excludedHolidayIds: ['local:synthetic'], holidayIds: [],
      calendarPolicy: expect.objectContaining({ observePublicHolidays: false, weekendDays: [], manualHolidays: [], excludedHolidayIds: [] }),
    })));
  });

  it('preserves closure drafts during settings edits and prevents a reset from silently deleting them', () => {
    render(<Preview />);
    fireEvent.click(screen.getByLabelText('Apply public holidays'));
    expect(screen.getByRole('checkbox', { name: /Draft break/ })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Restore England default' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Draft break' }));
    expect(screen.getByRole('button', { name: 'Restore England default' })).toBeEnabled();
  });

  it('retains existing Cohort relationship exclusions until the author explicitly reselects them', async () => {
    renderCohort(policy, ['local:synthetic']);
    const choice = screen.getByRole('checkbox', { name: /Existing holiday/ });
    expect(choice).not.toBeChecked();
    fireEvent.click(choice);
    fireEvent.click(screen.getByRole('button', { name: /Save cohort/i }));
    await waitFor(() => expect(api.updateCurriculumCohort).toHaveBeenCalledWith('C', expect.objectContaining({
      excludedHolidayIds: [], holidayIds: ['local:synthetic'],
    })));
  });

  it('refuses Module save with session closures without making an update request', async () => {
    render(<MemoryRouter><ModuleFormDrawer open module={{ id:'M', name:'Synthetic module', sessionHolidays:[closure] } as never}
      programmes={programmes} cohorts={[cohort]} groups={[]} tutorNames={[]} onClose={vi.fn()} onSaved={vi.fn()} /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /Save module/i }));
    expect(await screen.findByText(/Your draft has been kept/)).toBeVisible();
    expect(api.updateCurriculumModule).not.toHaveBeenCalled();
    expect(api.createGroupModule).not.toHaveBeenCalled();
  });
});
