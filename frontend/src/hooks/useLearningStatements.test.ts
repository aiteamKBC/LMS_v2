import { act, renderHook, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useLearningStatements } from './useLearningStatements';

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });
it('only generates on explicit request after reaching the word minimum', async () => {
  vi.useFakeTimers();
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ whatYouLearned: 'Generated knowledge', understood: 'Generated understanding', gainedSkills: 'Generated skills' }) });
  vi.stubGlobal('fetch', fetch);
  const apply = vi.fn();
  const { result } = renderHook(() => useLearningStatements('word '.repeat(120), '1', 'commercial', 'A', true,
    { whatYouLearned: 'My own statement', understood: '', gainedSkills: '' }, apply));
  await act(async () => { await vi.advanceTimersByTimeAsync(1900); });
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { await vi.advanceTimersByTimeAsync(100); });
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { await result.current.generate(); });
  expect(apply).toHaveBeenCalledWith({ whatYouLearned: 'Generated knowledge', understood: 'Generated understanding', gainedSkills: 'Generated skills' });
});
it('does not send incomplete or locked answers', async () => {
  vi.useFakeTimers();
  const fetch = vi.fn(); vi.stubGlobal('fetch', fetch);
  renderHook(() => useLearningStatements('Short answer', '1', 'commercial', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, vi.fn()));
  renderHook(() => useLearningStatements('word '.repeat(120), '1', 'commercial', 'A', false,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, vi.fn()));
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  expect(fetch).not.toHaveBeenCalled();
});

it('generates from a selected answer file without sending the textbox text', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ whatYouLearned: 'From the file', understood: '', gainedSkills: '' }) });
  vi.stubGlobal('fetch', fetch);
  const apply = vi.fn();
  const { result } = renderHook(() => useLearningStatements('', '1', 'apprenticeship', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, apply, { id: 'file-1', name: 'answer.docx' }));
  expect(result.current.canGenerate).toBe(true);
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { await result.current.generate(); });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    answerFileId: 'file-1', learnerId: '1', learnerKind: 'apprenticeship', activityId: 'A',
  });
  expect(apply).toHaveBeenCalledWith({ whatYouLearned: 'From the file' });
});

it('uses the completed textbox answer for a manual request even when an answer file is selected', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    whatYouLearned: 'From the textbox', understood: 'Text understanding', gainedSkills: 'Text skills',
  }) });
  vi.stubGlobal('fetch', fetch);
  const apply = vi.fn();
  const answer = 'written '.repeat(120);
  const onAnswerExtracted = vi.fn();
  const { result } = renderHook(() => useLearningStatements(answer, '1', 'apprenticeship', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, apply,
    { id: 'file-1', name: 'answer.docx' }, onAnswerExtracted));
  await act(async () => { await result.current.generate(); });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    text: answer, learnerId: '1', learnerKind: 'apprenticeship', activityId: 'A',
  });
  expect(apply).toHaveBeenCalledWith({
    whatYouLearned: 'From the textbox', understood: 'Text understanding', gainedSkills: 'Text skills',
  });
  expect(onAnswerExtracted).not.toHaveBeenCalled();
});

it('still uses the uploaded file for automatic generation when the textbox has text', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    answerText: 'File answer', whatYouLearned: 'From the file', understood: '', gainedSkills: '',
  }) });
  vi.stubGlobal('fetch', fetch);
  const answer = 'written '.repeat(120);
  const { result } = renderHook(() => useLearningStatements(answer, '1', 'commercial', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, vi.fn(),
    { id: 'file-1', name: 'answer.pdf' }, vi.fn()));
  await act(async () => { await result.current.generate(true); });
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    answerFileId: 'file-1', learnerId: '1', learnerKind: 'commercial', activityId: 'A',
  });
});

it('does not apply a manual draft after the textbox answer changes with a file selected', async () => {
  let finish!: (value: unknown) => void;
  vi.stubGlobal('fetch', vi.fn(() => new Promise(resolve => { finish = resolve; })));
  const apply = vi.fn();
  const file = { id: 'file-1', name: 'answer.pdf' };
  const current = { whatYouLearned: '', understood: '', gainedSkills: '' };
  const { result, rerender } = renderHook(({ answer }) => useLearningStatements(answer, '1', 'commercial', 'A', true,
    current, apply, file), { initialProps: { answer: 'first '.repeat(120) } });
  let pending!: Promise<void>;
  act(() => { pending = result.current.generate(); });
  rerender({ answer: 'revised '.repeat(120) });
  await act(async () => {
    finish({ ok: true, json: async () => ({ whatYouLearned: 'Old draft', understood: '', gainedSkills: '' }) });
    await pending;
  });
  expect(apply).not.toHaveBeenCalled();
  expect(result.current.status).toContain('answer changed');
});

