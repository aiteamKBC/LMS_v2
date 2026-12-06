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

function Harness({ module = false, inheritedPolicy = null, inheritedExcludedIds = [], initialPolicy = null }: { initialPolicy?: DeliveryCalendarPolicy | null; module?: boolean; inheritedPolicy?: DeliveryCalendarPolicy | null; inheritedExcludedIds?: string[] }) {
  const [value, setValue] = useState<DeliveryCalendarPolicy | null>(initialPolicy);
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

  it('keeps the default calendar read-only until a supported setting changes', () => {
    render(<Harness />);
    expect(screen.queryByRole('button', { name: 'Add custom holiday' })).not.toBeInTheDocument();
    expect(screen.getByRole('note')).toHaveTextContent('Only official public holidays affect delivery dates');
    expect(screen.getByTestId('policy').textContent).toBe('null');
    expect(importCountryCalendar).not.toHaveBeenCalled();
  });

  it('preserves inherited country and exclusions without offering manual closures', async () => {
    const inherited = calendarPreset(countries, 'SA');
    render(<Harness module inheritedPolicy={inherited} inheritedExcludedIds={['sa']} />);
    await waitFor(() => expect(screen.getByTestId('ready').textContent).toBe('true'));
    expect(screen.queryByRole('button', { name: 'Add custom holiday' })).not.toBeInTheDocument();
    expect(screen.getByTestId('policy').textContent).toBe('null');
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toBe('[]'));
    expect(inherited).toEqual(calendarPreset(countries, 'SA'));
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

  it('preserves historical closures and blocks a reset that would discard them', async () => {
    const manual = { ...england[0], id: 'manual:history', source: 'authored' as const };
    const initial = { ...calendarPreset(countries), manualHolidays: [manual] };
    render(<Harness initialPolicy={initial} />);
    expect(screen.getByRole('button', { name: 'Restore England default' })).toBeDisabled();
    expect(screen.queryByRole('checkbox', { name: /UK public day/ })).toBeChecked();
    await waitFor(() => expect(JSON.parse(screen.getByTestId('effective').textContent || '[]')).toEqual(england));
    expect(JSON.parse(screen.getByTestId('policy').textContent || '{}').manualHolidays).toEqual([manual]);
    expect(initial.manualHolidays).toEqual([manual]);
  });

  it('excludes saved manual closures when public holidays are disabled without clearing history', async () => {
    const manual = { ...england[0], id: 'manual:history', source: 'authored' as const };
    const inherited = calendarPreset(countries, 'SA');
    render(<Harness module inheritedPolicy={inherited} initialPolicy={{ ...inherited, manualHolidays: [manual] }} />);
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    fireEvent.click(screen.getByLabelText('Apply public holidays'));
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toBe('[]'));
    const selected = JSON.parse(screen.getByTestId('policy').textContent || '{}');
    expect(selected).toMatchObject({ country: 'SA', weekendDays: ['Friday', 'Saturday'], observePublicHolidays: false, manualHolidays: [manual] });
    expect(inherited).toEqual(calendarPreset(countries, 'SA'));
  });

  it('preserves saved manual history through country changes while applying only official dates', async () => {
    const manual = { ...england[0], id: 'manual:history', label: 'Historical closure', source: 'authored' as const };
    render(<Harness initialPolicy={{ ...calendarPreset(countries), manualHolidays: [manual] }} />);
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'SA' } });
    await waitFor(() => expect(screen.getByTestId('effective').textContent).toContain('Saudi public day'));
    expect(screen.getByTestId('effective').textContent).not.toContain('Historical closure');
    fireEvent.change(screen.getByLabelText('Country'), { target: { value: 'GB' } });
    await waitFor(() => expect(JSON.parse(screen.getByTestId('effective').textContent || '[]')).toEqual(england));
    expect(JSON.parse(screen.getByTestId('policy').textContent || '{}')).toMatchObject({ country: 'GB', weekendDays: ['Saturday', 'Sunday'], manualHolidays: [manual] });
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

  it('retains manual history but excludes its dates when public holidays are disabled', () => {
    const manual = { ...england[0], id: 'manual:one', source: 'authored' as const };
    const selected = { ...calendarPreset(countries, 'SA'), observePublicHolidays: false, manualHolidays: [manual] };
    expect(effectiveCalendarHolidays(selected, saudi)).toEqual([]);
    expect(effectiveCalendarHolidays({ ...selected, weekendDays: [] }, [])).toEqual([]);
    expect(selected.manualHolidays).toEqual([manual]);
  });

  it('reviews each affected session date once and distinguishes weekly rest from public holidays', () => {
    const rows = calendarSessionClashes(['2026-09-19', '2026-09-23', '2026-09-23', '2026-09-24'], calendarPreset(countries, 'SA'), saudi);
    expect(rows).toEqual([
      { date: '2026-09-19', reason: 'Saturday: weekly rest day' },
      { date: '2026-09-23', reason: 'Public holiday: Saudi public day' },
    ]);
  });
});
