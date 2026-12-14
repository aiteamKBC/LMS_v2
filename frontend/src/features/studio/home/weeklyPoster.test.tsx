import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import StudioWeeklyPoster from './StudioWeeklyPoster';
import { assignedReadingWeekCover, assignedWeeklyPoster } from './weeklyPoster';

const mocks = vi.hoisted(() => ({ preview: vi.fn(), account: 501 }));
vi.mock('./posterPreview', () => ({ posterPreview: mocks.preview }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: mocks.account } } }) }));
const poster = { componentId: 'POSTER', title: 'Week poster', url: '/curriculum_api/curriculum/uploads/poster.pdf', version: 'v1' };
beforeEach(() => { mocks.account = 501; mocks.preview.mockReset().mockResolvedValue('data:image/webp;base64,cG9zdGVy'); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Assigned weekly cover', () => {
  it('keeps decorative cover separate from unavailable reading content and activity posters', () => {
    const selected = { activities: [{ id: 'READ', title: 'Reading Material 1', contentAvailable: false,
      studio: { weeklyCover: { ...poster, title: 'Reading Week' } } }] } as unknown as CanonicalSelectedWeek;
    const before = JSON.stringify(selected);
    expect(assignedReadingWeekCover(selected)).toEqual({ ...poster, componentId: 'READ', title: 'Reading Week' });
    expect(assignedWeeklyPoster(selected)).toBeNull();
    expect(JSON.stringify(selected)).toBe(before);
  });
  it('uses only explicit scoped server metadata and never title/type guesses', () => {
    const selected = { activities: [{ id: 'C1', title: 'Weekly poster', type: 'reading', contentAvailable: true }] } as CanonicalSelectedWeek;
    expect(assignedWeeklyPoster(selected)).toBeNull();
    Object.assign(selected.activities[0], { studio: { poster } });
    expect(assignedWeeklyPoster(selected)?.componentId).toBe('C1');
    selected.activities[0].pointNumber = 1;
    expect(assignedWeeklyPoster(selected)).toBeNull();
  });
  it('waits until near the viewport, then displays the actual preview and direct PDF link', async () => {
    type ObserverCallback = ConstructorParameters<typeof IntersectionObserver>[0];
    let intersect: ObserverCallback;
    vi.stubGlobal('IntersectionObserver', class { constructor(callback: ObserverCallback) { intersect = callback; } observe() {} disconnect() {} });
    render(<StudioWeeklyPoster poster={poster} scope="commercial:1:M:W:POSTER" />);
    expect(mocks.preview).not.toHaveBeenCalled();
    intersect!([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
    expect(await screen.findByRole('img')).toHaveAttribute('src', 'data:image/webp;base64,cG9zdGVy');
    expect(mocks.preview).toHaveBeenCalledWith('501:commercial:1:M:W:POSTER', poster.url, 'v1');
    expect(screen.getByRole('link')).toHaveAttribute('href', poster.url);
    expect(screen.getByRole('link')).toHaveAttribute('target', '_blank');
  });
  it('discards another account/document preview and preserves the original PDF on failure', async () => {
    const view = render(<StudioWeeklyPoster poster={poster} scope="commercial:1:M:W:POSTER" />);
    await screen.findByRole('img');
    mocks.account = 502; mocks.preview.mockRejectedValueOnce(new Error('Unavailable'));
    view.rerender(<StudioWeeklyPoster poster={{ ...poster, version: 'v2' }} scope="commercial:2:M:W:POSTER" />);
    expect(screen.queryByRole('img')).toBeNull();
    await waitFor(() => expect(screen.getByText(/Preview unavailable/)).toBeVisible());
    expect(screen.getByRole('link')).toHaveAttribute('href', poster.url);
  });
});
