import { useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fetchCountryCalendars, importCountryCalendar, type CurriculumHoliday, type DeliveryCalendarPolicy } from '@/lib/curriculumApi';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { calendarPreset, calendarSessionClashes, effectiveCalendarHolidays } from '../deliveryCalendar';

import { reloadCalendarCountries } from '../useCalendarCountries';
vi.mock('@/lib/curriculumApi', () => ({ importCountryCalendar: vi.fn(), fetchCountryCalendars: vi.fn() }));
const countries = [
  { code: 'GB', label: 'United Kingdom', isSupported: true, weekendDays: ['Saturday', 'Sunday'], coverageLabel: 'England' },
  { code: 'SA', label: 'Saudi Arabia', isSupported: true, weekendDays: ['Friday', 'Saturday'], coverageLabel: '' },
  { code: 'EG', label: 'Egypt', isSupported: true, weekendDays: ['Friday', 'Saturday'], coverageLabel: '' },
];
const england: CurriculumHoliday[] = [{ id: 'uk', label: 'UK public day', startDate: '2026-09-22', endDate: '2026-09-22', source: 'gov.uk' }];
const saudi: CurriculumHoliday[] = [{ id: 'sa', label: 'Saudi public day', startDate: '2026-09-23', endDate: '2026-09-23', source: 'calendarific', country: 'SA' }];

function Harness({ module = false, inheritedPolicy = null, inheritedExcludedIds = [] }: { module?: boolean; inheritedPolicy?: DeliveryCalendarPolicy | null; inheritedExcludedIds?: string[] }) {
  const [value, setValue] = useState<DeliveryCalendarPolicy | null>(null);
  const [rows, setRows] = useState<CurriculumHoliday[]>([]);
  const [ready, setReady] = useState(true);
  return <><DeliveryCalendarEditor value={value} onChange={setValue} legacyHolidays={england} module={module}
    inheritedPolicy={inheritedPolicy} inheritedExcludedIds={inheritedExcludedIds} startDate="2026-09-01" endDate="2026-09-30" onHolidaysChange={setRows} onReadyChange={setReady} />
    <output data-testid="policy">{JSON.stringify(value)}</output><output data-testid="effective">{JSON.stringify(rows)}</output><output data-testid="ready">{String(ready)}</output></>;
}

