import { afterEach, expect, it, vi } from 'vitest';
import { importAssignmentAnswer } from './assignmentAnswer';
import { learningFetch } from '@/lib/personalLearning';

vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn() }));
afterEach(() => vi.resetAllMocks());

it('reads a document with the server CSRF token and multipart boundary', async () => {
  vi.mocked(learningFetch).mockResolvedValueOnce(new Response(JSON.stringify({ csrfToken: 'synthetic-token' })))
    .mockResolvedValueOnce(new Response(JSON.stringify({ answerText: 'Imported answer' })));
  const file = new File(['document'], 'answer.pdf');
  const signal = new AbortController().signal;
  await expect(importAssignmentAnswer('commercial', '1', file, signal)).resolves.toBe('Imported answer');
  const [url, options] = vi.mocked(learningFetch).mock.calls[1];
  expect(url).toBe('/learner_api/reflection/assignment/commercial/1/read-answer/');
  expect(options).toMatchObject({ method: 'POST', headers: { 'X-CSRFToken': 'synthetic-token' }, signal });
  expect((options?.body as FormData).get('file')).toBe(file);
  expect(new Headers(options?.headers).has('Content-Type')).toBe(false);
});

it('does not send the file if authentication or CSRF preparation fails', async () => {
  vi.mocked(learningFetch).mockResolvedValueOnce(new Response(JSON.stringify({ error: 'Sign in again.' }), { status: 401 }));
  await expect(importAssignmentAnswer('commercial', '1', new File(['x'], 'x.pdf'), new AbortController().signal)).rejects.toThrow('Sign in again.');
  expect(learningFetch).toHaveBeenCalledTimes(1);
});
