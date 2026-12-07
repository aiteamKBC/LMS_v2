import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { feedbackApi, type FeedbackClassificationReport, type FeedbackForm, type FeedbackResponse } from '@/api/feedback';
import { overviewQualityForms, overviewQualityReviews, type QualitySummary, type QualityTemplateState } from '@/api/coachingQualityReviews';
import { loadLiveQmsData, loadQualityAuditRecordsForTickets } from './qualityData';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  listForms: vi.fn(), responses: vi.fn(), getForm: vi.fn(), scoreClassifications: vi.fn(),
} }));
vi.mock('@/api/coachingQualityReviews', () => ({
  qualityDefinition: vi.fn(), overviewQualityForms: vi.fn(), overviewQualityReviews: vi.fn(),
}));

const form = (id: number, version: number) => ({ id, version, title: 'Synthetic feedback', formType: 'post_lecture',
  assignedCount: 1, sections: [{ questions: [{ type: 'rating' }] }] }) as FeedbackForm;
const response = { id: 1, formId: 47, formTitle: 'Synthetic feedback', learnerId: 'synthetic', learnerName: 'Synthetic learner',
  formType: 'post_lecture', programme: 'Synthetic programme', status: 'completed', submittedAt: '2026-12-01T10:00:00Z',
  activity: { coachName: 'Synthetic coach' } } as FeedbackResponse;
const report = { responses: [{ responseId: 1, classification: 'negative' }] } as FeedbackClassificationReport;

beforeEach(() => {
  vi.resetAllMocks();
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-02T12:00:00Z'));
  vi.mocked(overviewQualityForms).mockResolvedValue({ forms: [], templates: {} });
  vi.mocked(overviewQualityReviews).mockResolvedValue({ reviews: [], coaches: [], nextOffset: null });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form(48, 2)] } as Awaited<ReturnType<typeof feedbackApi.listForms>>);
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [response] });
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form: form(47, 1) });
  vi.mocked(feedbackApi.scoreClassifications).mockResolvedValue(report);
});
afterEach(() => vi.useRealTimers());

it('keeps completed historical feedback and classifications when using the compact read', async () => {
  const signal = new AbortController().signal;
  const data = await loadLiveQmsData(signal);
  expect(data.records).toHaveLength(1);
  expect(data.records[0]).toMatchObject({ id: 'feedback-response-1', formId: 'feedback-47',
    coachName: 'Synthetic coach', feedbackClassification: 'negative', totalQuestions: 1 });
  expect(data.forms.map(row => row.id)).toEqual(['feedback-48', 'feedback-47']);
  expect(data.availability).toMatchObject({ feedback: true, feedbackScores: true });
  expect(feedbackApi.getForm).toHaveBeenCalledWith(47, signal);
  expect(feedbackApi.scoreClassifications).toHaveBeenCalledWith({ submittedFrom: '2025-12-02', submittedTo: '2026-12-02' }, signal);
});

it('keeps feedback visible and marks scores unavailable if classification reporting fails', async () => {
  vi.mocked(feedbackApi.scoreClassifications).mockRejectedValue(new Error('Unavailable'));
  const data = await loadLiveQmsData(new AbortController().signal);
  expect(data.records).toHaveLength(1);
  expect(data.records[0].feedbackClassification).toBeNull();
  expect(data.availability).toMatchObject({ feedback: true, feedbackScores: false });
});

it('does not continue historical reads or return an overview snapshot after cancellation', async () => {
  let resolveForms!: (value: Awaited<ReturnType<typeof feedbackApi.listForms>>) => void;
  vi.mocked(feedbackApi.listForms).mockReturnValue(new Promise(resolve => { resolveForms = resolve; }));
  const controller = new AbortController();
  const pending = loadLiveQmsData(controller.signal);
  const rejected = expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  controller.abort();
  resolveForms({ forms: [] } as Awaited<ReturnType<typeof feedbackApi.listForms>>);
  await rejected;
  expect(feedbackApi.getForm).not.toHaveBeenCalled();
});