describe('delivery calendar choices', () => {
  beforeEach(async () => {
    vi.mocked(importCountryCalendar).mockReset().mockResolvedValue({ holidays: saudi });
    vi.mocked(fetchCountryCalendars).mockReset().mockResolvedValue({ countries, calendars: [] });
    await reloadCalendarCountries();
  });

  it('leaves England inherited without making an API request', async () => {
    render(<Harness />);
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toBe(JSON.stringify(england)));
    expect(screen.getByTestId('policy').textContent).toBe('null');
    expect(screen.getByLabelText('Saturday')).toBeChecked();
    expect(importCountryCalendar).not.toHaveBeenCalled();
  });

  it('loads Saudi holidays and lets the author confirm or change rest days', async () => {
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'SA' } });
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    expect(screen.getByLabelText('Friday')).toBeChecked();
    expect(screen.getByLabelText('Sunday')).not.toBeChecked();
    fireEvent.click(screen.getByLabelText('Saturday'));
    expect(JSON.parse(screen.getByTestId('policy').textContent || '{}').weekendDays).toEqual(['Friday']);
    expect(importCountryCalendar).toHaveBeenCalledTimes(1);
  });

  it('shows custom holidays on the default calendar without saving a change merely by opening the form', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    expect(screen.getByRole('textbox', { name: 'Holiday name' })).toBeVisible();
    expect(screen.getByTestId('policy').textContent).toBe('null');
    fireEvent.click(screen.getByRole('button', { name: 'Hide custom holiday form' }));
    expect(screen.getByTestId('policy').textContent).toBe('null');
  });

  it('adds a module holiday directly from inheritance while preserving the country, exclusions and cohort', async () => {
    const inherited = calendarPreset(countries, 'SA');
    render(<Harness module inheritedPolicy={inherited} inheritedExcludedIds={['sa']} />);
    await waitFor(() => expect(screen.getByTestId('ready').textContent).toBe('true'));
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    expect(screen.getByTestId('policy').textContent).toBe('null');
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'Reading break' } });
    fireEvent.change(screen.getByLabelText('First day off'), { target: { value: '2026-09-24' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add to preview' }));
    const selected = JSON.parse(screen.getByTestId('policy').textContent || '{}');
    expect(selected).toMatchObject({ country: 'SA', weekendDays: ['Friday', 'Saturday'], excludedHolidayIds: ['sa'],
      manualHolidays: [{ label: 'Reading break', startDate: '2026-09-24', endDate: '2026-09-24' }] });
    expect(inherited).toEqual(calendarPreset(countries, 'SA'));
    await waitFor(() => expect(screen.getByTestId('effective').textContent).not.toContain('Saudi public day'));
  });

  it('unticks a public holiday without changing the provider data', async () => {
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'SA' } });
    await screen.findByText(/Saudi public day/);
    fireEvent.click(screen.getByRole('checkbox', { name: /Saudi public day/ }));
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toBe('[]'));
    expect(saudi).toHaveLength(1);
    expect(JSON.parse(screen.getByTestId('policy').textContent || '{}').excludedHolidayIds).toEqual(['sa']);
  });

  it('makes module customizations explicit and restores inheritance', async () => {
    render(<Harness module inheritedPolicy={calendarPreset(countries, 'SA')} />);
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    expect(screen.queryByLabelText('Country')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Customize this module' }));
    fireEvent.click(screen.getByLabelText('Friday'));
    expect(JSON.parse(screen.getByTestId('policy').textContent || '{}').weekendDays).toEqual(['Saturday']);
    fireEvent.click(screen.getByRole('button', { name: 'Use cohort calendar' }));
    expect(screen.getByTestId('policy').textContent).toBe('null');
  });

  it('keeps extra holidays optional and preserves an unfinished entry when its form is hidden', async () => {
    render(<Harness module inheritedPolicy={calendarPreset(countries, 'SA')} />);
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    fireEvent.click(screen.getByRole('button', { name: 'Customize this module' }));
    const original = screen.getByTestId('policy').textContent;
    expect(screen.queryByRole('textbox', { name: 'Holiday name' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'College break' } });
    fireEvent.change(screen.getByLabelText('First day off'), { target: { value: '2026-09-24' } });
    fireEvent.change(screen.getByLabelText('Last day off (optional)'), { target: { value: '2026-09-25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Hide custom holiday form' }));
    expect(screen.queryByRole('textbox', { name: 'Holiday name' })).not.toBeInTheDocument();
    expect(screen.getByTestId('policy').textContent).toBe(original);
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    expect(screen.getByRole('textbox', { name: 'Holiday name' })).toHaveValue('College break');
    expect(screen.getByLabelText('First day off')).toHaveValue('2026-09-24');
    expect(screen.getByLabelText('Last day off (optional)')).toHaveValue('2026-09-25');
    expect(screen.getByTestId('policy').textContent).toBe(original);
  });

  it('previews an extra holiday for this module without changing the cohort or clearing it with public holidays', async () => {
    const inherited = calendarPreset(countries, 'SA');
    render(<Harness module inheritedPolicy={inherited} />);
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    fireEvent.click(screen.getByRole('button', { name: 'Customize this module' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'College break' } });
    fireEvent.change(screen.getByLabelText('First day off'), { target: { value: '2026-09-24' } });
    fireEvent.change(screen.getByLabelText('Last day off (optional)'), { target: { value: '2026-09-25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add to preview' }));
    expect(screen.queryByRole('textbox', { name: 'Holiday name' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add custom holiday' })).toHaveFocus();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Apply public holidays' }));
    const selected = JSON.parse(screen.getByTestId('policy').textContent || '{}');
    expect(selected).toMatchObject({ country: 'SA', weekendDays: ['Friday', 'Saturday'], observePublicHolidays: false,
      manualHolidays: [{ label: 'College break', startDate: '2026-09-24', endDate: '2026-09-25', source: 'authored' }] });
    expect(selected.manualHolidays).toHaveLength(1);
    await waitFor(() => expect(JSON.parse(screen.getByTestId('effective').textContent || '[]')).toEqual(selected.manualHolidays));
    expect(inherited).toEqual(calendarPreset(countries, 'SA'));
    expect(screen.getByRole('checkbox', { name: /College break/ })).toBeChecked();
  });

  it('preserves an extra holiday draft through a country change and saves a single-day break', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Customize England calendar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'Campus break' } });
    fireEvent.change(screen.getByLabelText('First day off'), { target: { value: '2026-09-24' } });
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'SA' } });
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    expect(screen.getByRole('textbox', { name: 'Holiday name' })).toHaveValue('Campus break');
    expect(screen.getByLabelText('First day off')).toHaveValue('2026-09-24');
    fireEvent.click(screen.getByRole('button', { name: 'Add to preview' }));
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'GB' } });
    const selected = JSON.parse(screen.getByTestId('policy').textContent || '{}');
    expect(selected).toMatchObject({ country: 'GB', weekendDays: ['Saturday', 'Sunday'],
      manualHolidays: [{ label: 'Campus break', startDate: '2026-09-24', endDate: '2026-09-24', source: 'authored' }] });
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Campus break'));
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    expect(screen.getByRole('textbox', { name: 'Holiday name' })).toHaveValue('');
  });

  it('blocks an unavailable provider without pretending the holiday list is valid', async () => {
    vi.mocked(importCountryCalendar).mockRejectedValueOnce(new Error('Provider unavailable'));
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'EG' } });
    await screen.findByRole('alert');
    expect(screen.getByTestId('ready').textContent).toBe('false');
    expect(screen.getByTestId('effective').textContent).not.toContain('UK public day');
  });

  it('ignores a late Saudi response after returning to England', async () => {
    let resolve!: (value: { holidays: CurriculumHoliday[] }) => void;
    vi.mocked(importCountryCalendar).mockReturnValueOnce(new Promise(done => { resolve = done; }));
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'SA' } });
    fireEvent.click(screen.getByRole('button', { name: 'Restore England default' }));
    await act(async () => resolve({ holidays: saudi }));
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('UK public day'));
    expect(screen.getByTestId('effective').textContent).not.toContain('Saudi public day');
  });

  it('keeps manual closures when public holidays are disabled', () => {
    const manual = { ...england[0], id: 'manual:one', source: 'authored' as const };
    const selected = { ...calendarPreset(countries, 'SA'), observePublicHolidays: false, manualHolidays: [manual] };
    expect(effectiveCalendarHolidays(selected, saudi)).toEqual([manual]);
    expect(effectiveCalendarHolidays({ ...selected, weekendDays: [] }, [])).toEqual([manual]);
  });

  it('reviews each affected session date once and distinguishes weekly rest from public holidays', () => {
    const rows = calendarSessionClashes(['2026-09-19', '2026-09-23', '2026-09-23', '2026-09-24'], calendarPreset(countries, 'SA'), saudi);
    expect(rows).toEqual([
      { date: '2026-09-19', reason: 'Saturday: weekly rest day' },
      { date: '2026-09-23', reason: 'Public holiday: Saudi public day' },
    ]);
  });
});
