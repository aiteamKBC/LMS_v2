import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/curriculumApi';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { changeModuleDecision, moduleCalendarRows, moduleDecisionPatch, resetModuleDecisions } from '../deliveryCalendar';
import { moduleDecisionSaveError, privateClosureSaveError } from '../calendarSaveSafety';
import { reloadCalendarCountries } from '../useCalendarCountries';
import { MemoryRouter } from 'react-router-dom';
import { ModuleFormDrawer } from '../moduleForm';
import { fetchCurriculumRecordSnapshot } from '../recordSnapshot';
import { moduleFormTarget } from '../moduleForm.helpers';

vi.mock('../recordSnapshot', () => ({fetchCurriculumRecordSnapshot:vi.fn()}));
vi.mock('@/components/feature/CurriculumSweetAlert', () => ({showCurriculumAlert:vi.fn(),showCurriculumConfirm:vi.fn()}));
vi.mock('@/api/moduleHours', async original => ({...(await original<object>()),fetchModuleHoursTarget:vi.fn(async()=>({moduleId:'M',targetMinutes:null,canMatch:false,revision:'hours'}))}));

vi.mock('@/lib/curriculumApi', async original => ({ ...(await original<typeof api>()),
  fetchCountryCalendars: vi.fn(), importCountryCalendar: vi.fn(), previewModuleSessionPlan: vi.fn(),
  updateCurriculumModule:vi.fn(), createGroupModule:vi.fn(), previewTutorAvailabilityRoster:vi.fn(),
}));
const policy: api.DeliveryCalendarPolicy = {country:'GB',weekendDays:['Saturday','Sunday'],observePublicHolidays:true,manualHolidays:[],excludedHolidayIds:[]};
const holiday: api.ModuleHolidayOption = {id:'public-H',calendarHolidayId:'H',label:'Synthetic holiday',startDate:'2030-02-01',endDate:'2030-02-01',source:'gov.uk',
  eligible:true,editable:true,inherited:false,effective:false,moduleDecision:null,cohortDecision:'exclude',decisionUnavailableReason:''};
