import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { calendarPreset } from '../deliveryCalendar';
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

describe('Country calendars retained from dev (merge decision)', () => {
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
});
