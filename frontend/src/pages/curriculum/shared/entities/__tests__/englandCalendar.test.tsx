import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { calendarPreset, effectiveCalendarHolidays } from '../deliveryCalendar';
import { CountryCalendarPanel } from '../../../england-holidays/CountryCalendarPanel';
import { importCountryCalendar, syncCountryCalendars } from '@/lib/curriculumApi';
import { coachFetch } from '@/lib/coachFetch';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));

const countries = [{ code: 'GB', label: 'England', coverageLabel: 'England and Wales', weekendDays: ['Saturday', 'Sunday'], isSupported: true }, { code: 'EG', label: 'Egypt', coverageLabel: 'National holidays', weekendDays: ['Friday', 'Saturday'], isSupported: true }];
vi.mock('../useCalendarCountries', () => ({ useCalendarCountries: () => ({ countries, calendars: [], loading: false, error: '', reload: vi.fn() }) }));

beforeEach(() => vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ countries, calendars: [{ country: 'EG', year: 2026 }] })))));
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); });

const holidays = [{ id: 'england:2026-04-06', label: 'Easter Monday', startDate: '2026-04-06', endDate: '2026-04-06', source: 'gov.uk' as const }];
const props = () => ({ value: calendarPreset(countries), onChange: vi.fn(), legacyHolidays: holidays,
  startDate: '2026-01-01', endDate: '2026-12-31', onHolidaysChange: vi.fn(), onReadyChange: vi.fn() });
const egypt = { id: 'calendarific:eg', label: 'Synthetic Egypt holiday', startDate: '2026-04-13', endDate: '2026-04-13', source: 'calendarific' as const, country: 'EG' };
const status = { country: 'EG', year: 2026, count: 1, fetchedAt: '2026-12-02T00:00:00Z', due: false, expired: false, message: '' };
const reply = (data: unknown, code = 200) => new Response(JSON.stringify(data), { status: code });

