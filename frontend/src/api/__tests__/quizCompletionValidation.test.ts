import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { submitQuizAttempt } from '../quizzes';
import { CompletionValidationError } from '@/lib/completionValidation';

const invalidate = vi.hoisted(() => vi.fn());
vi.mock('@/api/learnerDetail', () => ({ invalidateLearnerDetailCache: invalidate }));
const submission = { componentId: 'SYNTHETIC-QUIZ', answers: { '1': 10 }, timeTakenSeconds: 600,
  startedAt: '2026-01-15T10:00:00Z', trackingToken: 'synthetic-token' };
beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.unstubAllGlobals());
it.each(['weekend', 'holiday', 'outside_working_hours'] as const)('recognises only the canonical 409 %s refusal without invalidating completed progress', async reason => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: 'Review completion time', validation: { reason, holidayName: reason === 'holiday' ? 'Easter Monday' : '' } }), { status: 409 })));
  const error = await submitQuizAttempt(17, 'commercial', '42', submission).catch(value => value);
  expect(error).toBeInstanceOf(CompletionValidationError); expect(error.reason).toBe(reason);
  expect(invalidate).not.toHaveBeenCalled(); expect(fetch).toHaveBeenCalledOnce();
});
it('does not misclassify a reused timing-session 409 as working-date recovery', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: 'This timing session has already been submitted.' }), { status: 409 })));
  const error = await submitQuizAttempt(17, 'commercial', '42', submission).catch(value => value);
  expect(error).toBeInstanceOf(Error); expect(error).not.toBeInstanceOf(CompletionValidationError);
  expect(invalidate).not.toHaveBeenCalled();
});
it('sends the original attempt plus the corrected instant and preserves the authoritative result/time', async () => {
  const result = { attempt: { attempt: 1, passed: true, verifiedSeconds: 600, timeTaken: '10:00' }, grade: 1 };
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(result))));
  const corrected = { ...submission, declaredCompletedAt: '2026-01-15T14:30:00' };
  await expect(submitQuizAttempt(17, 'apprenticeship', '42', corrected)).resolves.toEqual(result);
  const [url, options] = vi.mocked(fetch).mock.calls[0];
  expect(url).toBe('/learner_api/quizzes/17/submit/?kind=apprenticeship&learnerId=42');
  expect(JSON.parse(String(options?.body))).toEqual(corrected);
  expect(fetch).toHaveBeenCalledOnce(); expect(invalidate).toHaveBeenCalledExactlyOnceWith('apprenticeship', '42', { quizId: 17 });
});
