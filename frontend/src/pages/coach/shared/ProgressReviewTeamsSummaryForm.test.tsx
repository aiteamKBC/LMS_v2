import { StrictMode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { coachFetch } from '@/lib/coachFetch';
import { noLinkedMeeting } from '@/test/reviewMeetingEvidence';
import { fetchAutomaticReviewSession, fetchReviewInstanceForm, generateMigratedTeamsSummary, saveProgressReviewSummary,
  saveReviewInstanceAnswers, uploadMigratedSummaryTranscript, type AutomaticReviewSession, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));
vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  fetchReviewInstanceForm: vi.fn(), generateMigratedTeamsSummary: vi.fn(), saveReviewInstanceAnswers: vi.fn(),
  saveProgressReviewSummary: vi.fn(), uploadMigratedSummaryTranscript: vi.fn(),
  fetchMigratedReviewIntelligence: vi.fn().mockResolvedValue({ artifacts: [] }),
  fetchAutomaticReviewSession: vi.fn(),
  fetchPreviousReviewSession: vi.fn().mockResolvedValue({ session: null }),
}));
const identity = vi.hoisted(() => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => identity }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn().mockResolvedValue({ events: [] }),
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });
beforeEach(() => {
  vi.mocked(coachFetch).mockReset().mockImplementation(noLinkedMeeting);
  vi.mocked(fetchAutomaticReviewSession).mockReset().mockResolvedValue({ session: null });
  vi.mocked(generateMigratedTeamsSummary).mockReset();
  vi.mocked(saveProgressReviewSummary).mockReset();
  vi.mocked(uploadMigratedSummaryTranscript).mockReset();
  identity.isViewingAsCoach = false;
});

function fixture(status: 'scheduled' | 'in-progress' | 'awaiting-signature' | 'completed' = 'in-progress'): ReviewInstanceFormDefinition {
  const signed = status === 'awaiting-signature' || status === 'completed';
  return {
    source: 'aptem', migratedForm: true, readOnly: signed, localStatus: status, answerVersion: 'v1', reviewRevision: 0,
    instance: { id: 'imported-review:synthetic', reviewTemplateId: 'pr', learnerId: 1, programmeId: 'p',
      occurrenceNumber: 1, status, targetDate: '2026-12-08', startedAt: null, completedAt: null },
    template: { id: 'pr', name: 'Progress Review', reviewTypeCode: 'aptem_progress_review',
      signatures: { advisor: false, participant: false, employer: false, referrer: false },
      visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
      recurrence: { interval: 3, unit: 'months' }, notifications: {}, allowEditingPriorDays: 0 },
    sections: [{ id: 'summary-section', title: 'Meeting Summary', estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [
      { id: 'summary', title: 'Meeting Summary', fieldType: 'text_multiline', required: true,
        answer: signed ? 'Answers read by the signers.' : '', displayOrder: 1, configuration: { semanticKey: 'meeting_summary', migrated: true } },
    ] }],
    summaryBinding: { fieldKey: 'summary' },
    progressReviewCompletion: { enabled: true, summaryFieldId: 'summary',
      stage: status === 'completed' ? 'completed' : signed ? 'awaiting-signatures' : 'preparing', canAddSummary: signed,
      signatureNotice: 'Your signature confirms the answers in the form.' },
    signatures: { advisor: { required: false, signed: false }, participant: { required: signed, signed: status === 'completed' },
      employer: { required: false, signed: false }, referrer: { required: false, signed: false } }, manualOverride: null,
  };
}

function open(definition: ReviewInstanceFormDefinition) {
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onClose = vi.fn();
  render(<StrictMode><QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId={definition.instance.id} onClose={onClose} presentation="page" /></MemoryRouter></QueryClientProvider></StrictMode>);
  return onClose;
}

const additionName = 'Meeting Summary addition';
const approveName = 'Approve summary addition';
const automaticDraft: AutomaticReviewSession = { state: 'checked', poll: false, draft: {
  text: 'The learner agreed to bring two examples.', generatedAt: '2026-12-16T10:30:00Z', truncated: false,
} };