it('automatically fills empty statements and extracted answer without replacing written statements', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    answerText: 'Extracted file content', whatYouLearned: 'Generated knowledge',
    understood: 'Generated understanding', gainedSkills: 'Generated skills',
  }) });
  vi.stubGlobal('fetch', fetch);
  const apply = vi.fn();
  const onAnswerExtracted = vi.fn();
  const { result } = renderHook(() => useLearningStatements('', '1', 'commercial', 'A', true,
    { whatYouLearned: 'My own knowledge', understood: '', gainedSkills: '' },
    apply, { id: 'file-1', name: 'answer.pdf' }, onAnswerExtracted));
  await act(async () => { await result.current.generate(true); });
  expect(onAnswerExtracted).toHaveBeenCalledWith('Extracted file content', '');
  expect(apply).toHaveBeenCalledWith({ understood: 'Generated understanding', gainedSkills: 'Generated skills' });
});

it('keeps extracted text when statement generation fails', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, json: async () => ({
    error: 'AI generation is not configured.', answerText: 'Extracted file content',
  }) }));
  const apply = vi.fn();
  const onAnswerExtracted = vi.fn();
  const { result } = renderHook(() => useLearningStatements('', '1', 'commercial', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' },
    apply, { id: 'file-1', name: 'answer.pdf' }, onAnswerExtracted));
  await act(async () => { await result.current.generate(true); });
  expect(onAnswerExtracted).toHaveBeenCalledWith('Extracted file content', '');
  expect(apply).not.toHaveBeenCalled();
  expect(result.current.status).toBe('AI generation is not configured.');
});

it('fills an empty answer when regenerating from an already selected file', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    answerText: 'Recovered scanned answer', whatYouLearned: 'Recovered knowledge',
  }) }));
  const onAnswerExtracted = vi.fn();
  const { result } = renderHook(() => useLearningStatements('', '1', 'commercial', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, vi.fn(),
    { id: 'file-1', name: 'answer.pdf' }, onAnswerExtracted));
  await act(async () => { await result.current.generate(); });
  expect(onAnswerExtracted).toHaveBeenCalledWith('Recovered scanned answer', '');
});

it('keeps written statements when generation returns empty or whitespace-only fields', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ whatYouLearned: '', understood: '  ', gainedSkills: '\n' }) }));
  const apply = vi.fn();
  const { result } = renderHook(() => useLearningStatements('word '.repeat(120), '1', 'commercial', 'A', true,
    { whatYouLearned: 'Written knowledge', understood: 'Written understanding', gainedSkills: 'Written skills' }, apply));
  await act(async () => { await result.current.generate(); });
  expect(apply).not.toHaveBeenCalled();
  expect(result.current.status).toContain('existing answers have been kept');
});

it('shows an error when generation leaves all three learning boxes empty', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    whatYouLearned: '', understood: ' ', gainedSkills: '',
  }) }));
  const apply = vi.fn();
  const { result } = renderHook(() => useLearningStatements('word '.repeat(120), '1', 'commercial', 'A', true,
    { whatYouLearned: '', understood: '', gainedSkills: '' }, apply));
  await act(async () => { await result.current.generate(); });
  expect(apply).not.toHaveBeenCalled();
  expect(result.current.phase).toBe('error');
  expect(result.current.status).toContain('No learning statements could be drafted');
});

it('applies supported fields while retaining empty results and edits made during the request', async () => {
  let finish!: (value: unknown) => void;
  vi.stubGlobal('fetch', vi.fn(() => new Promise(resolve => { finish = resolve; })));
  const apply = vi.fn();
  const initial = { whatYouLearned: 'Written knowledge', understood: 'Written understanding', gainedSkills: 'Written skills' };
  const { result, rerender } = renderHook(({ current }) => useLearningStatements('word '.repeat(120), '1', 'apprenticeship', 'A', true, current, apply),
    { initialProps: { current: initial } });
  let pending!: Promise<void>;
  act(() => { pending = result.current.generate(); });
  rerender({ current: { ...initial, whatYouLearned: 'A newer manual edit' } });
  await act(async () => {
    finish({ ok: true, json: async () => ({ whatYouLearned: 'Outdated suggestion', understood: '', gainedSkills: 'Supported skills' }) });
    await pending;
  });
  expect(apply).toHaveBeenCalledWith({ gainedSkills: 'Supported skills' });
});
