import { fireEvent, render as renderUi, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import QualityReviewDialog from './QualityReviewDialog';
import { qualityContext, qualityForms, qualityReview, saveQualityReview, uploadQualityEvidence,
  type QualityContext, type QualityReview } from '@/api/coachingQualityReviews';
vi.mock('@/api/coachingQualityReviews', async () => ({ ...await vi.importActual<typeof import('@/api/coachingQualityReviews')>('@/api/coachingQualityReviews'),
  qualityContext: vi.fn(), qualityForms: vi.fn(), qualityReview: vi.fn(), saveQualityReview: vi.fn(), uploadQualityEvidence: vi.fn() }));
vi.mock('@/pages/learner/monthly-submission/AssignmentPdfPreview', () => ({ AssignmentPdfPreview: () => <div>PDF preview</div> }));
const render = (element: ReactNode) => renderUi(<MemoryRouter>{element}</MemoryRouter>);
const context = (): QualityContext => ({ template: { id: 'portfolio-sampling-v1', title: 'Portfolio Sampling Feedback Form', ratings: { gold: 'High quality', green: 'Effective', amber: 'Weak', red: 'Absent', na: 'Not applicable' },
  sections: [{ id: 'progress', title: 'Progress reviews', screenshots: true, criteria: [{ id: 'progress-1', text: 'Synthetic criterion' }] }] },
  learners: [{ id: '1', name: 'Learner One' }, { id: '2', name: 'Learner Two' }], review: null,
  observer: { id: 'staff:1', name: 'Reviewer', email: 'reviewer@example.invalid' }, snapshot: { coach: { email: 'coach@example.invalid', name: 'Coach One' },
    learner: { id: '1', name: 'Learner One' }, meeting: { eventId: 'event', title: 'Synthetic MCM meeting', startsAt: '2026-10-20T10:00:00Z', endsAt: '2026-10-20T11:00:00Z' } } });
const choose = async (kind = 'MCM') => { fireEvent.click(await screen.findByRole('radio', { name: kind })); await screen.findByRole('radio', { name: 'Green' }); };
describe('Whole-session teaching audits from the Quality calendar', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(qualityReview).mockReset();
    vi.mocked(uploadQualityEvidence).mockReset().mockResolvedValue({ id: 'saved-file', filename: 'observation.txt', section: 'evidence', size: 20, contentType: 'text/plain', hasPreview: false });
  });
  afterEach(() => vi.restoreAllMocks());
  const teachingContext = (): QualityContext => ({ ...context(), learners: [],
    template: { ...context().template, title: 'Teaching Session Feedback Form', reviewType: 'FORM_TEACHING' },
    snapshot: { ...context().snapshot, scope: 'teaching', learner: null, reviewType: 'FORM_TEACHING' } });
  const offerTeaching = () => {
    vi.mocked(qualityForms).mockResolvedValue({ forms: [
      { reviewType: 'FORM_TEACHING', title: 'Teaching Session Feedback Form', group: 'Forms', published: true, revision: 0, legacy: false },
      { reviewType: 'MCM', title: 'MCM', group: 'Forms', published: true, revision: 0, legacy: false },
    ] });
    vi.mocked(qualityContext).mockImplementation(async (_event, _reference, learner, _signal, kind) => {
      if (!kind && learner) throw new Error('This tutor has no learner caseload.');
      return kind === 'FORM_TEACHING' ? teachingContext() : context();
    });
    vi.mocked(saveQualityReview).mockImplementation(async payload => ({ ...teachingContext().snapshot,
      id: 'teaching-review', version: payload.expectedVersion + 1, templateId: 'portfolio-sampling-v1', identity: 'teaching',
      form: payload.form, status: payload.status, reviewer: context().observer, updatedAt: '2026-10-20T12:00:00Z', updatedBy: 'staff:1',
    }) as Awaited<ReturnType<typeof saveQualityReview>>);
  };
  it.each(['', '1'])('saves and completes a whole-session teaching audit with initial learner "%s"', async initialLearnerId => {
    offerTeaching();
    render(<QualityReviewDialog eventKey="event" reference="signed" initialLearnerId={initialLearnerId} onClose={vi.fn()} />);
    await choose('Teaching Session Feedback Form');
    expect(qualityContext).toHaveBeenNthCalledWith(1, 'event', 'signed', '', expect.any(AbortSignal), undefined);
    expect(qualityContext).toHaveBeenLastCalledWith('event', 'signed', '', expect.any(AbortSignal), 'FORM_TEACHING');
    expect(screen.queryByRole('combobox', { name: 'Review learner' })).not.toBeInTheDocument();
    expect(screen.getByText('Whole session')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Session and evidence details' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Programme / standard' }), { target: { value: 'Synthetic programme' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Recording' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await screen.findByText('Draft · Version 1 saved');
    expect(vi.mocked(saveQualityReview).mock.calls[0][0]).not.toHaveProperty('learnerId');
    fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a rating');
    fireEvent.click(screen.getByRole('radio', { name: 'Green' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Evidence observed and impact on the learner' }), { target: { value: 'Tutor explained the topic to the whole class.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Complete review' }));
    await screen.findByText('Completed · Version 2 saved');
    const update = vi.mocked(saveQualityReview).mock.calls[1];
    expect(update[1]).toBe('teaching-review');
    expect(update[0]).toMatchObject({ reviewType: 'FORM_TEACHING', expectedVersion: 1, status: 'completed' });
    expect(update[0]).not.toHaveProperty('learnerId');
    expect(screen.getByRole('button', { name: 'Preview PDF' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Observer' }));
    expect(screen.getByText('Session scope')).toBeVisible();
    expect(screen.getByText('Data checks passed')).toBeVisible();
  });
  it('reopens and edits a saved session teaching review without a learner', async () => {
    offerTeaching();
    const form = { header: { employer: '', programme: 'Synthetic course', activityDate: '2026-10-20', startDate: '', endDate: '' },
      criteria: { 'progress-1': { rating: 'green' as const, evidence: 'Saved class observation' } }, images: {}, sources: [], actions: [] };
    vi.mocked(qualityReview).mockResolvedValue({ review: { ...teachingContext().snapshot, id: 'teaching-review', version: 1,
      templateId: 'portfolio-sampling-v1', identity: 'teaching', status: 'draft', form, reviewer: context().observer,
      updatedAt: '2026-10-20T12:00:00Z', updatedBy: 'staff:1' }, template: teachingContext().template });
    render(<QualityReviewDialog reviewId="teaching-review" onClose={vi.fn()} />);
    const evidence = await screen.findByRole('textbox', { name: 'Evidence observed and impact on the learner' });
    expect(evidence).toHaveValue('Saved class observation');
    expect(screen.queryByRole('combobox', { name: 'Review learner' })).not.toBeInTheDocument();
    fireEvent.change(evidence, { target: { value: 'Updated class observation' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await screen.findByText('Draft · Version 2 saved');
    expect(vi.mocked(saveQualityReview).mock.calls[0][0]).not.toHaveProperty('learnerId');
    expect(qualityContext).not.toHaveBeenCalled();
  });
  it('still requires a learner after switching from teaching to a coaching form', async () => {
    offerTeaching();
    render(<QualityReviewDialog onClose={vi.fn()} />);
    await choose('Teaching Session Feedback Form');
    fireEvent.click(screen.getByRole('button', { name: 'Choose another form' }));
    await choose('MCM');
    expect(screen.getByRole('combobox', { name: 'Review learner' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Complete review' })).toBeDisabled();
  });
  it('attaches evidence to a teaching draft without selecting a learner', async () => {
    offerTeaching();
    render(<QualityReviewDialog onClose={vi.fn()} />);
    await choose('Teaching Session Feedback Form');
    const file = new File(['Synthetic observation'], 'observation.txt', { type: 'text/plain' });
    fireEvent.change(screen.getByLabelText('Attach evidence files: evidence'), { target: { files: [file] } });
    await screen.findByText('observation.txt');
    expect(uploadQualityEvidence).toHaveBeenCalledWith('teaching-review', 'evidence', file);
    expect(vi.mocked(saveQualityReview).mock.calls[0][0]).not.toHaveProperty('learnerId');
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await screen.findByText('Draft · Version 2 saved');
    expect(vi.mocked(saveQualityReview).mock.calls[1][0].form.attachments?.evidence).toEqual(['saved-file']);
  });
  it('preserves the linked learner when reopening a historical teaching review', async () => {
    offerTeaching();
    const form = { header: { employer: '', programme: 'Synthetic course', activityDate: '2026-10-20', startDate: '', endDate: '' },
      criteria: { 'progress-1': { rating: 'green' as const, evidence: 'Historical learner observation' } }, images: {}, sources: [], actions: [] };
    const legacy: QualityReview = { ...context().snapshot, reviewType: 'FORM_TEACHING', id: 'legacy-review', version: 1,
      templateId: 'portfolio-sampling-v1', identity: 'legacy', status: 'draft', form, reviewer: context().observer,
      updatedAt: '2026-10-20T12:00:00Z', updatedBy: 'staff:1' };
    vi.mocked(qualityReview).mockResolvedValue({ review: legacy, template: teachingContext().template });
    vi.mocked(saveQualityReview).mockImplementation(async payload => ({ ...legacy, version: 2, form: payload.form, ticketSync: null }));
    render(<QualityReviewDialog reviewId="legacy-review" onClose={vi.fn()} />);
    await screen.findByText('Learner One');
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await screen.findByText('Draft · Version 2 saved');
    expect(vi.mocked(saveQualityReview).mock.calls[0][0]).toMatchObject({ learnerId: '1', reviewType: 'FORM_TEACHING' });
  });
});
