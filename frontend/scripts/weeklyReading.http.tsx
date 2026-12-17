import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { StudioWeeklyReadingTimer } from '../src/features/studio/lovable/StudioWeeklyReadingTimer';

const origin = process.env.LMS_ISOLATED_TIMING_ORIGIN;
if (!origin || !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw new Error('Use backend/scripts/test_timing_ownership_postgres.py for the isolated HTTP fixture.');
const transport = globalThis.fetch;
let cookie = '';
vi.stubGlobal('fetch', async (input: string | URL | Request, init?: RequestInit) => {
  const url = String(input);
  const response = await transport(new URL(url, origin), { ...init,
    headers: { ...Object.fromEntries(new Headers(init?.headers)), ...(cookie ? { Cookie: cookie } : {}) } });
  const setCookie = response.headers.get('set-cookie');
  if (setCookie) cookie = setCookie.split(';')[0];
  return response;
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('persists the real React page timer over HTTP and reconciles repeated visits in PostgreSQL', async () => {
  localStorage.clear();
  vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  const props = { kind: 'commercial', learnerId: '201', moduleId: 'M1', weekId: 'W1', paused: false, onSaved: vi.fn() };
  const first = render(<StudioWeeklyReadingTimer {...props} />);
  await screen.findByText('Reading of Projects, Control & Value');
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 1300)); });
  act(() => window.dispatchEvent(new Event('pagehide')));
  await waitFor(() => expect(screen.getByRole('timer').textContent).not.toBe('00:00:00'));
  first.unmount();
  const metrics = async () => (await fetch('/_isolated/metrics/')).json();
  const before = await metrics();
  expect(before.seconds).toBeGreaterThanOrEqual(1);
  await new Promise(resolve => setTimeout(resolve, 1100)); // Interrupted time must not count.
  render(<StudioWeeklyReadingTimer {...props} />);
  await screen.findByText('Reading of Projects, Control & Value');
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 1300)); });
  act(() => window.dispatchEvent(new Event('pagehide')));
  await waitFor(async () => expect((await metrics()).seconds).toBeGreaterThan(before.seconds));
  const after = await metrics();
  expect(after.entries).toBe(1);
  expect(after.seconds).toBeLessThanOrEqual(3);
  expect(after.sourceSeconds).toBe(after.seconds);
  expect(after.segmentSeconds).toBe(after.seconds);
  expect(after.canonicalHours).toBeCloseTo(after.seconds / 3600, 4);
  expect(after.weekHours).toBeCloseTo(after.canonicalHours, 4);
  expect(after.monthHours).toBeCloseTo(after.canonicalHours, 4);
  expect(after.curriculumActivities).toBe(0);
  expect(screen.queryByRole('alert')).toBeNull();
});
