import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { StudioCertificates } from './StudioCertificates';

const pdf = vi.hoisted(() => ({ toPng: vi.fn(), save: vi.fn(), addImage: vi.fn() }));
vi.mock('html-to-image', () => ({ toPng: pdf.toPng }));
vi.mock('jspdf', () => ({ jsPDF: function () { return { save: pdf.save, addImage: pdf.addImage }; } }));
const calls: Array<{ path: string; method: string }> = [];
const cert = { id: 1, certificateNumber: 'SYNTHETIC-11', templateVersion: 2, progressPercent: 80, issuedAt: '2026-12-01T12:00:00Z', verificationToken: 'verified-token', snapshot: { certificateTitle: 'Certificate of Achievement', moduleTitle: 'Social Media', learner: { name: 'Synthetic Learner' }, layoutConfig: { showQr: true, decorationStyle: 'none' } } };
let issued = true, eligible = false, denied = false, failIssue = false;
beforeEach(() => {
  clearAllCachedResources(); calls.length = 0; issued = true; eligible = false; denied = false; failIssue = false;
  pdf.toPng.mockResolvedValue('data:image/png;base64,synthetic');
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost'), method = init?.method ?? 'GET';
    calls.push({ path: url.pathname, method });
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    if (denied) return json({ error: 'Forbidden learner' }, 403);
    if (url.pathname.endsWith('/template/')) return json({ configured: true, template: { id: 2, title: 'Published title', issuedModuleRefs: ['current:M1'] }, csrfToken: 'csrf-synthetic' });
    if (url.pathname.includes('/verify/')) return json({ valid: true, certificate: cert });
    if (url.pathname.endsWith('/issue/')) {
      expect(method).toBe('POST'); expect(init?.headers).toMatchObject({ 'X-CSRFToken': 'csrf-synthetic' });
      if (failIssue) return json({ error: 'Eligibility changed' }, 409);
      issued = true;
    } else expect(method).toBe('GET');
    if (url.pathname.includes('/certificates/')) return json({ configured: true, certificate: issued ? cert : null, template: { title: 'Published title' }, eligibility: { eligible, missing: eligible ? [] : ['Complete the remaining activities.'], progressPercent: 80 } });
    throw new Error(`Unapproved request ${url.pathname}`);
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.unstubAllGlobals(); vi.clearAllMocks(); });
function view(preview = false) { return render(<MemoryRouter><StudioCertificates identity={{ kind: 'commercial', id: '125' }} subjects={[]} preview={preview} /></MemoryRouter>); }
it('lists issued references without N+1 reads or automatic issuance and reuses the official export', async () => {
  view(); await screen.findByText('Issued certificate');
  expect(screen.getByRole('option', { name: 'Issued module · current:M1' })).toBeInTheDocument();
  expect(calls).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Preview certificate' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Download PDF' }));
  await waitFor(() => expect(pdf.save).toHaveBeenCalledWith('SYNTHETIC-11.pdf'));
  expect(pdf.toPng.mock.calls[0][0].closest('#certificate-print-area')).not.toBeNull();
  expect(pdf.toPng.mock.calls[0][0].querySelector('svg[data-certificate-qr="ready"]')).not.toBeNull();
  expect(pdf.addImage).toHaveBeenCalledWith('data:image/png;base64,synthetic', 'PNG', 0, 0, 297, 210);
  expect(calls.every(call => call.method === 'GET')).toBe(true);
});
it('opts weekly records into the reference design and keeps canonical verification and PDF identity', async () => {
  render(<MemoryRouter><StudioCertificates identity={{ kind: 'commercial', id: '125' }} subjects={[]} preview={false} weekRef="week:M1:W1" /></MemoryRouter>);
  await screen.findByText('Issued certificate');
  fireEvent.click(screen.getByRole('button', { name: 'Preview certificate' }));
  const button = await screen.findByRole('button', { name: 'Download PDF' });
  expect(document.querySelectorAll('[data-studio-weekly-certificate]')).toHaveLength(2);
  expect(document.querySelector('#certificate-print-area')).toHaveTextContent('Synthetic Learner');
  expect(document.querySelector('#certificate-print-area')).toHaveTextContent('SYNTHETIC-11');
  fireEvent.click(button);
  await waitFor(() => expect(pdf.save).toHaveBeenCalledWith('SYNTHETIC-11.pdf'));
  expect(pdf.addImage).toHaveBeenCalledWith('data:image/png;base64,synthetic', 'PNG', 0, 0, 297, 297 * 794 / 1123);
  expect(calls.some(call => call.path === '/learner_api/certificates/verify/verified-token/')).toBe(true);
  expect(calls.every(call => call.method === 'GET')).toBe(true);
});
it('shows server eligibility exactly and issues only after an explicit CSRF-protected request', async () => {
  issued = false; eligible = true; view();
  const button = await screen.findByRole('button', { name: 'Request certificate' });
  expect(calls.some(call => call.method === 'POST')).toBe(false);
  fireEvent.click(button);
  expect(await screen.findByText('Issued certificate')).toBeVisible();
  expect(calls.filter(call => call.method === 'POST')).toEqual([{ path: '/learner_api/certificates/commercial/125/issue/', method: 'POST' }]);
});
it('uses the selected module endpoint and preserves a rejected issuance as an error', async () => {
  issued = false; eligible = true; failIssue = true; view();
  await screen.findByRole('button', { name: 'Request certificate' });
  fireEvent.change(screen.getByLabelText('Course or module'), { target: { value: 'current:M1' } });
  fireEvent.click(await screen.findByRole('button', { name: 'Request certificate' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Eligibility changed');
  expect(calls.filter(call => call.method === 'POST')[0].path).toBe('/learner_api/certificates/commercial/125/modules/current%3AM1/issue/');
  expect(screen.queryByText('Issued certificate')).not.toBeInTheDocument();
});
it('does not infer eligibility from progress or invent a certificate', async () => {
  issued = false; view();
  expect(await screen.findByText('Not yet eligible for this certificate.')).toBeVisible();
  expect(screen.getByText('Complete the remaining activities.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Request certificate' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Preview certificate' })).not.toBeInTheDocument();
});
it('keeps staff preview read-only, including the official document', async () => {
  view(true); fireEvent.click(await screen.findByRole('button', { name: 'Preview certificate' }));
  await screen.findAllByText('Synthetic Learner');
  expect(screen.queryByRole('button', { name: 'Download PDF' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Open certificate verification' })).not.toBeInTheDocument();
  expect(pdf.toPng).not.toHaveBeenCalled();
  expect(calls.every(call => call.method === 'GET')).toBe(true);
});
it('does not issue an eligible certificate in preview', async () => {
  issued = false; eligible = true; view(true);
  await screen.findByText('Eligible to request this certificate.');
  expect(screen.queryByRole('button', { name: 'Request certificate' })).not.toBeInTheDocument();
});
it('does not expose a verification token or download when the ownership read is forbidden', async () => {
  denied = true; view(); expect(await screen.findByRole('alert')).toHaveTextContent('Forbidden learner');
  expect(calls.some(call => call.path.includes('/verify/'))).toBe(false);
  expect(screen.queryByRole('button', { name: 'Preview certificate' })).not.toBeInTheDocument();
});

it('requests only the selected weekly certificate and resets it when the week changes', async () => {
  issued = false; eligible = true;
  const renderWeek = (ref: string) => <MemoryRouter><StudioCertificates identity={{ kind: 'commercial', id: '125' }} subjects={[]} preview={false} weekRef={ref} /></MemoryRouter>;
  const rendered = render(renderWeek('week:M1:W1'));
  fireEvent.click(await screen.findByRole('button', { name: 'Request certificate' }));
  await screen.findByText('Issued certificate');
  expect(calls.filter(call => call.method === 'POST')).toEqual([{ path: '/learner_api/certificates/commercial/125/modules/week%3AM1%3AW1/issue/', method: 'POST' }]);
  issued = false; eligible = false;
  rendered.rerender(renderWeek('week:M1:W2'));
  expect(screen.queryByText('Issued certificate')).not.toBeInTheDocument();
  await screen.findByText('Not yet eligible for this certificate.');
  expect(screen.queryByRole('button', { name: 'Request certificate' })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Course or module')).not.toBeInTheDocument();
});
