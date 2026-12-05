import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import CoachMarkingReviewPage from './page';
import CoachMarkingQueue from '../marking-queue/page';
import { coachFetch } from '@/lib/coachFetch';
import { fetchEvidence } from '@/api/evidence';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({ isInitialized: true, email: 'coach@example.invalid', name: 'Course Coach' }) }));
vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));
vi.mock('@/api/evidence', () => ({ fetchEvidence: vi.fn().mockResolvedValue([]), getEvidenceDownloadUrl: vi.fn() }));

const item = { id: 'sub-1', learnerKind: 'commercial', learnerId: 'pl.7.study.MOD-A', learner: 'Synthetic Admin',
  activityType: 'assignment', activityId: 'C1', activityTitle: 'Coursework', module: 'Module A', week: 'Week 1',
  status: 'pending', version: 7, ksbCodes: [], confidenceBefore: {}, confidenceAfter: {}, ksbExplanations: {},
  selectedBenefits: [], evidenceFiles: [], qualityScore: 100, submittedDisplay: '18/09/2026',
  contentSections: [{ label: 'Assignment answer', text: 'The complete personal assignment answer.' }] };

beforeEach(() => {
  vi.mocked(fetchEvidence).mockResolvedValue([]);
  vi.stubGlobal('AppIcon', () => null);
  vi.mocked(coachFetch).mockImplementation(async (url, init) => {
    const path = String(url);
    if (init?.method === 'PATCH') return new Response(JSON.stringify({ status: 'accepted' }));
    if (path.endsWith('/evidence')) return new Response(JSON.stringify({ results: [] }));
    if (path.endsWith('/sub-1')) return new Response(JSON.stringify({ item }));
    return new Response(JSON.stringify({ items: [item], summary: { totalItems: 1, assignmentItems: 1, reflectionItems: 0, activeLearners: 1 },
      pagination: { page: 1, totalPages: 1, totalItems: 1, pageSize: 25 } }));
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

function review() {
  render(<MemoryRouter initialEntries={['/coach/marking-queue/sub-1?scope=personal']}><Routes>
    <Route path="/coach/marking-queue/:submissionId" element={<CoachMarkingReviewPage />} />
    <Route path="/coach/marking-queue" element={<div>Returned to personal queue</div>} />
  </Routes></MemoryRouter>);
}

describe('personal coursework review', () => {
  it('keeps a KSB-only review separate from the original acceptance decision', async () => {
    const ksbReview = { status: 'pending', revision: 'r1', programme: 'Programme Six',
      sourceId: 'standard:six', originalCodes: ['B4.1'], items: [{ code: 'B7', description: 'Programme behaviour' }] };
    vi.mocked(coachFetch).mockImplementation(async url => new Response(JSON.stringify(String(url).endsWith('/sub-1')
      ? { item: { ...item, learnerKind: 'commercial', learnerId: '7', status: 'ksb_review', ksbReview } }
      : { available: false, items: [], summary: {} })));
    render(<MemoryRouter initialEntries={['/coach/marking-queue/sub-1']}><Routes>
      <Route path="/coach/marking-queue/:submissionId" element={<CoachMarkingReviewPage />} />
    </Routes></MemoryRouter>);
    expect(await screen.findByRole('region', { name: 'Programme KSB review' })).toBeVisible();
    expect(screen.queryByRole('button', { name: /Accept assignment|Refer back/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Review feedback')).not.toBeInTheDocument();
    expect(screen.getByText(/submission remains accepted/)).toBeVisible();
  });

  it.each(['personal', 'official'])('retains the first feedback edit while auxiliary reads finish for %s', async scope => {
    let finishEvidence!: (value: Response) => void;
    const evidence = new Promise<Response>(resolve => { finishEvidence = resolve; });
    vi.mocked(fetchEvidence).mockImplementation(async () => (await (await evidence).json()).results);
    vi.mocked(coachFetch).mockImplementation(async url => {
      const path = String(url);
      if (path.endsWith('/sub-1')) return new Response(JSON.stringify({ item: { ...item, learnerId: scope === 'personal' ? item.learnerId : '7', coachFeedback: 'Saved review feedback.' } }));
      if (path.endsWith('/evidence')) return evidence;
      if (path.includes('?')) return new Response(JSON.stringify({ items: [item], summary: {} }));
      return new Response(JSON.stringify({ available: false }));
    });
    render(<MemoryRouter initialEntries={['/coach/marking-queue/sub-1' + (scope === 'personal' ? '?scope=personal' : '')]}><Routes>
      <Route path="/coach/marking-queue/:submissionId" element={<CoachMarkingReviewPage />} />
    </Routes></MemoryRouter>);
    const editor = await screen.findByLabelText('Review feedback');
    expect(editor).toHaveValue('Saved review feedback.');
    fireEvent.change(editor, { target: { value: 'My first unsaved edit must remain.' } });
    await act(async () => {
      finishEvidence(new Response(JSON.stringify({ results: [] })));
    });
    expect(editor).toHaveValue('My first unsaved edit must remain.');
    expect(vi.mocked(coachFetch).mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
  });

  it('shows the complete answer and saves a versioned decision to the personal endpoint', async () => {
    review();
    expect(await screen.findByText('The complete personal assignment answer.')).toBeVisible();
    expect(fetchEvidence).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Generate AI feedback/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Review feedback'), { target: { value: 'Accepted with clear evidence.' } });
    expect(screen.getByLabelText('Review feedback')).toHaveValue('Accepted with clear evidence.');
    fireEvent.click(screen.getByRole('button', { name: /Accept assignment/ }));
    await screen.findByText('Returned to personal queue');
    expect(coachFetch).toHaveBeenCalledWith('/coach_api/coach/personal-marking/sub-1', expect.objectContaining({
      method: 'PATCH', body: JSON.stringify({ decision: 'accepted', feedback: 'Accepted with clear evidence.', reviewedBy: 'Course Coach', version: 7 }),
    }));
  });

  it('requires feedback before returning work and retains a failed review for retry', async () => {
    review();
    await screen.findByText('The complete personal assignment answer.');
    fireEvent.click(screen.getByRole('button', { name: 'Return for improvement' }));
    expect(screen.getByText('Write feedback for the learner before sending this decision.')).toBeVisible();
    expect(vi.mocked(coachFetch).mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
    vi.mocked(coachFetch).mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'This submission changed. Reload it before saving your review.' }), { status: 400 }));
    fireEvent.change(screen.getByLabelText('Review feedback'), { target: { value: 'Explain the example.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Return for improvement' }));
    expect(await screen.findByText(/This submission changed/)).toBeVisible();
    expect(screen.getByLabelText('Review feedback')).toHaveValue('Explain the example.');
  });

  it('keeps official and personal queues separate and carries scope into the review link', async () => {
    render(<MemoryRouter initialEntries={['/coach/marking-queue?scope=personal']}><Routes>
      <Route path="/coach/marking-queue" element={<CoachMarkingQueue />} />
      <Route path="/coach/marking-queue/:submissionId" element={<CoachMarkingReviewPage />} />
    </Routes></MemoryRouter>);
    await waitFor(() => expect(coachFetch).toHaveBeenCalledWith(expect.stringContaining('/coach_api/coach/personal-marking?'), { signal: undefined }));
    expect(vi.mocked(coachFetch).mock.calls.some(([url]) => String(url).includes('/coach_api/coach/marking-queue?'))).toBe(false);
    fireEvent.click(await screen.findByRole('button', { name: 'View' }));
    await screen.findByText('The complete personal assignment answer.');
    expect(coachFetch).toHaveBeenCalledWith('/coach_api/coach/personal-marking/sub-1');
  });

  it('does not mix official queue data into a direct personal queue', async () => {
    render(<MemoryRouter initialEntries={['/coach/marking-queue?scope=personal']}><CoachMarkingQueue /></MemoryRouter>);
    await screen.findByText('Synthetic Admin');
    expect(screen.queryByText('Stale official learner')).not.toBeInTheDocument();
    expect(screen.getByText('Synthetic Admin')).toBeVisible();
    expect(vi.mocked(coachFetch).mock.calls.some(([url]) => String(url).includes('/coach_api/coach/marking-queue?'))).toBe(false);
  });
});