it('keeps the draft and retries the same review when the linked evidence read fails', async () => {
  const definition = fixture();
  vi.mocked(coachFetch).mockImplementation(async () => new Response(null, { status: 503 }));
  open(definition);
  expect(await screen.findByRole('alert')).toHaveTextContent('Linked Teams evidence could not be loaded.');
  const draft = screen.getByRole('textbox', { name: /Meeting Summary/ });
  fireEvent.change(draft, { target: { value: 'Keep my draft' } });
  vi.mocked(coachFetch).mockImplementation(noLinkedMeeting);
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  expect(coachFetch).toHaveBeenLastCalledWith(
    `/coach_api/coach/review-meeting-evidence?instanceId=${encodeURIComponent(definition.instance.id)}`,
    expect.objectContaining({ cache: 'no-store' }),
  );
  expect(draft).toHaveValue('Keep my draft');
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});

it.each(['scheduled', 'in-progress'] as const)('generates from the linked source in the %s form in one click', async status => {
  const definition = fixture(status);
  vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2',
    reviewAnswers: { summary: 'Saved source summary' }, summaryBinding: { fieldKey: 'summary',
      answer: 'Saved source summary', suggestionText: 'Saved source summary', generationStatus: 'ready', status: 'populated' } });
  open(definition);
  const button = await screen.findByRole('button', { name: 'Generate from Teams' });
  expect(button).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Upload Transcript' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Paste Transcript' })).toBeEnabled();
  expect(generateMigratedTeamsSummary).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Generate from Quality' })).not.toBeInTheDocument();
  fireEvent.click(button);
  await waitFor(() => expect(generateMigratedTeamsSummary).toHaveBeenCalledOnce());
  expect(vi.mocked(generateMigratedTeamsSummary).mock.calls[0].slice(0, 3)).toEqual([definition.instance.id, 'v1', 0]);
  await waitFor(() => expect(screen.getByRole('textbox', { name: /Meeting Summary/ })).toHaveValue('Saved source summary'));
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
});

it('shows the automatic draft in the completed form and saves only the approved dated addition', async () => {
  const data = fixture('completed');
  vi.mocked(fetchAutomaticReviewSession).mockResolvedValue({ session: automaticDraft });
  vi.mocked(saveProgressReviewSummary).mockResolvedValue({ ...data, answerVersion: 'v2', progressReviewCompletion: {
    ...data.progressReviewCompletion!, canAddSummary: false, addendum: {
      text: automaticDraft.draft!.text, savedAt: '2026-12-16T10:35:00Z', savedBy: 'coach@example.test',
    },
  } });
  open(data);
  const useDraft = await screen.findByRole('button', { name: 'Use draft in Meeting Summary' });
  const input = screen.getByRole('textbox', { name: additionName });
  expect(input).toHaveValue('');
  expect(screen.getByText('Answers read by the signers.')).toBeVisible();
  fireEvent.click(useDraft);
  expect(input).toHaveValue(automaticDraft.draft?.text);
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
  expect(generateMigratedTeamsSummary).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: approveName }));
  expect(await screen.findByRole('region', { name: 'Approved Meeting Summary addition' })).toHaveTextContent(automaticDraft.draft!.text);
  expect(saveProgressReviewSummary).toHaveBeenCalledExactlyOnceWith(data.instance.id, automaticDraft.draft!.text, 'v1', 0);
  expect(screen.getByText('Answers read by the signers.')).toBeVisible();
});

it('keeps the coach’s text when the automatic draft arrives', async () => {
  let publish!: (value: { session: AutomaticReviewSession }) => void;
  vi.mocked(fetchAutomaticReviewSession).mockReturnValue(new Promise(resolve => { publish = resolve; }));
  open(fixture('completed'));
  const input = await screen.findByRole('textbox', { name: additionName });
  fireEvent.change(input, { target: { value: 'Existing coach text.' } });
  publish({ session: automaticDraft });
  await screen.findByText('Review suggested summary');
  expect(input).toHaveValue('Existing coach text.');
  expect(screen.queryByRole('button', { name: 'Use draft in Meeting Summary' })).not.toBeInTheDocument();
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
});

