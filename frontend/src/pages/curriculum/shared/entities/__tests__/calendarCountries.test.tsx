import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchCountryCalendars, importCountryCalendar } from '@/lib/curriculumApi';
import { reloadCalendarCountries, useCalendarCountries } from '../useCalendarCountries';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { calendarPreset } from '../deliveryCalendar';

vi.mock('@/lib/curriculumApi', () => ({ fetchCountryCalendars: vi.fn(), importCountryCalendar: vi.fn() }));
const countries = [
  { code: 'GB', label: 'Synthetic kingdom', isSupported: true, weekendDays: ['Sunday'], coverageLabel: 'England' },
  { code: 'SA', label: 'Synthetic country', isSupported: true, weekendDays: ['Friday'], coverageLabel: '' },
  { code: 'ZZ', label: 'Unsupported country', isSupported: false, weekendDays: [], coverageLabel: '' },
];
function Probe() {
  const ref = useCalendarCountries();
  return <div>{ref.loading ? 'Loading' : ref.error || ref.countries.map(item => item.label).join(',')}</div>;
}
const props = () => ({ value: null, onChange: vi.fn(), legacyHolidays: [], startDate: '', endDate: '',
  onHolidaysChange: vi.fn(), onReadyChange: vi.fn() });

describe('authoritative shared calendar reference', () => {
  beforeEach(async () => {
    vi.mocked(fetchCountryCalendars).mockReset().mockResolvedValue({ countries, calendars: [] });
    vi.mocked(importCountryCalendar).mockReset();
    await reloadCalendarCountries();
  });
  afterEach(cleanup);

  it('uses server names and weekends, with coverage separate', () => {
    render(<DeliveryCalendarEditor {...props()} />);
    expect(screen.getByRole('option', { name: 'Synthetic kingdom' })).toBeInTheDocument();
    expect(screen.getByText('Public holiday coverage: England.')).toBeInTheDocument();
    expect(screen.getByLabelText('Sunday')).toBeChecked();
    expect(screen.getByLabelText('Saturday')).not.toBeChecked();
    expect(screen.queryByRole('option', { name: 'Unsupported country' })).not.toBeInTheDocument();
  });

  it('deduplicates concurrent refresh and mounted consumers', async () => {
    let resolve!: (value: Awaited<ReturnType<typeof fetchCountryCalendars>>) => void;
    vi.mocked(fetchCountryCalendars).mockClear().mockReturnValueOnce(new Promise(done => { resolve = done; }));
    const first = reloadCalendarCountries();
    const second = reloadCalendarCountries();
    render(<><Probe /><Probe /></>);
    expect(screen.getAllByText('Loading')).toHaveLength(2);
    expect(first).toBe(second);
    await act(async () => { resolve({ countries, calendars: [] }); await first; });
    expect(fetchCountryCalendars).toHaveBeenCalledTimes(1);
  });

  it('blocks loading without publishing an empty calendar or changing a selection', async () => {
    let resolve!: (value: Awaited<ReturnType<typeof fetchCountryCalendars>>) => void;
    vi.mocked(fetchCountryCalendars).mockReturnValueOnce(new Promise(done => { resolve = done; }));
    const pending = reloadCalendarCountries();
    const handlers = props();
    render(<DeliveryCalendarEditor {...handlers} />);
    expect(handlers.onReadyChange).toHaveBeenLastCalledWith(false);
    expect(handlers.onHolidaysChange).not.toHaveBeenCalled();
    expect(handlers.onChange).not.toHaveBeenCalled();
    await act(async () => { resolve({ countries, calendars: [] }); await pending; });
    await waitFor(() => expect(handlers.onReadyChange).toHaveBeenLastCalledWith(true));
  });

  it.each([{value: []}, {value: undefined}])('rejects empty or absent reference instead of substituting GB ($value)', async ({value}) => {
    vi.mocked(fetchCountryCalendars).mockResolvedValueOnce({ countries: value, calendars: [] } as Awaited<ReturnType<typeof fetchCountryCalendars>>);
    await reloadCalendarCountries();
    const handlers = props();
    render(<DeliveryCalendarEditor {...handlers} />);
    expect(screen.getByRole('alert')).toHaveTextContent('reference is unavailable');
    expect(handlers.onReadyChange).toHaveBeenLastCalledWith(false);
    expect(handlers.onHolidaysChange).not.toHaveBeenCalled();
    expect(handlers.onChange).not.toHaveBeenCalled();
  });

  it('shows API errors and retries without changing stored values', async () => {
    vi.mocked(fetchCountryCalendars).mockRejectedValueOnce(new Error('Reference unavailable'));
    await reloadCalendarCountries();
    const handlers = props();
    render(<DeliveryCalendarEditor {...handlers} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Reference unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry country reference' }));
    await screen.findByLabelText('Country');
    expect(handlers.onChange).not.toHaveBeenCalled();
  });

  it.each(['XY', 'ZZ'])('preserves invalid stored country %s and blocks calculation', country => {
    const value = { ...calendarPreset(countries), country };
    const handlers = props();
    render(<DeliveryCalendarEditor {...handlers} value={value} />);
    expect(screen.getByRole('alert')).toHaveTextContent(country);
    expect(handlers.onReadyChange).toHaveBeenLastCalledWith(false);
    expect(handlers.onChange).not.toHaveBeenCalled();
    expect(importCountryCalendar).not.toHaveBeenCalled();
    expect(value.country).toBe(country);
  });

  it('preserves explicit false and empty weekends on load and reference refresh', async () => {
    const value = { ...calendarPreset(countries, 'SA'), observePublicHolidays: false, weekendDays: [] };
    const handlers = props();
    render(<DeliveryCalendarEditor {...handlers} value={value} />);
    await act(reloadCalendarCountries);
    expect(screen.getByLabelText('Country')).toHaveValue('SA');
    expect(screen.getByLabelText('Friday')).not.toBeChecked();
    expect(screen.getByLabelText('Apply public holidays')).not.toBeChecked();
    expect(handlers.onChange).not.toHaveBeenCalled();
    expect(importCountryCalendar).not.toHaveBeenCalled();
    expect(value.weekendDays).toEqual([]);
  });

  it('rejects unknown preset selection without a fallback', () => {
    expect(() => calendarPreset(countries, 'XY')).toThrow('supported');
    expect(() => calendarPreset([], 'GB')).toThrow('supported');
  });
});
