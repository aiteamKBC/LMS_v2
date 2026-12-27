import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllGlobals());

describe('Quality ticket transport', () => {
  it('sends either the lecture speaker key or the original staff ID with the review revision and CSRF', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ csrfToken: 'synthetic-token' }) });
    vi.stubGlobal('fetch', fetch);
    const { feedbackApi } = await import('./feedback');
    for (const choice of [17, { speakerKey: 'synthetic-key' }]) {
      await feedbackApi.confirmLecturer(5, 3, choice);
      const expected = typeof choice === 'number' ? { staffId: choice } : choice;
      expect(fetch).toHaveBeenLastCalledWith('/engagement_api/feedback/lecture-reviews/', expect.objectContaining({
        method: 'POST', credentials: 'include', body: JSON.stringify({ deliveryId: 5, revision: 3, ...expected }),
        headers: expect.objectContaining({ 'X-CSRFToken': 'synthetic-token' }),
      }));
    }
  });

  it('batches only the selected responses, including an empty report', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ tickets: {} }) });
    vi.stubGlobal('fetch', fetch);
    const { feedbackApi } = await import('./feedback');
    await feedbackApi.qualityTickets([]);
    expect(fetch).not.toHaveBeenCalled();
    await feedbackApi.qualityTickets(Array.from({ length: 201 }, (_, index) => index + 1));
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[0][0]).toBe('/engagement_api/feedback/quality-tickets/?responses=' + Array.from({ length: 200 }, (_, i) => i + 1).join(','));
    expect(fetch.mock.calls[1][0]).toBe('/engagement_api/feedback/quality-tickets/?responses=201');
  });

  it('uses session credentials and CSRF for ticket mutations', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ csrfToken: 'synthetic-token' }) })
      .mockResolvedValue({ ok: true, json: async () => ({ ticket: { id: 'synthetic-ticket' } }) });
    vi.stubGlobal('fetch', fetch);
    const { feedbackApi } = await import('./feedback');
    const payload = { action: 'note' as const, body: 'Synthetic note', requestId: 'synthetic-request', expectedVersion: 'a'.repeat(64) };
    await feedbackApi.updateQualityTicket(12, payload);
    expect(fetch).toHaveBeenLastCalledWith('/engagement_api/feedback/quality-tickets/12/', expect.objectContaining({
      method: 'POST', credentials: 'include', body: JSON.stringify(payload),
      headers: expect.objectContaining({ 'X-CSRFToken': 'synthetic-token' }),
    }));
  });

  it('keeps real ticket records and missing automation setup distinct across batches', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ tickets: { '1': { id: 'ticket-1', status: 'Closed' } }, automationReady: false }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ tickets: { '201': { id: 'ticket-201', status: 'Open' } }, automationReady: true }) });
    vi.stubGlobal('fetch', fetch);
    const { feedbackApi } = await import('./feedback');
    const result = await feedbackApi.qualityTickets(Array.from({ length: 201 }, (_, index) => index + 1));
    expect(result.automationReady).toBe(false);
    expect(result.tickets['1'].status).toBe('Closed');
    expect(result.tickets['201'].status).toBe('Open');
  });

  it('reports unavailable ticket states without returning an empty successful mapping', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 503, json: async () => ({ error: 'Synthetic unavailable store' }) }));
    const { feedbackApi } = await import('./feedback');
    await expect(feedbackApi.qualityTickets([12])).rejects.toThrow('Synthetic unavailable store');
  });
});