it('uses a linked Quality transcript for an addition while signatures are still pending', async () => {
  const data = fixture('awaiting-signature');
  vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2', reviewAnswers: {
    summary: 'Answers read by the signers.',
  }, summaryBinding: { fieldKey: 'summary', suggestionText: 'Summary from saved Quality transcript',
    generationStatus: 'ready', replacementAvailable: true, suggestionSource: 'quality_transcript' } });
  open(data);
  fireEvent.click(await screen.findByRole('button', { name: 'Generate from Teams' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: additionName })).toHaveValue('Summary from saved Quality transcript'));
  expect(generateMigratedTeamsSummary).toHaveBeenCalledExactlyOnceWith(data.instance.id, 'v1', 0, undefined);
  expect(screen.getByText('0 of 1 required signatures saved')).toBeVisible();
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
});

it('allows pasted or uploaded transcripts with no booking and protects the coach’s unsaved changes', async () => {
  const data = fixture('awaiting-signature');
  vi.mocked(uploadMigratedSummaryTranscript).mockResolvedValue({ artifacts: [], answerVersion: 'v2', reviewAnswers: {},
    summaryBinding: { fieldKey: 'summary', suggestionText: 'AI draft', replacementAvailable: true, generationStatus: 'ready' } });
  const onClose = open(data);
  const input = await screen.findByRole('textbox', { name: additionName });
  fireEvent.change(input, { target: { value: 'Coach’s own draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Paste Transcript' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Transcript text' }), { target: { value: 'Learner: I will submit evidence.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Stay on this review' }));
  fireEvent.click(screen.getByRole('button', { name: 'Generate from pasted transcript' }));
  await waitFor(() => expect(uploadMigratedSummaryTranscript).toHaveBeenCalledOnce());
  expect(vi.mocked(uploadMigratedSummaryTranscript).mock.calls[0][1].name).toBe('manual-transcript.txt');
  expect(screen.getByRole('button', { name: 'Upload Transcript' })).toBeEnabled();
  expect(input).toHaveValue('Coach’s own draft');
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
});

it.each(['No saved transcript is available.', 'Generation failed'])('keeps the form draft when %s', async reason => {
  if (reason === 'Generation failed') {
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2', reviewAnswers: {},
      summaryBinding: { fieldKey: 'summary', suggestionText: 'Old AI text', generationStatus: 'failed' } });
  } else {
    vi.mocked(generateMigratedTeamsSummary).mockRejectedValue(new Error(reason));
  }
  open(fixture('awaiting-signature'));
  const input = await screen.findByRole('textbox', { name: additionName });
  fireEvent.change(input, { target: { value: 'Coach draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(reason === 'Generation failed' ? /could not be generated/ : reason);
  expect(input).toHaveValue('Coach draft');
  expect(saveProgressReviewSummary).not.toHaveBeenCalled();
});

it('keeps text on a save conflict and lets the coach refresh the same revision', async () => {
  const data = fixture('completed');
  vi.mocked(saveProgressReviewSummary).mockRejectedValueOnce(new Error('This review changed.')).mockResolvedValue({ ...data, answerVersion: 'v4' });
  open(data);
  const input = await screen.findByRole('textbox', { name: additionName });
  fireEvent.change(input, { target: { value: 'Unsaved text' } });
  fireEvent.click(screen.getByRole('button', { name: approveName }));
  expect(await screen.findByRole('alert')).toHaveTextContent('This review changed.');
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...data, answerVersion: 'v3' });
  fireEvent.click(screen.getByRole('button', { name: 'Refresh review (keep my text)' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Refresh review (keep my text)' })).not.toBeInTheDocument());
  expect(input).toHaveValue('Unsaved text');
  fireEvent.click(screen.getByRole('button', { name: approveName }));
  await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenLastCalledWith(data.instance.id, 'Unsaved text', 'v3', 0));
});

it.each(['historical', 'view-as', 'preview'])('keeps the signed summary read-only for %s forms', async kind => {
  const data = fixture('completed');
  if (kind === 'historical') delete data.progressReviewCompletion;
  if (kind === 'view-as') identity.isViewingAsCoach = true;
  if (kind === 'preview') data.previewOnly = true;
  open(data);
  if (kind === 'historical') {
    expect(await screen.findByRole('textbox', { name: 'Meeting Summary' })).toBeDisabled();
  } else {
    expect(await screen.findByText('Answers read by the signers.')).toBeVisible();
    expect(screen.queryByRole('textbox', { name: 'Meeting Summary' })).not.toBeInTheDocument();
  }
  expect(screen.queryByRole('textbox', { name: additionName })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Generate from Teams' })).not.toBeInTheDocument();
});
