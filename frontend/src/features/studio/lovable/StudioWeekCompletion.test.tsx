import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { StudioWeekCompletion } from './StudioWeekCompletion';
import { completedWeekPresentation, localCompletionPreview } from './completionPreview';

const state = vi.hoisted(() => ({ role: 'learner', kind: 'commercial', eligible: false, issued: false, denied: false, issueError: '', pdf: vi.fn(), save: vi.fn() }));
vi.mock('./context', () => ({ useReferenceStudio: () => ({ identity: { kind: state.kind, id: '42' } }) }));
vi.mock('./useVisibleResource', () => ({ useVisibleResource: () => ({ ref: { current: null }, visible: true }) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: state.role, id: 9, subjectId: 42, learnerType: state.kind } } }) }));
vi.mock('html-to-image', () => ({ toPng: state.pdf }));
vi.mock('jspdf', () => ({ jsPDF: function () { return { addImage: vi.fn(), save: state.save }; } }));
const week: CanonicalWeek = { id: 'slot:M1:1', moduleId: 'M1', weekId: 'W1', slotNumber: 1, weekNumber: 1, kind: 'live-session', title: 'Risk controls', startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 10, completedActivities: 0, totalActivities: 2, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] };
const template = { id: 2, version: 3, title: 'Published award template', bodyText: 'has completed the required learning for', layoutConfig: { showQr: true, showCertificateNumber: true, decorationStyle: 'classic' } };
const certificate = { id: 1, certificateNumber: 'SYNTHETIC', verificationToken: 'synthetic-token', issuedAt: '2026-12-01', progressPercent: 100, snapshot: { certificateTitle: template.title, learner: { name: 'Fixture Learner' }, moduleTitle: week.title, layoutConfig: template.layoutConfig } };
const requests: { path: string; method: string }[] = [];
beforeEach(() => {
  clearAllCachedResources(); vi.clearAllMocks(); state.role = 'learner'; state.kind = 'commercial'; state.eligible = false; state.issued = false; state.denied = false; state.issueError = ''; requests.length = 0;
  state.pdf.mockResolvedValue('data:image/png;base64,fixture');
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost'), method = init?.method ?? 'GET'; requests.push({ path: url.pathname, method });
    const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
    if (state.denied) return json({ error: 'Forbidden' }, 403);
    if (url.pathname.endsWith('/template/')) return json({ configured: true, template, csrfToken: 'synthetic-csrf' });
    if (url.pathname.includes('/verify/')) return json({ valid: true, certificate });
    if (url.pathname.endsWith('/issue/')) {
      expect(init?.headers).toMatchObject({ 'X-CSRFToken': 'synthetic-csrf' });
      if (state.issueError) return json({ error: state.issueError }, 409);
      state.issued = true;
    }
    return json({ configured: true, template, certificate: state.issued ? certificate : null, eligibility: { eligible: state.eligible, progressPercent: 100, trackableDone: 2, trackableTotal: 2, missing: [] } });
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });
const view = (preview = false) => render(<MemoryRouter><StudioWeekCompletion week={week} nextWeek={{ ...week, id: 'slot:M1:2', weekId: 'W2', weekNumber: 2, slotNumber: 2 }} developmentPreview={preview} /></MemoryRouter>);