const hidden: api.ModuleHolidayOption = {...holiday,id:'public-A',calendarHolidayId:'A',label:'Archived holiday',eligible:false,editable:false,moduleDecision:'include',decisionUnavailableReason:'Archived holiday.'};
const saved: api.ModuleHolidayDecision[] = [{calendarHolidayId:'A',decision:'include'}];
const calendar: api.ModuleHolidayCalendar = {moduleCatalogueId:'M',cohortId:'C',effectivePolicy:policy,holidays:[holiday,hidden],effectiveHolidays:[],decisions:saved,editableHolidayIds:['H']};
function Editor({initial=calendar}:{initial?:api.ModuleHolidayCalendar}) {
  const [decisions,setDecisions]=useState(initial.decisions);
  const [value,setValue]=useState<api.DeliveryCalendarPolicy|null>(null);
  return <><DeliveryCalendarEditor module moduleCatalogueId="M" cohortId="C" value={value} onChange={setValue}
    inheritedPolicy={policy} legacyHolidays={[]} startDate="2030-01-01" endDate="2030-06-01"
    decisions={decisions} onDecisionsChange={setDecisions} onReadyChange={()=>{}} onHolidaysChange={()=>{}} />
    <output data-testid="decisions">{JSON.stringify(decisions)}</output></>;
}
describe('canonical Module holiday decisions',()=>{
  beforeEach(async()=>{
    vi.clearAllMocks();
    vi.mocked(api.fetchCountryCalendars).mockResolvedValue({countries:[{code:'GB',label:'United Kingdom',isSupported:true,coverageLabel:'England',weekendDays:['Saturday','Sunday']}],calendars:[]});
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValue({sessions:[],finalEndDate:'',warnings:[],skippedHolidays:[],holidayCalendar:calendar});
    await reloadCalendarCountries();
    vi.mocked(fetchCurriculumRecordSnapshot).mockResolvedValue({revision:'revision-1',record:null});
    vi.mocked(api.updateCurriculumModule).mockResolvedValue({updated:true,revision:'revision-2',
      module:{id:'M',moduleCatalogueId:'M',name:'Synthetic module',holidayCalendar:calendar} as api.CurriculumModule});
  });
  it('preserves the inherited exclusion until this Module includes the canonical identity',()=>{
    expect(moduleCalendarRows(calendar,saved)[0].effective).toBe(false);
    expect(moduleCalendarRows(calendar,changeModuleDecision(saved,'H','include'))[0].effective).toBe(true);
    expect(moduleCalendarRows(calendar,changeModuleDecision(saved,'H','exclude'))[0].effective).toBe(false);
  });
  it('keeps saved decisions when converting a record for reopening',()=>{
    const record={id:'public-alias',moduleCatalogueId:'M',name:'Synthetic module',holidayCalendar:calendar} as api.CurriculumModule;
    const target=moduleFormTarget(record);
    expect(target?.id).toBe('M');
    expect(target?.holidayCalendar).toBe(calendar);
    expect(target?.holidayCalendar?.decisions).toEqual(saved);
  });
  it('never lets include activate an ineligible or archived holiday',()=>{
    expect(moduleCalendarRows(calendar,saved)[1].effective).toBe(false);
    expect(moduleCalendarRows({...calendar,holidays:[{...holiday,eligible:false}]},[{calendarHolidayId:'H',decision:'include'}])[0].effective).toBe(false);
  });
  it('sends only changed canonical identities and preserves hidden relationships',()=>{
    const next=changeModuleDecision(saved,'H','include');
    expect(moduleDecisionPatch(saved,next)).toEqual({holidayDecisionScope:['H'],holidayDecisions:[{calendarHolidayId:'H',decision:'include'}]});
    expect(next).toContainEqual(saved[0]);
  });
  it('distinguishes omitted decisions from explicit scoped reset',()=>{
    expect(moduleDecisionPatch(saved,saved)).toBeNull();
    const before=changeModuleDecision(saved,'H','exclude');
    const reset=resetModuleDecisions(before,['H']);
    expect(reset).toEqual(saved);
    expect(moduleDecisionPatch(before,reset)).toEqual({holidayDecisionScope:['H'],holidayDecisions:[]});
  });
  it('requires verified editable scope before persistence',()=>{
    const patch=moduleDecisionPatch([], [{calendarHolidayId:'H',decision:'include'}]);
    expect(moduleDecisionSaveError(patch,null)).toBeTruthy();
    expect(moduleDecisionSaveError(patch,calendar)).toBeFalsy();
    expect(moduleDecisionSaveError({holidayDecisionScope:['A'],holidayDecisions:[]},calendar)).toBeTruthy();
  });
  it('keeps private closure save protection',()=>{
    expect(privateClosureSaveError({...policy,manualHolidays:[holiday]})).toBeTruthy();
    expect(privateClosureSaveError(policy,[holiday])).toBeTruthy();
  });
  it('shows inherited/excluded and saved inactive decisions without changing public ids',async()=>{
    render(<Editor/>);
    expect(await screen.findByRole('combobox',{name:'Decision for Synthetic holiday'})).toHaveValue('');
    expect(screen.getByText(/inherited: teaching permitted/)).toBeVisible();
    expect(screen.getByRole('combobox',{name:'Decision for Archived holiday'})).toBeDisabled();
    expect(screen.getByText('Archived holiday.')).toBeVisible();
    expect(holiday.id).toBe('public-H');
  });
  it('changes only this Module and resets editable decisions while retaining hidden draft state',async()=>{
    render(<Editor/>);
    const choice=await screen.findByRole('combobox',{name:'Decision for Synthetic holiday'});
    fireEvent.change(choice,{target:{value:'include'}});
    expect(screen.getByTestId('decisions')).toHaveTextContent('"calendarHolidayId":"H","decision":"include"');
    fireEvent.click(screen.getByRole('button',{name:'Reset editable holiday decisions to inheritance'}));
    expect(JSON.parse(screen.getByTestId('decisions').textContent!)).toEqual(saved);
    expect(api.importCountryCalendar).not.toHaveBeenCalled();
  });
  it('disables a snapshot holiday without canonical identity and explains why',async()=>{
    vi.mocked(api.previewModuleSessionPlan).mockResolvedValueOnce({sessions:[],finalEndDate:'',warnings:[],skippedHolidays:[],holidayCalendar:{...calendar,
      holidays:[{...holiday,calendarHolidayId:undefined,editable:false,decisionUnavailableReason:'No confirmed canonical identity.'}],editableHolidayIds:[]}});
    render(<Editor/>);
    expect(await screen.findByRole('combobox',{name:'Decision for Synthetic holiday'})).toBeDisabled();
    expect(screen.getByText('No confirmed canonical identity.')).toBeVisible();
  });
  it('sends the existing preview endpoint the owner and settings without saving',async()=>{
    render(<Editor/>);
    await waitFor(()=>expect(api.previewModuleSessionPlan).toHaveBeenCalledWith({moduleCatalogueId:'M',cohortId:'C',calendarPolicy:null,startDate:'2030-01-01',endDate:'2030-06-01',calendarOnly:true}));
    expect(api.importCountryCalendar).not.toHaveBeenCalled();
  });
  it('does not present an unverified calendar as an empty successful result',async()=>{
    vi.mocked(api.previewModuleSessionPlan).mockRejectedValueOnce(new Error('Synthetic unavailable'));
    render(<Editor/>);
    expect(await screen.findByRole('alert')).toHaveTextContent('Synthetic unavailable');
    expect(screen.getByTestId('decisions')).toHaveTextContent('"calendarHolidayId":"A"');
  });
  it('saves a decision-only PATCH with revision and no structure or scheduling payload',async()=>{
    const onSaved=vi.fn(), onClose=vi.fn();
    render(<MemoryRouter><ModuleFormDrawer open module={{id:'M',catalogueId:'M',name:'Synthetic module',holidayCalendar:calendar} as api.CurriculumModule}
      programmes={[]} cohorts={[]} groups={[]} tutorNames={[]} onClose={onClose} onSaved={onSaved}/></MemoryRouter>);
    fireEvent.change(await screen.findByRole('combobox',{name:'Decision for Synthetic holiday'}),{target:{value:'include'}});
    fireEvent.click(screen.getByRole('button',{name:/Save module/i}));
    await waitFor(()=>expect(api.updateCurriculumModule).toHaveBeenCalledWith('M',{
      expectedRevision:'revision-1',holidayDecisionScope:['H'],holidayDecisions:[{calendarHolidayId:'H',decision:'include'}]}));
    expect(api.createGroupModule).not.toHaveBeenCalled();
    expect(onSaved).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });
  it('retains the decision draft after a stale revision or failed save',async()=>{
    vi.mocked(api.updateCurriculumModule).mockRejectedValue(new api.CurriculumApiError('Synthetic conflict',409,'/modules/M',{
      error:'Revision changed; reload before saving.',code:'stale_module_revision',currentRevision:'revision-2'}));
    const onSaved=vi.fn(),onClose=vi.fn();
    render(<MemoryRouter><ModuleFormDrawer open module={{id:'M',catalogueId:'M',name:'Synthetic module',holidayCalendar:calendar} as api.CurriculumModule}
      programmes={[]} cohorts={[]} groups={[]} tutorNames={[]} onClose={onClose} onSaved={onSaved}/></MemoryRouter>);
    const choice=await screen.findByRole('combobox',{name:'Decision for Synthetic holiday'});
    fireEvent.change(choice,{target:{value:'exclude'}});
    fireEvent.click(screen.getByRole('button',{name:/Save module/i}));
    expect(await screen.findByText('Revision changed; reload before saving.')).toBeVisible();
    expect(choice).toHaveValue('exclude');
    expect(onSaved).not.toHaveBeenCalled();expect(onClose).not.toHaveBeenCalled();
  });
});
