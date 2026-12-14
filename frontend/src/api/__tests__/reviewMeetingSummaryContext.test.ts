import { beforeEach, expect, it, vi } from 'vitest';
import { coachFetch } from '@/lib/coachFetch';
import { fetchMigratedReviewIntelligence, generateReviewMeetingSummary, uploadMigratedSummaryTranscript } from '../reviewInstances';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(coachFetch).mockImplementation(async () => new Response(JSON.stringify({ artifacts: [] })));
});
const answers = { question: 'Current draft', cleared: null, empty: '' };

it.each([false, true])('sends native draft answers without saving them, with upload=%s', async upload => {
  const transcript = upload ? new File(['WEBVTT'], 'synthetic.vtt', { type: 'text/vtt' }) : undefined;
  await generateReviewMeetingSummary('synthetic', transcript, answers);
  expect(coachFetch).toHaveBeenCalledOnce();
  const [path, options] = vi.mocked(coachFetch).mock.calls[0];
  expect(path).toMatch(/\/synthetic\/meeting-summary$/);
  expect(options?.method).toBe('POST');
  const body = options?.body as FormData;
  expect(JSON.parse(String(body.get('reviewAnswers')))).toEqual(answers);
  expect(body.has('transcript')).toBe(upload);
});

it('includes imported context only for an explicit generation request', async () => {
  await fetchMigratedReviewIntelligence('synthetic', undefined, { refresh: true, generateSummary: true, reviewAnswers: answers });
  const options = vi.mocked(coachFetch).mock.calls[0][1];
  expect(options?.method).toBe('POST');
  expect(JSON.parse(String(options?.body))).toEqual({ generateSummary: true, reviewAnswers: answers });
  vi.mocked(coachFetch).mockClear();
  await fetchMigratedReviewIntelligence('synthetic');
  expect(coachFetch).toHaveBeenCalledExactlyOnceWith('/coach_api/migrated-reviews/synthetic/intelligence', { signal: undefined });
});

it('includes imported upload context and preserves omitted-context compatibility', async () => {
  const transcript = new File(['Synthetic transcript'], 'synthetic.txt', { type: 'text/plain' });
  await uploadMigratedSummaryTranscript('synthetic', transcript, answers);
  const body = vi.mocked(coachFetch).mock.calls[0][1]?.body as FormData;
  expect(JSON.parse(String(body.get('reviewAnswers')))).toEqual(answers);
  expect(body.get('transcript')).toBeInstanceOf(File);
  vi.mocked(coachFetch).mockClear();
  await generateReviewMeetingSummary('synthetic');
  expect(vi.mocked(coachFetch).mock.calls[0][1]?.body).toBeUndefined();
});
