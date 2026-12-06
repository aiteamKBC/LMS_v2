import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  exportMonthlyEmailDeliveries, fetchMonthlyEmailDeliveries, fetchMonthlyEmailOverview, queryString,
} from './monthlyLearnerEmails';

afterEach(() => vi.unstubAllGlobals());

describe('monthlyLearnerEmails client', () => {
  it('drops empty parameters from the query string', () => {
    expect(queryString({ month: '2026-12', status: '', q: undefined, page: 2 })).toBe('?month=2026-12&page=2');
    expect(queryString({})).toBe('');
  });

  it('sends the session cookie and CSRF header to the admin endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ months: [] }), { status: 200, headers: { 'content-type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    await fetchMonthlyEmailOverview({ month: '2026-12' });
    expect(fetchMock).toHaveBeenCalledWith('/login_api/admin/monthly-learner-emails/overview/?month=2026-12', expect.objectContaining({
      credentials: 'include', headers: { 'X-Requested-With': 'XMLHttpRequest' },
    }));
  });

  it('surfaces the server error message instead of fabricating data', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: 'You do not have permission to perform this action.' }), { status: 403 })));
    await expect(fetchMonthlyEmailDeliveries()).rejects.toThrow('You do not have permission');
  });

  it('exports with every filter but without paging', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('a,b\n', {
      status: 200, headers: { 'content-type': 'text/csv', 'content-disposition': 'attachment; filename="x.csv"' },
    }));
    vi.stubGlobal('fetch', fetchMock);
    const createObjectURL = vi.fn(() => 'blob:x');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    await exportMonthlyEmailDeliveries({ month: '2026-12', status: 'sent', page: 4, pageSize: 25, sort: 'sentAt', dir: 'desc' });
    expect(fetchMock.mock.calls[0][0]).toBe('/login_api/admin/monthly-learner-emails/deliveries/export/?month=2026-12&status=sent&sort=sentAt&dir=desc');
    expect(createObjectURL).toHaveBeenCalledTimes(1);
  });
});
