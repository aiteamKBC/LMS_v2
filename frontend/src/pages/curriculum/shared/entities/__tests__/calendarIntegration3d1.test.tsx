import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/curriculumApi';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { CohortFormDrawer } from '../forms';
import { effectiveCalendarHolidays, englandCalendarHolidays } from '../deliveryCalendar';
import { reloadCalendarCountries } from '../useCalendarCountries';

vi.mock('../recordSnapshot', () => ({ fetchCurriculumRecordSnapshot: vi.fn(async () => ({ revision: '', record: null })) }));
vi.mock('@/components/feature/CurriculumSweetAlert', () => ({ showCurriculumAlert: vi.fn(), showCurriculumConfirm: vi.fn() }));
vi.mock('@/lib/curriculumApi', async original => ({ ...(await original<typeof api>()),
  fetchCountryCalendars: vi.fn(), importCountryCalendar: vi.fn(async () => ({ holidays: [] })),
  previewModuleSessionPlan: vi.fn(),
  previewCohortEndDate: vi.fn(async () => ({ endDate: '2030-12-31', practicalEndDate: '2030-12-31', baseEndDate: '2030-12-31', warnings: [] })),
}));
const policy: api.DeliveryCalendarPolicy = { country:'GB', weekendDays:['Saturday','Sunday'], observePublicHolidays:true, excludedHolidayIds:[], manualHolidays:[] };
const holiday: api.ModuleHolidayOption = { id:'shared', calendarHolidayId:'H', label:'Public holiday', startDate:'2030-02-01', endDate:'2030-02-01', source:'gov.uk',
  eligible:true, editable:true, inherited:true, effective:true, moduleDecision:null, cohortDecision:null, decisionUnavailableReason:'' };
const calendar: api.ModuleHolidayCalendar = { moduleCatalogueId:'M', cohortId:'C', effectivePolicy:policy, holidays:[holiday], effectiveHolidays:[holiday], decisions:[], editableHolidayIds:['H'] };
const response = (row: api.ModuleHolidayOption): api.CurriculumSessionPlanPreview => ({ sessions:[], finalEndDate:'', skippedHolidays:[], warnings:[],
  holidayCalendar:{...calendar,holidays:[row],effectiveHolidays:[row]} });
const programmes = [{id:'P',name:'Synthetic programme'}] as api.CurriculumProgramme[];
const cohort = {id:'C',programmeId:'P',name:'Synthetic cohort',startDate:'2030-02-01',endDate:'2030-12-31',durationMonths:11} as api.CurriculumCohort;

