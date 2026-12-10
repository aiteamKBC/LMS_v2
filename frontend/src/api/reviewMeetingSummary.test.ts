import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchMigratedReviewIntelligence, generateMigratedTeamsSummary, generateReviewMeetingSummary, uploadMigratedSummaryTranscript } from './reviewInstances';

const coachFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/coachFetch', () => ({ coachFetch }));

beforeEach(() => {
  coachFetch.mockReset();
  coachFetch.mockImplementation(() => Promise.resolve(new Response('{}', { headers: { 'content-type': 'application/json' } })));
});

describe('summary context transport', () => {
  it('identifies the current PR and revision, without sending a selected meeting', async () => {
    await generateMigratedTeamsSummary('imported-review:synthetic', 'v2', 1, { action: 'Draft' });
    const [url, request] = coachFetch.mock.calls[0];
    expect(url).toBe('/coach_api/migrated-reviews/imported-review%3Asynthetic/summary/from-teams');
    expect(JSON.parse(request.body)).toEqual({ generateSummary: true, answerVersion: 'v2', reviewRevision: 1,
      reviewAnswers: { action: 'Draft' } });
  });

  it('sends current answers as multipart context for native generation with or without an upload', async () => {
    const answers = { question: 'Current answer', cleared: null };
    const file = new File(['WEBVTT'], 'synthetic.vtt', { type: 'text/vtt' });
    for (const transcript of [undefined, file]) {
      await generateReviewMeetingSummary('native:synthetic', transcript, answers);
      const [url, request] = coachFetch.mock.calls.at(-1)!;
      expect(url).toBe('/coach_api/coach/reviews/native%3Asynthetic/meeting-summary');
      expect(JSON.parse(request.body.get('reviewAnswers'))).toEqual(answers);
      expect(request.body.get('transcript')).toBe(transcript ?? null);
    }
  });

  it('sends current answers for imported upload and explicit Teams generation', async () => {
    const answers = { question: '' };
    const file = new File(['WEBVTT'], 'synthetic.vtt', { type: 'text/vtt' });
    await uploadMigratedSummaryTranscript('imported-review:synthetic', file, answers);
    expect(JSON.parse(coachFetch.mock.calls[0][1].body.get('reviewAnswers'))).toEqual(answers);
    await fetchMigratedReviewIntelligence('imported-review:synthetic', undefined,
      { refresh: true, generateSummary: true, reviewAnswers: answers });
    expect(JSON.parse(coachFetch.mock.calls[1][1].body)).toEqual({ generateSummary: true, reviewAnswers: answers });
  });

  it('keeps read-only requests and ordinary Check Session free of draft context', async () => {
    await fetchMigratedReviewIntelligence('imported-review:synthetic', undefined, { reviewAnswers: { question: 'Draft' } });
    expect(coachFetch.mock.calls[0][1].body).toBeUndefined();
    await fetchMigratedReviewIntelligence('imported-review:synthetic', undefined, { refresh: true });
    expect(coachFetch.mock.calls[1][1].body).toBeUndefined();
  });
});