it('does not start network reads for an already cancelled page', async () => {
  const controller = new AbortController();
  controller.abort();
  await expect(loadLiveQmsData(controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  expect(overviewQualityForms).not.toHaveBeenCalled();
  expect(feedbackApi.listForms).not.toHaveBeenCalled();
});

function auditRows(count: number): QualitySummary[] {
  vi.mocked(overviewQualityForms).mockResolvedValue({
    forms: [{ reviewType: 'FORM_SYNTHETIC', title: 'Synthetic audit', group: 'Synthetic', published: true, revision: 1, legacy: false }],
    templates: { FORM_SYNTHETIC: { published: { sections: [], version: 1 } } as QualityTemplateState },
  });
  return Array.from({ length: count }, (_, index) => ({ id: `audit-${index}`, reviewType: 'FORM_SYNTHETIC',
    coachEmail: 'coach@example.invalid', coachName: 'Synthetic coach', learnerId: 'synthetic', learnerName: 'Synthetic learner',
    startsAt: '2026-12-01T10:00:00Z', status: 'completed', version: 1, updatedAt: '2026-12-01T11:00:00Z',
    title: 'Synthetic meeting', actionCount: 0 }));
}

it('uses Executive audit records and period for reviews without tickets', async () => {
  const rows = auditRows(2);
  vi.mocked(overviewQualityReviews).mockResolvedValue({ reviews: rows, coaches: [], nextOffset: null });
  const signal = new AbortController().signal;
  const audits = await loadQualityAuditRecordsForTickets(signal);
  expect(audits.map(row => row.id)).toEqual(['audit-0', 'audit-1']);
  expect(overviewQualityReviews).toHaveBeenCalledWith(expect.objectContaining({
    start: '2025-12-02', end: '2026-12-02', status: '',
  }), 0, signal);
  expect(feedbackApi.listForms).not.toHaveBeenCalled();
});

it('loads 1201 saved audits in two large pages without dropping or duplicating records', async () => {
  const rows = auditRows(1201);
  vi.mocked(overviewQualityReviews).mockImplementation(async (_filters, offset = 0) => ({
    reviews: rows.slice(offset, offset + 1000), coaches: [], nextOffset: offset + 1000 < rows.length ? offset + 1000 : null,
  }));
  const signal = new AbortController().signal;
  const data = await loadLiveQmsData(signal);
  const audits = data.records.filter(row => row.category === 'Quality Audit');
  expect(audits.map(row => row.id)).toEqual(rows.map(row => row.id));
  expect(overviewQualityReviews).toHaveBeenCalledTimes(2);
  expect(vi.mocked(overviewQualityReviews).mock.calls.map(call => call[1])).toEqual([0, 1000]);
});

it('honours server offsets when a backend returns smaller pages', async () => {
  const rows = auditRows(3);
  vi.mocked(overviewQualityReviews)
    .mockResolvedValueOnce({ reviews: rows.slice(0, 2), coaches: [], nextOffset: 2 })
    .mockResolvedValueOnce({ reviews: rows.slice(2), coaches: [], nextOffset: null });
  const data = await loadLiveQmsData(new AbortController().signal);
  expect(data.records.filter(row => row.category === 'Quality Audit').map(row => row.id)).toEqual(rows.map(row => row.id));
  expect(vi.mocked(overviewQualityReviews).mock.calls.map(call => call[1])).toEqual([0, 2]);
});

it('stops instead of retrying a non-advancing review page indefinitely', async () => {
  vi.mocked(overviewQualityReviews).mockResolvedValue({ reviews: [], coaches: [], nextOffset: 0 });
  await expect(loadLiveQmsData(new AbortController().signal)).rejects.toThrow('invalid next page');
  expect(overviewQualityReviews).toHaveBeenCalledTimes(1);
});

it('reports incomplete review data instead of displaying silently truncated totals', async () => {
  vi.mocked(overviewQualityReviews).mockResolvedValue({ reviews: [], coaches: [], nextOffset: 10001 });
  await expect(loadLiveQmsData(new AbortController().signal)).rejects.toThrow('too large to load completely');
  expect(overviewQualityReviews).toHaveBeenCalledTimes(1);
});

it('does not request the next audit page after the overview is cancelled', async () => {
  const controller = new AbortController();
  vi.mocked(overviewQualityReviews).mockImplementation(async () => {
    controller.abort();
    return { reviews: [], coaches: [], nextOffset: 1000 };
  });
  await expect(loadLiveQmsData(controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  expect(overviewQualityReviews).toHaveBeenCalledTimes(1);
});
