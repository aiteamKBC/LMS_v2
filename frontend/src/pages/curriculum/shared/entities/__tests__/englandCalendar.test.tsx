import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DeliveryCalendarEditor } from '../DeliveryCalendarEditor';
import { calendarPreset } from '../deliveryCalendar';
import { CountryCalendarPanel } from '../../../england-holidays/CountryCalendarPanel';
import { importCountryCalendar, syncCountryCalendars } from '@/lib/curriculumApi';
import { coachFetch } from '@/lib/coachFetch';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));

afterEach(() => { cleanup(); vi.resetAllMocks(); });

const holidays = [{ id: 'england:2026-04-06', label: 'Easter Monday', startDate: '2026-04-06', endDate: '2026-04-06', source: 'gov.uk' as const }];
const props = () => ({ value: calendarPreset(), onChange: vi.fn(), legacyHolidays: holidays,
  startDate: '2026-01-01', endDate: '2026-12-31', onHolidaysChange: vi.fn(), onReadyChange: vi.fn() });

describe('England-only holiday calendars', () => {
  it('offers only England and preserves its official dates', () => {
    const input = props();
    render(<DeliveryCalendarEditor {...input} />);
    expect(screen.getAllByRole('option').map(option => (option as HTMLOptionElement).value)).toEqual(['GB']);
    expect(screen.getByText(/2026-04-06: Easter Monday/)).toBeInTheDocument();
    expect(input.onHolidaysChange).toHaveBeenCalledWith(holidays);
    expect(input.onReadyChange).toHaveBeenCalledWith(true);
    expect(coachFetch).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Add custom holiday/ })).not.toBeInTheDocument();
  });

  it('discards manual holidays from both the legacy calendar and saved policies', () => {
    const manual = { id: '1077', label: 'Fanar Eid Aladha', startDate: '2026-05-14', endDate: '2026-06-07', source: 'authored' as const };
    const input = { ...props(), legacyHolidays: [...holidays, manual], value: { ...calendarPreset(), manualHolidays: [manual] } };
    render(<DeliveryCalendarEditor {...input} />);
    expect(screen.queryByText(/Fanar/)).not.toBeInTheDocument();
    expect(input.onHolidaysChange).toHaveBeenCalledWith(holidays);
  });

  it('blocks a legacy foreign policy and allows explicitly choosing England', () => {
    const input = { ...props(), value: { ...calendarPreset(), country: 'EG' } };
    render(<DeliveryCalendarEditor {...input} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Only England is supported');
    expect(input.onReadyChange).toHaveBeenCalledWith(false);
    expect(coachFetch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'GB' } });
    expect(input.onChange).toHaveBeenCalledWith(expect.objectContaining({ country: 'GB' }));
  });

  it('rejects a foreign import before making a request', async () => {
    await expect(importCountryCalendar('EG', '2026-01-01', '2026-12-31')).rejects.toThrow('Only England');
    expect(coachFetch).not.toHaveBeenCalled();
  });

  it('syncs only England without reading or refreshing foreign caches', async () => {
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ england: { status: 'ok' } }), { status: 200 }));
    expect(await syncCountryCalendars()).toEqual({ success: true, england: { status: 'ok' }, calendars: [] });
    expect(coachFetch).toHaveBeenCalledTimes(1);
    const [url, options] = vi.mocked(coachFetch).mock.calls[0];
    expect(String(url)).toContain('/country-calendars/sync/');
    expect(JSON.parse(options?.body as string)).toEqual({ country: 'GB' });
  });

  it('shows the England sync result and refreshes the holiday list', async () => {
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ england: { status: 'ok' } }), { status: 200 }));
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync England holidays' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Official England holidays updated'));
    expect(onSynced).toHaveBeenCalledOnce();
  });
});