it('ignores a forged preview flag in production or on a non-local host', () => {
  vi.stubEnv('DEV', false); expect(localCompletionPreview('?previewCompletedWeek=1', 'localhost')).toBe(false);
  vi.stubEnv('DEV', true); expect(localCompletionPreview('?previewCompletedWeek=1', 'dev-lms.example.test')).toBe(false);
  expect(localCompletionPreview('?previewCompletedWeek=1', 'localhost')).toBe(true);
  expect(localCompletionPreview('', 'localhost')).toBe(false);
});
it('creates only detached presentation statuses without changing hours or original progress', () => {
  const activity = { id: 'A', status: 'not-started', expectedHours: 1, actualHours: 0 };
  const selected = { activities: [activity], summary: { otjhHours: 0 } } as unknown as CanonicalSelectedWeek;
  const sample = completedWeekPresentation(selected);
  expect(sample.activities[0].status).toBe('completed'); expect(activity.status).toBe('not-started');
  expect(sample.activities[0].actualHours).toBe(0); expect(sample.summary).toBe(selected.summary);
});
it.each(['commercial', 'apprenticeship'])('shows the request before checking and explains an incomplete week without issuing (%s)', async kind => {
  state.kind = kind;
  view();
  const request = screen.getByRole('button', { name: 'Request Certificate' });
  expect(request).toBeVisible(); expect(requests).toEqual([]);
  fireEvent.click(request);
  expect(await screen.findByRole('alert')).toHaveTextContent("You haven't completed this week yet. Complete all required Learning Point activities before requesting your certificate.");
  expect(screen.getByRole('button', { name: 'Request Certificate' })).toBeEnabled();
  expect(screen.queryByRole('region', { name: 'Week complete' })).toBeNull();
  expect(requests).toEqual([{ path: `/learner_api/certificates/${kind}/42/modules/week%3AM1%3AW1/`, method: 'GET' }]);
});
it.each(['commercial', 'apprenticeship'])('checks then issues and displays the official certificate in one click for an eligible owner (%s)', async kind => {
  state.kind = kind; state.eligible = true; view();
  const request = await screen.findByRole('button', { name: 'Request Certificate' });
  expect(requests).toEqual([]); fireEvent.click(request);
  fireEvent.click(await screen.findByRole('button', { name: 'View Certificate' }));
  const modal = await screen.findByRole('dialog', { name: 'Weekly certificate' });
  expect(within(modal).getByRole('heading', { name: template.title })).toBeVisible();
  expect(within(modal).getByRole('img', { name: 'Certificate of Completion: Fixture Learner, Risk controls' })).toBeVisible();
  expect(modal.querySelector('[data-studio-weekly-certificate]')).toHaveTextContent('SYNTHETIC');
  fireEvent.click(within(modal).getByRole('button', { name: 'Download Certificate' }));
  await waitFor(() => expect(state.save).toHaveBeenCalledWith('SYNTHETIC.pdf'));
  expect(requests.slice(0, 3)).toEqual([
    { path: `/learner_api/certificates/${kind}/42/modules/week%3AM1%3AW1/`, method: 'GET' },
    { path: `/learner_api/certificates/${kind}/42/template/`, method: 'GET' },
    { path: `/learner_api/certificates/${kind}/42/modules/week%3AM1%3AW1/issue/`, method: 'POST' },
  ]);
  expect(requests.filter(r => r.method === 'POST')).toHaveLength(1);
  expect(screen.getByRole('link', { name: 'Continue to Next Week' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2');
});

it('rechecks after an incomplete result instead of reusing stale eligibility', async () => {
  view(); fireEvent.click(screen.getByRole('button', { name: 'Request Certificate' }));
  await screen.findByRole('alert');
  state.eligible = true;
  fireEvent.click(screen.getByRole('button', { name: 'Request Certificate' }));
  expect(await screen.findByRole('button', { name: 'View Certificate' })).toBeVisible();
  expect(requests.filter(r => r.path.endsWith('/modules/week%3AM1%3AW1/'))).toHaveLength(2);
  expect(requests.filter(r => r.method === 'POST')).toHaveLength(1);
});

it('reuses an existing certificate after checking without posting another issuance', async () => {
  state.eligible = true; state.issued = true; view();
  fireEvent.click(screen.getByRole('button', { name: 'Request Certificate' }));
  expect(await screen.findByRole('button', { name: 'View Certificate' })).toBeVisible();
  expect(requests.every(r => r.method === 'GET')).toBe(true);
});

it('keeps a failed check retryable without reporting the learner as incomplete', async () => {
  state.denied = true; view();
  fireEvent.click(screen.getByRole('button', { name: 'Request Certificate' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Forbidden');
  expect(screen.getByRole('alert')).not.toHaveTextContent("haven't completed");
  expect(screen.getByRole('button', { name: 'Request Certificate' })).toBeEnabled();
  expect(requests.every(r => r.method === 'GET')).toBe(true);
});

it.each(['Learner is not eligible for this module certificate yet.', 'Certificate service unavailable'])('preserves server-side issuance refusal without showing a certificate (%s)', async message => {
  state.eligible = true; state.issueError = message; view();
  fireEvent.click(screen.getByRole('button', { name: 'Request Certificate' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(message.startsWith('Learner is not eligible') ? "You haven't completed this week yet." : message);
  expect(screen.queryByRole('button', { name: 'View Certificate' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Request Certificate' })).toBeEnabled();
});

it('prevents duplicate clicks and does not issue after leaving during a check', async () => {
  let resolveCheck!: (value: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { resolveCheck = resolve; }));
  const page = view();
  const request = screen.getByRole('button', { name: 'Request Certificate' });
  fireEvent.click(request); fireEvent.click(request);
  expect(screen.getByRole('button', { name: 'Checking completion…' })).toBeDisabled();
  expect(fetch).toHaveBeenCalledTimes(1);
  page.unmount();
  await act(async () => { resolveCheck(new Response(JSON.stringify({ configured: true, template, eligibility: { eligible: true } }), { status: 200 })); });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(requests.filter(r => r.method === 'POST')).toEqual([]);
});
it('does not offer issuance for staff or expose a certificate after an authorization failure', async () => {
  state.role = 'staff'; state.eligible = true; const rendered = view();
  await screen.findByText('Only the learner can request this certificate.'); expect(screen.queryByRole('button', { name: 'Request Certificate' })).toBeNull();
  rendered.unmount(); clearAllCachedResources(); state.denied = true; view();
  expect(await screen.findByRole('alert')).toHaveTextContent('Forbidden'); expect(screen.queryByRole('button', { name: 'View Certificate' })).toBeNull();
});
it('samples the approved reference without API calls, issuance, verification identifiers or real hours', async () => {
  view(true); fireEvent.click(await screen.findByRole('button', { name: 'View Certificate' }));
  const modal = screen.getByRole('dialog', { name: 'Sample weekly certificate' });
  expect(within(modal).getByText('SAMPLE — NOT VALID')).toBeVisible();
  expect(modal.querySelector('[data-certificate-qr]')).toBeNull();
  expect(within(modal).queryByText('Certificate Number')).toBeNull();
  fireEvent.click(within(modal).getByRole('button', { name: 'Download Certificate' }));
  await waitFor(() => expect(state.save).toHaveBeenCalledWith('SAMPLE-weekly-certificate-NOT-VALID.pdf'));
  expect(state.pdf.mock.calls[0][0].querySelector('[data-certificate-watermark]')).toHaveTextContent('SAMPLE — NOT VALID');
  expect(requests).toEqual([]);
  fireEvent.keyDown(document, { key: 'Escape' }); expect(modal).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close Sample weekly certificate' })); expect(screen.queryByRole('dialog')).toBeNull();
});
