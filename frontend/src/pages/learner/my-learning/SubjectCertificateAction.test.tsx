import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { SubjectCertificateAction, type Subject, type SubjectEntry } from './SubjectWorkspace';
import { clearAllCachedResources } from '@/api/cachedRequest';

const template = { id: 1, version: 1, title: 'Synthetic award', minimumProgress: 100, requireFinalTest: false };
const activity = (id: string, type: string, required: boolean, completed: boolean): SubjectEntry => ({
  id, title: id, category: type, completed, position: 0, schedule: { date: null, month: 'undated' },
  native: { title: id, componentId: id, type, isQuiz: type === 'quiz', expectedOtjh: required ? 1 : 0 },
});
afterEach(() => { cleanup(); clearAllCachedResources(); localStorage.clear(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each(['commercial', 'apprenticeship'])('Tab View keeps required work gated and issues after completion with incomplete optional work (%s)', async kind => {
  const subject: Subject = { id: 'current:M1', title: 'Synthetic module', source: 'current', activities: [
    activity('READING', 'reading', true, true), activity('QUIZ', 'quiz', true, false),
    activity('CASE', 'reading', true, true), activity('LIVE', 'live_session', true, true),
    activity('OPTIONAL', 'reading', false, false), activity('BANK', 'quiz', false, false),
  ] };
  const fetcher = vi.fn(async () => new Response(JSON.stringify({ issued: true,
    certificate: { verificationUrl: '/verify-certificate/synthetic' } })));
  vi.stubGlobal('fetch', fetcher);
  const replace = vi.fn();
  vi.spyOn(window, 'open').mockReturnValue({ document: { title: '', body: { innerHTML: '' } },
    location: { replace }, close: vi.fn() } as unknown as Window);
  const renderAction = (value: Subject) => <MemoryRouter><SubjectCertificateAction subject={value}
    template={template} csrfToken="synthetic-csrf" kind={kind} learnerId="7" /></MemoryRouter>;
  const page = render(renderAction(subject));
  expect(screen.queryByRole('button', { name: /certificate/i })).toBeNull();
  expect(fetcher).not.toHaveBeenCalled();
  const complete = { ...subject, activities: subject.activities.map(row => row.id === 'QUIZ' ? { ...row, completed: true } : row) };
  page.rerender(renderAction(complete));
  fireEvent.click(screen.getByRole('button', { name: 'Get certificate' }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/verify-certificate/synthetic'));
  expect(fetcher).toHaveBeenCalledWith(`/learner_api/certificates/${kind}/7/modules/current%3AM1/issue/`, expect.objectContaining({
    method: 'POST', headers: expect.objectContaining({ 'X-CSRFToken': 'synthetic-csrf' }),
  }));
  expect(complete.activities.filter(row => !row.completed).map(row => row.id)).toEqual(['OPTIONAL', 'BANK']);
});
