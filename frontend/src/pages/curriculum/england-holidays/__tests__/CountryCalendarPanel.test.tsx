import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchCountryCalendars, importCountryCalendar, syncCountryCalendars } from '@/lib/curriculumApi';
import { DeliveryCalendarEditor } from '../../shared/entities/DeliveryCalendarEditor';
import { reloadCalendarCountries } from '../../shared/entities/useCalendarCountries';
import { CountryCalendarPanel } from '../CountryCalendarPanel';

vi.mock('@/lib/curriculumApi', () => ({
  fetchCountryCalendars: vi.fn(), importCountryCalendar: vi.fn(), syncCountryCalendars: vi.fn(),
  previewModuleSessionPlan: vi.fn(),
}));

const countries = [{ code: 'GB', label: 'Synthetic kingdom', isSupported: true,
  weekendDays: ['Saturday', 'Sunday'], coverageLabel: 'England' }];
const saved = { country: 'GB', year: 2026, fetchedAt: '', due: false, expired: false, count: 8, message: '' };
const reference = { countries, calendars: [saved] };
const synced = { success: true, calendars: [], england: { status: 'ok' } };

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

describe('saved country calendar Retry', () => {
  beforeEach(async () => {
    vi.mocked(fetchCountryCalendars).mockReset().mockResolvedValue(reference);
    vi.mocked(syncCountryCalendars).mockReset().mockResolvedValue(synced);
    vi.mocked(importCountryCalendar).mockReset();
    await reloadCalendarCountries();
    vi.mocked(fetchCountryCalendars).mockClear();
  });
  afterEach(cleanup);

  it('clears a failed sync message after a successful Retry without syncing or importing again', async () => {
    vi.mocked(syncCountryCalendars).mockRejectedValueOnce(new Error('Original sync failed'));
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Original sync failed');
    vi.mocked(fetchCountryCalendars).mockResolvedValueOnce({ countries, calendars: [{ ...saved, count: 9 }] });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText(/9 public holidays/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(syncCountryCalendars).toHaveBeenCalledTimes(1);
    expect(fetchCountryCalendars).toHaveBeenCalledTimes(1);
    expect(importCountryCalendar).not.toHaveBeenCalled();
    expect(onSynced).not.toHaveBeenCalled();
  });

  it('replaces the obsolete sync error with the current Retry failure and can recover', async () => {
    vi.mocked(syncCountryCalendars).mockRejectedValueOnce(new Error('Obsolete sync failure'));
    render(<CountryCalendarPanel onSynced={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    await screen.findByText('Obsolete sync failure');
    vi.mocked(fetchCountryCalendars).mockRejectedValueOnce(new Error('Country reference is temporarily unavailable'));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Country reference is temporarily unavailable');
    expect(screen.queryByText('Obsolete sync failure')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText(/8 public holidays/);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each(['success', 'failure'] as const)('ignores a late sync %s after a newer successful Retry', async outcome => {
    vi.mocked(fetchCountryCalendars).mockRejectedValueOnce(new Error('Reference needs Retry'));
    await reloadCalendarCountries();
    vi.mocked(fetchCountryCalendars).mockClear();
    const pending = deferred<Awaited<ReturnType<typeof syncCountryCalendars>>>();
    vi.mocked(syncCountryCalendars).mockReturnValueOnce(pending.promise);
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText(/8 public holidays/);
    // Retry does not permit another provider operation while sync is in flight.
    expect(screen.getByRole('button', { name: 'Syncing…' })).toBeDisabled();
    await act(async () => {
      if (outcome === 'success') pending.resolve(synced);
      else pending.reject(new Error('Older sync failure'));
      await pending.promise.catch(() => undefined);
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/Saved calendars updated/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sync saved calendars' })).toBeEnabled();
    expect(fetchCountryCalendars).toHaveBeenCalledTimes(1);
    expect(onSynced).not.toHaveBeenCalled();
  });

  it('keeps a newer Retry failure when an older sync succeeds', async () => {
    vi.mocked(fetchCountryCalendars).mockRejectedValueOnce(new Error('Initial reference failure'));
    await reloadCalendarCountries();
    const pending = deferred<Awaited<ReturnType<typeof syncCountryCalendars>>>();
    vi.mocked(syncCountryCalendars).mockReturnValueOnce(pending.promise);
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    vi.mocked(fetchCountryCalendars).mockRejectedValueOnce(new Error('Current reload failure'));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText('Current reload failure');
    await act(async () => { pending.resolve(synced); await pending.promise; });
    expect(screen.getByRole('alert')).toHaveTextContent('Current reload failure');
    expect(screen.queryByText(/Saved calendars updated/)).not.toBeInTheDocument();
    expect(onSynced).not.toHaveBeenCalled();
  });

  it.each([true, false])('preserves the current synchronization result and callback (success=%s)', async success => {
    vi.mocked(syncCountryCalendars).mockResolvedValueOnce({ ...synced, success });
    const onSynced = vi.fn();
    render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    await waitFor(() => expect(onSynced).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('status')).toHaveTextContent(success ? 'Saved calendars updated.' : 'Some calendars could not be updated.');
    expect(fetchCountryCalendars).toHaveBeenCalledTimes(1);
    expect(importCountryCalendar).not.toHaveBeenCalled();
  });

  it('ignores sync completion after unmount rather than refreshing a different screen', async () => {
    const pending = deferred<Awaited<ReturnType<typeof syncCountryCalendars>>>();
    vi.mocked(syncCountryCalendars).mockReturnValueOnce(pending.promise);
    const onSynced = vi.fn();
    const view = render(<CountryCalendarPanel onSynced={onSynced} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    view.unmount();
    await act(async () => { pending.resolve(synced); await pending.promise; });
    expect(onSynced).not.toHaveBeenCalled();
    expect(fetchCountryCalendars).not.toHaveBeenCalled();
  });

  it('preserves a sibling editor draft and settings during Retry without importing holidays', async () => {
    const onChange = vi.fn();
    const policy = { country: 'GB', weekendDays: [], observePublicHolidays: false,
      manualHolidays: [], excludedHolidayIds: [] };
    vi.mocked(syncCountryCalendars).mockRejectedValueOnce(new Error('Sync unavailable'));
    render(<><CountryCalendarPanel onSynced={vi.fn()} /><DeliveryCalendarEditor
      value={policy} onChange={onChange} legacyHolidays={[]}
      startDate="2026-01-01" endDate="2026-12-31" onHolidaysChange={vi.fn()} onReadyChange={vi.fn()}
    /></>);
    fireEvent.click(screen.getByRole('button', { name: 'Add custom holiday' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Holiday name' }), { target: { value: 'Keep this unfinished draft' } });
    fireEvent.change(screen.getByLabelText('First day off'), { target: { value: '2026-10-15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sync saved calendars' }));
    await screen.findByText('Sync unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByText('Loading saved country calendars...')).not.toBeInTheDocument());
    const editor = within(screen.getByRole('region', { name: 'Delivery calendar' }));
    expect(editor.getByRole('textbox', { name: 'Holiday name' })).toHaveValue('Keep this unfinished draft');
    expect(editor.getByLabelText('First day off')).toHaveValue('2026-10-15');
    expect(editor.getByLabelText('Apply public holidays')).not.toBeChecked();
    expect(editor.getByLabelText('Saturday')).not.toBeChecked();
    expect(onChange).not.toHaveBeenCalled();
    expect(importCountryCalendar).not.toHaveBeenCalled();
    expect(policy).toEqual({ country: 'GB', weekendDays: [], observePublicHolidays: false, manualHolidays: [], excludedHolidayIds: [] });
  });
});