describe('Country calendars retained from dev (merge decision)', () => {
  it('shows only holidays overlapping the cohort period, retaining hidden exclusions and the full calendar', () => {
    const previous = { ...holidays[0], id: 'old', label: 'Older holiday', startDate: '2019-01-01', endDate: '2019-01-01' };
    const boundary = { ...holidays[0], id: 'boundary', label: 'Across New Year', startDate: '2025-12-31', endDate: '2026-01-01' };
    const last = { ...holidays[0], id: 'last', label: 'Last day', startDate: '2026-12-31', endDate: '2026-12-31' };
    const future = { ...holidays[0], id: 'future', label: 'Next year', startDate: '2027-01-01', endDate: '2027-01-01' };
    const input = { ...props(), legacyHolidays: [previous, boundary, ...holidays, last, future],
      value: { ...calendarPreset(countries), excludedHolidayIds: ['old'] } };
    const { rerender } = render(<DeliveryCalendarEditor {...input} />);
    expect(screen.queryByText(/Older holiday|Next year/)).not.toBeInTheDocument();
    expect(screen.getByText(/Across New Year/)).toBeInTheDocument();
    expect(screen.getByText(/Last day/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox', { name: /Easter Monday/ }));
    expect(input.onChange).toHaveBeenCalledWith({ ...input.value, excludedHolidayIds: ['old', holidays[0].id] });
    expect(input.onHolidaysChange).toHaveBeenCalledWith([boundary, ...holidays, last, future]);
    rerender(<DeliveryCalendarEditor {...input} startDate="2019-01-01" endDate="2019-01-01" />);
    expect(screen.getByRole('checkbox', { name: /Older holiday/ })).not.toBeChecked();
    expect(screen.queryByText(/Easter Monday/)).not.toBeInTheDocument();
    rerender(<DeliveryCalendarEditor {...input} startDate="" endDate="" />);
    expect(screen.queryByText(/Older holiday|Easter Monday/)).not.toBeInTheDocument();
    rerender(<DeliveryCalendarEditor {...input} module />);
    expect(screen.getByRole('checkbox', { name: /Older holiday/ })).not.toBeChecked();
    expect(screen.getByText(/Next year/)).toBeInTheDocument();
  });

  it('ignores historical manual closures without altering the saved values', () => {
    const manual = { id: 'manual:one', label: 'Historical closure', startDate: '2026-04-07', endDate: '2026-04-07', source: 'authored' as const };
    const policy = { ...calendarPreset(countries), manualHolidays: [manual] };
    expect(effectiveCalendarHolidays(policy, [...holidays, manual, egypt])).toEqual(holidays);
    expect(effectiveCalendarHolidays({ ...policy, observePublicHolidays: false }, [...holidays, manual])).toEqual([]);
    expect(policy.manualHolidays).toEqual([manual]);
    render(<DeliveryCalendarEditor {...props()} value={policy} />);
    expect(screen.queryByRole('button', { name: 'Add custom holiday' })).not.toBeInTheDocument();
    expect(screen.getByText(/Only official public holidays affect delivery dates/)).toBeVisible();
  });
  it('offers supported countries while keeping England official dates', () => {
    const input = props();
    render(<DeliveryCalendarEditor {...input} />);
    expect(screen.getAllByRole('option').map(option => (option as HTMLOptionElement).value)).toEqual(['GB', 'EG']);
    expect(screen.getByText(/2026-04-06: Easter Monday/)).toBeInTheDocument();
    expect(input.onHolidaysChange).toHaveBeenCalledWith(holidays);
    expect(input.onReadyChange).toHaveBeenCalledWith(true);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'EG' } });
    expect(input.onChange).toHaveBeenCalledWith(expect.objectContaining({ country: 'EG', weekendDays: ['Friday', 'Saturday'] }));
  });

  it('blocks an unsupported saved country without silently replacing it with England', () => {
    const input = { ...props(), value: { ...calendarPreset(countries), country: 'ZZ' } };
    render(<DeliveryCalendarEditor {...input} />);
    expect(screen.getByRole('alert')).toHaveTextContent('unavailable');
    expect(input.onReadyChange).toHaveBeenCalledWith(false);
    expect(input.onChange).not.toHaveBeenCalled();
  });

  it('imports a supported foreign calendar through the existing API', async () => {
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ holidays: [] }), { status: 200 }));
    await expect(importCountryCalendar('EG', '2026-01-01', '2026-12-31')).resolves.toEqual({ holidays: [] });
    expect(coachFetch).toHaveBeenCalledOnce();
    const [, options] = vi.mocked(coachFetch).mock.calls[0];
    expect(JSON.parse(options?.body as string).country).toBe('EG');
  });

  it('loads the inherited cohort country without mixing England dates into it', async () => {
    vi.mocked(coachFetch).mockResolvedValue(reply({ holidays: [egypt] }));
    const input = { ...props(), value: null, module: true, inheritedPolicy: calendarPreset(countries, 'EG') };
    render(<DeliveryCalendarEditor {...input} />);
    expect(input.onReadyChange).toHaveBeenLastCalledWith(false);
    await waitFor(() => expect(input.onReadyChange).toHaveBeenLastCalledWith(true));
    expect(input.onHolidaysChange).toHaveBeenLastCalledWith([egypt]);
    expect(JSON.parse(vi.mocked(coachFetch).mock.calls[0][1]?.body as string)).toMatchObject({ country: 'EG' });
    expect(screen.getByText(/Using the cohort calendar: Egypt/)).toBeInTheDocument();
  });

  it('imports multi-year periods in bounded requests and filters dates', async () => {
    const next = { ...egypt, id: 'calendarific:eg27', startDate: '2027-01-07', endDate: '2027-01-07' };
    vi.mocked(coachFetch).mockResolvedValueOnce(reply({ holidays: [egypt] })).mockResolvedValueOnce(reply({ holidays: [next] }));
    expect(await importCountryCalendar('EG', '2026-12-01', '2027-01-31')).toEqual({ holidays: [next] });
    expect(vi.mocked(coachFetch).mock.calls.map(([, options]) => JSON.parse(options?.body as string)))
      .toEqual([{ country: 'EG', startDate: '2026-01-01', endDate: '2026-12-31' }, { country: 'EG', startDate: '2027-01-01', endDate: '2027-12-31' }]);
  });

  it('syncs England and only the saved foreign calendars', async () => {
    vi.mocked(coachFetch)
      .mockResolvedValueOnce(new Response(JSON.stringify({ england: { status: 'ok' } })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ calendar: { country: 'EG', year: 2026, status: 'ok' } })));
    expect(await syncCountryCalendars()).toEqual({ success: true, england: { status: 'ok' }, calendars: [{ country: 'EG', year: 2026, status: 'ok' }] });
    expect(coachFetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(vi.mocked(coachFetch).mock.calls[1][1]?.body as string)).toEqual({ country: 'EG', year: 2026 });
  });

  it('reports partial sync failure without claiming success', async () => {
    vi.mocked(coachFetch)
      .mockResolvedValueOnce(new Response(JSON.stringify({ england: { status: 'ok' } })))
      .mockRejectedValueOnce(new Error('Synthetic provider unavailable'));
    const result = await syncCountryCalendars();
    expect(result.success).toBe(false);
    expect(result.calendars[0]).toMatchObject({ country: 'EG', status: 'error' });
  });

  it('shows the saved-calendar sync result and refreshes the list', async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(JSON.stringify({ countries, calendars: [] })));
    vi.mocked(coachFetch)
      .mockResolvedValueOnce(new Response(JSON.stringify({ england: { status: 'ok' } })));
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Saved calendars updated'));
    expect(onSynced).toHaveBeenCalledOnce();
  });

  it('blocks readiness on provider failure and allows a retry', async () => {
    vi.mocked(coachFetch).mockResolvedValueOnce(reply({ error: 'Provider unavailable' }, 503)).mockResolvedValueOnce(reply({ holidays: [egypt] }));
    const input = { ...props(), value: calendarPreset(countries, 'EG') };
    render(<DeliveryCalendarEditor {...input} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Provider unavailable');
    expect(input.onReadyChange).toHaveBeenLastCalledWith(false);
    expect(input.onHolidaysChange).not.toHaveBeenCalledWith(holidays);
    fireEvent.click(screen.getByRole('button', { name: 'Retry country calendar' }));
    await waitFor(() => expect(input.onReadyChange).toHaveBeenLastCalledWith(true));
    expect(input.onHolidaysChange).toHaveBeenLastCalledWith([egypt]);
  });

  it('ignores a late country response after switching back to England', async () => {
    let finish!: (value: Response) => void;
    vi.mocked(coachFetch).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const input = props();
    const { rerender } = render(<DeliveryCalendarEditor {...input} value={calendarPreset(countries, 'EG')} />);
    rerender(<DeliveryCalendarEditor {...input} />);
    await act(async () => { finish(reply({ holidays: [egypt] })); });
    expect(input.onHolidaysChange).toHaveBeenLastCalledWith(holidays);
    expect(input.onReadyChange).toHaveBeenLastCalledWith(true);
  });

  it('allows public holidays to be disabled without fetching a foreign calendar', () => {
    const input = { ...props(), value: { ...calendarPreset(countries, 'EG'), observePublicHolidays: false } };
    render(<DeliveryCalendarEditor {...input} />);
    expect(coachFetch).not.toHaveBeenCalled();
    expect(input.onReadyChange).toHaveBeenLastCalledWith(true);
    expect(input.onHolidaysChange).toHaveBeenLastCalledWith([]);
  });

  it('filters country boundaries and exclusions without changing the input', () => {
    const rows = [...holidays, egypt, { ...egypt, id: 'calendarific:sa', country: 'SA' }];
    expect(effectiveCalendarHolidays(calendarPreset(countries, 'EG'), rows)).toEqual([egypt]);
    expect(effectiveCalendarHolidays({ ...calendarPreset(countries, 'EG'), excludedHolidayIds: [egypt.id] }, rows)).toEqual([]);
    expect(rows).toHaveLength(3);
  });
});