describe('3D.1 calendar consumer integration', () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    vi.mocked(api.fetchCountryCalendars).mockResolvedValue({countries:[
      {code:'GB',label:'United Kingdom',isSupported:true,weekendDays:['Saturday','Sunday'],coverageLabel:'England'},
      {code:'SA',label:'Saudi Arabia',isSupported:true,weekendDays:['Friday','Saturday'],coverageLabel:''},
    ],calendars:[]});
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValue(response(holiday));
    await reloadCalendarCountries();
  });

  it('scopes GB to GOV.UK and excludes authored closures without mutating history', () => {
    const global = {...holiday,id:'global',source:'authored' as const,country:''};
    const gb = {...global,id:'gb',country:'GB'};
    expect(englandCalendarHolidays([holiday, global, gb, {...global,id:'sa-local',country:'SA'},
      {...holiday,id:'sa-public',source:'calendarific',country:'SA'}])).toEqual([holiday]);
    expect(global.source).toBe('authored');
    expect(gb.country).toBe('GB');
  });

  it('does not collapse separate canonical holidays sharing a public id', () => {
    const local = {...holiday,calendarHolidayId:'L'};
    expect(effectiveCalendarHolidays(policy,[holiday,local])).toEqual([holiday,local]);
    expect(effectiveCalendarHolidays(policy,[holiday,holiday])).toEqual([holiday]);
  });

  it('excludes authored rows when canonical IDs are unavailable in a draft', () => {
    const official = {...holiday,calendarHolidayId:null};
    const local = {...official,source:'authored' as const};
    expect(effectiveCalendarHolidays(policy,[official,local])).toEqual([official]);
    expect(local.source).toBe('authored');
  });

  it('keeps false, empty weekends and private preview values intact', () => {
    const local = {...holiday,id:'manual:draft',source:'authored' as const};
    const draft = {...policy,observePublicHolidays:false,weekendDays:[],manualHolidays:[local]};
    expect(effectiveCalendarHolidays(draft,[holiday])).toEqual([]);
    expect(draft.weekendDays).toEqual([]);
    expect(draft.manualHolidays).toEqual([local]);
  });

  it('re-requests canonical preview when a holiday date changes under the same id', async () => {
    const onHolidaysChange = vi.fn();
    const props = {module:true,moduleCatalogueId:'M',cohortId:'C',value:null,onChange:vi.fn(),inheritedPolicy:policy,
      startDate:'2030-01-01',endDate:'2030-12-31',onHolidaysChange,onReadyChange:vi.fn()};
    const view = render(<DeliveryCalendarEditor {...props} legacyHolidays={[holiday]}/>);
    await waitFor(() => expect(onHolidaysChange).toHaveBeenLastCalledWith([holiday]));
    const moved = {...holiday,startDate:'2030-02-08',endDate:'2030-02-08'};
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValue(response(moved));
    view.rerender(<DeliveryCalendarEditor {...props} legacyHolidays={[moved]}/>);
    await waitFor(() => expect(onHolidaysChange).toHaveBeenLastCalledWith([moved]));
    expect(api.previewModuleSessionPlan).toHaveBeenCalledTimes(2);
    expect(api.importCountryCalendar).not.toHaveBeenCalled();
  });

  it('ignores an obsolete canonical preview that resolves after a newer definition', async () => {
    let resolveOld!: (value: api.CurriculumSessionPlanPreview) => void;
    vi.mocked(api.previewModuleSessionPlan).mockReturnValueOnce(new Promise(done => {resolveOld=done;}));
    const onHolidaysChange = vi.fn();
    const props = {module:true,moduleCatalogueId:'M',cohortId:'C',value:null,onChange:vi.fn(),
      startDate:'2030-01-01',endDate:'2030-12-31',onHolidaysChange,onReadyChange:vi.fn()};
    const view = render(<DeliveryCalendarEditor {...props} legacyHolidays={[holiday]}/>);
    await waitFor(() => expect(api.previewModuleSessionPlan).toHaveBeenCalledTimes(1));
    const moved = {...holiday,label:'New definition',startDate:'2030-02-08',endDate:'2030-02-08'};
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValue(response(moved));
    view.rerender(<DeliveryCalendarEditor {...props} legacyHolidays={[moved]}/>);
    await waitFor(() => expect(onHolidaysChange).toHaveBeenLastCalledWith([moved]));
    await act(async () => resolveOld(response(holiday)));
    expect(onHolidaysChange).toHaveBeenLastCalledWith([moved]);
    expect(screen.queryByRole('combobox',{name:'Decision for Public holiday'})).not.toBeInTheDocument();
  });

  it('does not replace explicitly empty module holidays with the Cohort list', async () => {
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValue({...response(holiday),holidayCalendar:{...calendar,holidays:[],effectiveHolidays:[]}});
    const changed = vi.fn();
    render(<DeliveryCalendarEditor module moduleCatalogueId="M" value={null} onChange={vi.fn()}
      legacyHolidays={[holiday]} startDate="2030-01-01" endDate="2030-12-31" onHolidaysChange={changed} onReadyChange={vi.fn()}/>);
    await waitFor(() => expect(changed).toHaveBeenLastCalledWith([]));
    expect(screen.queryByRole('combobox',{name:'Decision for Public holiday'})).not.toBeInTheDocument();
  });

  it('shows a Saudi Friday rest-day notice in the actual Cohort drawer', async () => {
    render(<CohortFormDrawer open cohort={{...cohort,calendarPolicy:{...policy,country:'SA',weekendDays:['Friday','Saturday']}}}
      programmes={programmes} holidays={[]} onClose={vi.fn()} onSaved={vi.fn()}/>);
    expect(await screen.findByText('Friday: weekly rest day')).toBeVisible();
    await waitFor(() => expect(api.importCountryCalendar).toHaveBeenCalled());
  });

  it('does not warn about a Sunday when the Cohort has an explicitly empty rest-day override', async () => {
    render(<CohortFormDrawer open cohort={{...cohort,startDate:'2030-02-03',calendarPolicy:{...policy,weekendDays:[]}}}
      programmes={programmes} holidays={[]} onClose={vi.fn()} onSaved={vi.fn()}/>);
    await waitFor(() => expect(screen.getByRole('button',{name:/Save cohort/i})).toBeEnabled());
    expect(screen.queryByText(/Sunday is a weekend/)).not.toBeInTheDocument();
  });

  it('filters the inherited GB Cohort picker without changing saved exclusions', async () => {
    render(<CohortFormDrawer open cohort={{...cohort,calendarPolicy:null,excludedHolidayIds:['shared']}}
      programmes={programmes} holidays={[holiday,{...holiday,id:'foreign',label:'Foreign holiday',source:'calendarific',country:'SA'}]}
      onClose={vi.fn()} onSaved={vi.fn()}/>);
    const checks = await screen.findAllByRole('checkbox',{name:/Public holiday/});
    expect(checks.every(item => !(item as HTMLInputElement).checked)).toBe(true);
    expect(screen.queryByRole('checkbox',{name:/Foreign holiday/})).not.toBeInTheDocument();
  });
});
