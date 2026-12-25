vi.mock('@/api/extraActivities', () => ({ useExtraActivities: () => ({ activities: [], loading: false, error: '', refresh: vi.fn() }) }));
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AssignmentSubmissionWizard } from './AssignmentSubmissionWizard';
import { checkMonthlyAssignment, emptyMonthlyAssignment } from '@/api/monthlyAssignment';
import { loadLearningReflectionSubmission, saveLearningReflectionSubmission } from '@/api/reflectionSubmission';
import { fetchLearnerCalendarEvents, type LearnerCalendarEvent } from '@/api/learnerCalendar';
import { loadAssignmentTopicStates } from '@/api/assignmentTopics';

vi.mock('./page', () => ({ InlineAttachmentPreview: ({ url }: { url: string }) => <div data-testid="question-preview" data-url={url}>Question preview</div> }));

vi.mock('@/api/reflectionSubmission', () => ({
  loadLearningReflectionSubmission: vi.fn(), saveLearningReflectionSubmission: vi.fn(),
}));
vi.mock('@/components/feature/AssignmentEvidence', () => ({ AssignmentEvidence: ({ onRemoved }: { onRemoved?: (id: string) => void }) => <div>Evidence uploader<button onClick={() => onRemoved?.('new-file')}>Delete mistaken upload</button></div> }));
vi.mock('./AssignmentAnswerUpload', () => ({ AssignmentAnswerUpload: ({ onSelected, selected, onTextRead }: { onSelected: (file: { id: string; name: string }) => void; selected?: { name: string }; onTextRead: (text: string) => boolean }) => <div>
  <button type="button" onClick={() => onSelected({ id: 'answer-1', name: 'Work.pdf' })}>Upload answer file</button>
  <button type="button" onClick={() => onTextRead('Imported answer point. '.repeat(40))}>Read answer text</button>
  <button type="button" onClick={() => onTextRead('TEST ONLY imported answer.')}>Read short answer</button>
  {selected && <span>Selected answer: {selected.name}</span>}
</div> }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn().mockResolvedValue({ ksbs: [], activityFeed: [] }) }));
vi.mock('@/api/learnerCalendar', () => ({ fetchLearnerCalendarEvents: vi.fn().mockResolvedValue({ events: [], bookingCalendar: { coveredYears: [2026], bankHolidays: [] } }), bookLearnerCalendarSession: vi.fn(), fetchLearnerMeetingArtifacts: vi.fn().mockResolvedValue({ artifacts: [] }), learnerMeetingArtifactContentUrl: vi.fn() }));
vi.mock('@/api/assignmentTopics', () => ({ loadAssignmentTopicStates: vi.fn().mockResolvedValue([]) }));
vi.mock('@/api/reviewHistory', () => ({ fetchReviewHistory: vi.fn().mockResolvedValue({ learnerId: null, category: 'monthly-coaching', reviews: [] }) }));
vi.mock('@/api/monthlyAssignment', async importOriginal => ({ ...await importOriginal<typeof import('@/api/monthlyAssignment')>(), checkMonthlyAssignment: vi.fn() }));

const props = {
  kind: 'commercial' as const, learnerId: '1', learnerName: 'Learner', programmeName: 'Programme',
  componentId: 'COMP-1', title: 'Monthly assignment', moduleTitle: 'Module', weekTitle: 'Week 1',
  plannedOtjh: 2, questionText: 'Describe your work.', ksbMappings: [], evidenceFiles: [], evidenceDetails: {},
  timeSeconds: 28800, timeControl: <div>Automatic timer</div>, submittingProgress: false,
  onEvidenceChanged: vi.fn(), onRestoreTime: vi.fn(), onSubmitProgress: vi.fn().mockResolvedValue(undefined),
};

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(null);
  vi.mocked(saveLearningReflectionSubmission).mockResolvedValue({ id: 'submission-1', status: 'draft' });
  vi.mocked(checkMonthlyAssignment).mockResolvedValue(['answer', 'learning', 'evidence', 'ksbs', 'planned', 'declarations', 'hours', 'reflection', 'benefit', 'impact', 'action', 'meeting', 'presentation'].map(key => ({ key, label: `Check ${key}`, passed: true })));
});
afterEach(async () => {
  cleanup();
  await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

async function enterTopicTime() {
  fireEvent.click(await screen.findByRole('button', { name: /KSBs & hours claimed/ }));
  fireEvent.change(screen.getByLabelText('Topic 1'), { target: { value: 'Research' } });
  fireEvent.change(screen.getByLabelText('Hours 1'), { target: { value: '3.5' } });
  const month = (screen.getByLabelText('Submission month') as HTMLInputElement).value;
  await waitFor(() => expect(screen.getByRole('button', { name: 'Date 1' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Date 1' }));
  fireEvent.click(screen.getByRole('button', { name: `${month}-15` }));
}

it.each(['commercial', 'apprenticeship'] as const)('saves the imported %s answer without an evidence file or AI success', async kind => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, json: async () => ({ error: 'AI unavailable' }) }));
  render(<AssignmentSubmissionWizard {...props} kind={kind} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Read answer text' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: /Your answer/ })).toHaveValue('Imported answer point. '.repeat(40)));
  await screen.findByText('AI unavailable');
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
    assignmentAnswer: 'Imported answer point. '.repeat(40), submissionMode: 'draft',
  })));
  const saved = vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)![0];
  expect(saved.monthlyAssignment?.answerFile).toBeUndefined();
});

it('imports short text without requiring learning statement generation', async () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  render(<AssignmentSubmissionWizard {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Read short answer' }));
  expect(screen.getByRole('textbox', { name: /Your answer/ })).toHaveValue('TEST ONLY imported answer.');
  expect(fetch).not.toHaveBeenCalled();
});

it('preserves typed work when importing a replacement is cancelled', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  render(<AssignmentSubmissionWizard {...props} />);
  const answer = await screen.findByRole('textbox', { name: /Your answer/ });
  fireEvent.change(answer, { target: { value: 'My existing answer.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Read short answer' }));
  expect(answer).toHaveValue('My existing answer.');
  expect(confirm).toHaveBeenCalled();
  confirm.mockRestore();
});

const learningDeclarations = [
  /I have reviewed the planned hours/,
  /This activity developed new knowledge/,
  /This activity developed new skills or behaviours/,
  /If I include evidence, my employer accepts sharing/,
];

function confirmLearning() {
  for (const name of learningDeclarations) fireEvent.click(screen.getByRole('checkbox', { name }));
}

it.each(['commercial', 'apprenticeship'] as const)('submits %s assignment hours directly without time confirmation', async kind => {
  render(<AssignmentSubmissionWizard {...props} kind={kind} initialMonth="2026-10" />);
  await enterTopicTime();
  fireEvent.change(screen.getByLabelText('Hours 1'), { target: { value: '8' } });
  confirmLearning();
  fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  await screen.findByText('Submission preview');
  expect(props.onSubmitProgress).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ timeTakenSeconds: 28800, timeEntrySource: 'input' }));
  expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0]).toMatchObject({
    actualTimeHours: '8', plannedOtjh: '2',
    monthlyAssignment: { timeEntries: [{ topic: 'Research', hours: '8', date: '2026-10-15' }] },
  });
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
});

it.each(['commercial', 'apprenticeship'] as const)('fills the %s answer and statements after an answer file upload', async kind => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    answerText: 'Readable content from the uploaded assignment.',
    whatYouLearned: 'Draft knowledge', understood: 'Draft understanding', gainedSkills: 'Draft skills',
  }) }));
  vi.mocked(checkMonthlyAssignment).mockResolvedValue(['answer', 'learning', 'evidence', 'ksbs', 'planned', 'declarations', 'hours', 'reflection', 'benefit', 'impact', 'action', 'meeting', 'presentation']
    .map(key => ({ key, label: `Complete ${key}`, passed: key !== 'learning' })));
  render(<AssignmentSubmissionWizard {...props} kind={kind} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Upload answer file' }));
  expect(screen.getByText('Selected answer: Work.pdf')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('textbox', { name: /Your answer/ })).toHaveValue('Readable content from the uploaded assignment.'));
  expect(screen.getByRole('textbox', { name: /I learned/ })).toHaveValue('Draft knowledge');
  expect(screen.getByRole('textbox', { name: /I understood/ })).toHaveValue('Draft understanding');
  expect(screen.getByRole('textbox', { name: /I gained skills/ })).toHaveValue('Draft skills');
  await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await screen.findByText('Step 2 of 8 — Evidence & cross-referencing');
  expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
    assignmentAnswer: 'Readable content from the uploaded assignment.', monthlyAssignment: expect.objectContaining({ answerFile: { id: 'answer-1', name: 'Work.pdf' } }),
  }));
});

it('shows a retry beside the learning boxes after an uploaded answer fails to generate', async () => {
  const extracted = 'file word '.repeat(60);
  const fetch = vi.fn()
    .mockResolvedValueOnce({ ok: false, json: async () => ({ error: 'AI generation is unavailable.', answerText: extracted }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      whatYouLearned: 'Draft knowledge', understood: 'Draft understanding', gainedSkills: 'Draft skills',
    }) });
  vi.stubGlobal('fetch', fetch);
  render(<AssignmentSubmissionWizard {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Upload answer file' }));
  const section = screen.getByText('Your learning statements').closest('section')!;
  expect(await within(section).findByRole('alert')).toHaveTextContent('AI generation is unavailable.');
  fireEvent.click(within(section).getByRole('button', { name: 'Generate learning statements' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: /I learned/ })).toHaveValue('Draft knowledge'));
  expect(screen.getByRole('textbox', { name: /I understood/ })).toHaveValue('Draft understanding');
  expect(screen.getByRole('textbox', { name: /I gained skills/ })).toHaveValue('Draft skills');
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ text: extracted });
});

it('allows the next tab while file text and statements are still being prepared', async () => {
  let finish!: (value: unknown) => void;
  const fetch = vi.fn(() => new Promise(resolve => { finish = resolve; }));
  vi.stubGlobal('fetch', fetch);
  render(<AssignmentSubmissionWizard {...props} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Upload answer file' }));
  await waitFor(() => expect(fetch).toHaveBeenCalledWith('/learner_api/reflection/learning-statements/', expect.any(Object)));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await screen.findByText('Step 2 of 8 — Evidence & cross-referencing');
  await act(async () => {
    finish({ ok: true, json: async () => ({ answerText: 'Extracted while on Evidence',
      whatYouLearned: 'Knowledge from file', understood: 'Understanding from file', gainedSkills: 'Skills from file' }) });
  });
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(screen.getByRole('textbox', { name: /Your answer/ })).toHaveValue('Extracted while on Evidence');
  expect(screen.getByRole('textbox', { name: /I learned/ })).toHaveValue('Knowledge from file');
});

it('submits saved manual assignment time without a detailed time table or confirmation', async () => {
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
    status: 'draft', actualTimeHours: '8.5', assignmentTimeSource: 'input',
    monthlyAssignment: {
      ...emptyMonthlyAssignment([], '2026-10'), step: 7, timeEntries: undefined,
      plannedReviewed: true, newKnowledge: true, newSkills: true, sharingConsent: true,
    },
  } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
  render(<AssignmentSubmissionWizard {...props} timeSeconds={30600} timeSource="input" />);
  await screen.findByRole('button', { name: 'Run quality checks' });
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  await screen.findByText('Submission preview');
  expect(props.onSubmitProgress).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ timeTakenSeconds: 30600, timeEntrySource: 'input' }));
  expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].actualTimeHours).toBe('8.5');
});
describe('monthly assignment drafts', () => {
  it('excludes a removed old version from the revised draft without deleting its history', async () => {
    const monthly = emptyMonthlyAssignment([], '2026-10');
    monthly.evidence = [{ id: 'old-file', name: 'Old.pdf', points: '' }, { id: 'new-file', name: 'New.pdf', points: '' }];
    monthly.claims = [{ code: 'K1', explanation: 'Evidence explanation', evidenceIds: ['old-file', 'new-file'] }];
    const history = [{ number: 1, status: 'rejected', answer: 'Original', coachFeedback: 'Revise', submittedAt: null, reviewedAt: null, reviewedBy: 'Coach' }];
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({ status: 'rejected', monthlyAssignment: monthly, submissionAttempts: history } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    render(<AssignmentSubmissionWizard {...props} evidenceFiles={[
      { id: 'old-file', filename: 'Old.pdf', status: 'approved', sizeBytes: 12, canDelete: false },
      { id: 'new-file', filename: 'New.pdf', status: 'approved', sizeBytes: 12, canDelete: true },
    ] as import('@/api/evidence').EvidenceRecord[]} />);
    fireEvent.click(await screen.findByRole('button', { name: /Evidence & cross-referencing/ }));
    const old = screen.getByRole('heading', { name: 'Old.pdf' }).closest('article')!;
    fireEvent.click(within(old).getByRole('button', { name: 'Remove from submission' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
      evidenceFiles: ['New.pdf'], monthlyAssignment: expect.objectContaining({
        evidence: [{ id: 'new-file', name: 'New.pdf', points: '' }],
        claims: [expect.objectContaining({ evidenceIds: ['new-file'] })],
      }),
    })));
    expect(screen.getByText('Original')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Delete mistaken upload' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenLastCalledWith(expect.objectContaining({
      evidenceFiles: [], monthlyAssignment: expect.objectContaining({ evidence: [], claims: [expect.objectContaining({ evidenceIds: [] })] }),
    })));
  });

  it('keeps a partially accepted topic locked and shows the question it answered', async () => {
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
      status: 'partial', assignmentTopicId: '2', assignmentQuestion: 'The original Topic 2 question.',
      assignmentAnswer: 'The submitted topic answer.',
      monthlyAssignment: emptyMonthlyAssignment([], '2026-10'),
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    render(<AssignmentSubmissionWizard {...props} assignmentTopicId="2" questionText="A later edited question." onShowInstructions={vi.fn()} />);
    await screen.findByDisplayValue('The submitted topic answer.');
    expect(screen.queryByRole('region', { name: 'Assignment question' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Impact & employer benefit/ }));
    await userEvent.click(screen.getByText('Assignment brief & instructions'));
    expect(within(screen.getByRole('region', { name: 'Assignment question' })).getByText('The original Topic 2 question.')).toBeVisible();
    expect(screen.queryByText('A later edited question.')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '1 Instructions' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: /2\s*Assignment answer/ }));
    expect(screen.getByLabelText(/Your answer \(/)).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Save draft' })).not.toBeInTheDocument();
    cleanup();
    expect(saveLearningReflectionSubmission).not.toHaveBeenCalled();
  });

  it('uses a server exemption on a resumed assignment without bypassing presentation or final checks', async () => {
    const monthly = { ...emptyMonthlyAssignment([], '2026-09'), step: 6,
      plannedReviewed: true, newKnowledge: true, newSkills: true, sharingConsent: true,
      timeEntries: [{ topic: 'Research', hours: '2', date: '2026-09-15' }],
      uploadedPresentation: { id: 'slides', name: 'Report.pptx' } };
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValueOnce({
      status: 'draft', monthlyAssignment: monthly,
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    const checks = ['answer', 'learning', 'evidence', 'ksbs', 'planned', 'declarations', 'hours',
      'reflection', 'benefit', 'impact', 'action', 'meeting', 'presentation'].map(key => ({
      key, label: `Check ${key}`, passed: key !== 'presentation', exempt: key === 'meeting',
    }));
    vi.mocked(checkMonthlyAssignment).mockResolvedValue(checks);
    render(<AssignmentSubmissionWizard {...props} initialMonth="2026-09" />);
    expect(await screen.findByText(/No coaching booking is required for this assignment/)).toBeVisible();
    expect(screen.getByText('Step 7 of 8 — Presentation')).toBeVisible();
    expect(screen.getByText('Report.pptx')).toBeVisible();
    expect(screen.getByRole('button', { name: /^Next/ })).toBeDisabled();
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
    vi.mocked(checkMonthlyAssignment).mockResolvedValue(checks.map(c => ({ ...c, passed: true })));
    fireEvent.click(screen.getByRole('checkbox', { name: /I have reviewed the slides/ }));
    await waitFor(() => expect(screen.getByRole('button', { name: /^Next/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /^Next/ }));
    expect(await screen.findByText('Step 8 of 8 — Quality checks')).toBeVisible();
    expect(screen.getByText(/No coaching booking is required for this assignment/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
    await waitFor(() => expect(props.onSubmitProgress).toHaveBeenCalledTimes(1));
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].monthlyAssignment).toMatchObject({
      meetingKey: '', presentationReviewed: true, uploadedPresentation: monthly.uploadedPresentation,
    });
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
  });

  it('shows the personal booking exemption while keeping presentation and validation', async () => {
    render(<AssignmentSubmissionWizard {...props} learnerId="pl.7.study.MOD-A" />);
    fireEvent.click(await screen.findByRole('button', { name: /Presentation/ }));
    expect(screen.getByText('Step 7 of 8 — Presentation')).toBeVisible();
    expect(screen.getByText(/Coaching booking is not required for personal learning/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Export PowerPoint (.pptx)' })).toBeVisible();
    // Presentation is Step 7; the separate final quality-check step remains required.
    fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
    expect(screen.getByText('Step 8 of 8 — Quality checks')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Run quality checks' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
  });

  it('keeps the normal coaching step when previewing the learner experience', async () => {
    render(<AssignmentSubmissionWizard {...props} learnerId="pl.7.preview.MOD-A" />);
    fireEvent.click(await screen.findByRole('button', { name: /Coaching & presentation/ }));
    expect(screen.getByText(/Preview does not create coaching bookings/)).toBeVisible();
    expect(screen.queryByText(/Coaching booking is not required/)).not.toBeInTheDocument();
    expect(fetchLearnerCalendarEvents).not.toHaveBeenCalled();
  });

  describe.each([
    ['commercial', false], ['commercial', true],
    ['apprenticeship', false], ['apprenticeship', true],
  ] as const)('quality navigation for %s learners (passed: %s)', (kind, passed) => {
    const destinations = [
      ['answer', 1, /Your answer/], ['learning', 1, /Your learning statements/],
      ['evidence', 2, /Evidence & cross-referencing/], ['ksbs', 3, /Your KSB claims/],
      ['planned', 3, /reviewed the planned hours/], ['declarations', 3, /developed new knowledge/],
      ['hours', 3, /Your learning time/], ['reflection', 4, /Reflect on your LMS activities/],
      ['benefit', 5, /employer has benefited/], ['impact', 5, /Impact on your career/],
      ['action', 6, /Your action plan for next month/], ['meeting', 7, /Coaching & presentation/],
      ['presentation', 7, /Prepare your presentation/],
    ] as const;
    it.each(destinations)('opens %s in step %s and preserves answers', async (key, stepNumber, text) => {
      // Keep automatic draft generation local while exercising the real step UI.
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }));
      vi.mocked(checkMonthlyAssignment).mockResolvedValue(destinations.map(([key]) => ({ key, label: `Review ${key}`, passed })));
      render(<AssignmentSubmissionWizard {...props} kind={kind} />);
      fireEvent.change(await screen.findByLabelText(/Your answer \(/), { target: { value: 'My unfinished answer stays here.' } });
      const user = userEvent.setup();
      fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
      fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
      const button = await screen.findByRole('button', { name: new RegExp(`Review ${key}.*Go to Step ${stepNumber}`) });
      expect(button).toHaveClass(passed ? 'bg-emerald-50' : 'bg-amber-50');
      button.focus();
      await user.keyboard(key === 'learning' ? ' ' : '{Enter}');
      expect(screen.getByText(new RegExp(`Step ${stepNumber} of 8`))).toBeInTheDocument();
      expect(document.activeElement).toHaveTextContent(text);
      expect(document.activeElement).toHaveAttribute('data-quality-target', key);
      fireEvent.click(screen.getByRole('button', { name: /Assignment answer/ }));
      expect(screen.getByLabelText(/Your answer \(/)).toHaveValue('My unfinished answer stays here.');
      expect(props.onSubmitProgress).not.toHaveBeenCalled();
    });
  });

  it('hides the repeated brief on answer and KSB tabs and preserves instructions on other steps', async () => {
    const onShowInstructions = vi.fn();
    render(<AssignmentSubmissionWizard {...props} assignmentTopicId="1" instructionsHtml="<p>Use the <strong>STAR</strong> format.</p>"
      questionFileUrl="/brief.pdf" questionFileName="brief.pdf" questionFiles={[{ url: '/guidance.pdf', fileName: 'guidance.pdf' }]}
      resourceLinks={[{ label: 'Reading list', url: 'https://example.test/reading' }]} onShowInstructions={onShowInstructions} />);
    await screen.findByRole('button', { name: /2\s*Assignment answer/ });
    expect(screen.queryByRole('region', { name: 'Assignment question' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Instructions' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Resources' })).toBeNull();
    expect(screen.getByLabelText(/Your answer \(/)).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Assignment attachment' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Download file' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /KSBs & hours claimed/ }));
    expect(screen.queryByText('Assignment brief & instructions')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Assignment question' })).toBeNull();
    expect(screen.getByLabelText('Topic 1')).toBeVisible();
    fireEvent.click(await screen.findByRole('button', { name: /Impact & employer benefit/ }));
    expect(screen.getByText(/Step 6 of 9/)).toBeVisible();
    const brief = screen.getByText('Assignment brief & instructions').closest('details')!;
    expect(brief).not.toHaveAttribute('open');
    await userEvent.click(within(brief).getByText('Assignment brief & instructions'));
    expect(brief).toHaveAttribute('open');
    expect(within(within(brief).getByRole('region', { name: 'Assignment question' })).getByText('Describe your work.')).toBeVisible();
    expect(within(brief).getByRole('region', { name: 'Instructions' })).toHaveTextContent('Use the STAR format.');
    expect(within(within(brief).getByRole('region', { name: 'Resources' })).getByRole('link', { name: /Reading list/ }))
      .toHaveAttribute('href', 'https://example.test/reading');
    await userEvent.click(within(brief).getByText('Assignment brief & instructions'));
    expect(brief).not.toHaveAttribute('open');
    const instructions = screen.getByRole('button', { name: '1 Instructions' });
    expect(instructions).toBeEnabled();
    fireEvent.click(instructions);
    expect(onShowInstructions).toHaveBeenCalledTimes(1);
  });

  it('shows no instructions or resources headings when an assignment has neither', async () => {
    render(<AssignmentSubmissionWizard {...props} />);
    await screen.findByText('Step 1 of 8 — Assignment answer');
    expect(screen.getByText('Assignment brief & instructions').closest('details')).not.toHaveAttribute('open');
    await userEvent.click(screen.getByText('Assignment brief & instructions'));
    expect(screen.getByRole('region', { name: 'Assignment question' })).toHaveTextContent('Describe your work.');
    expect(screen.queryByRole('region', { name: 'Instructions' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Resources' })).toBeNull();
    expect(screen.queryByRole('button', { name: '1 Instructions' })).toBeNull();
  });

  it('seeds a new submission with its Training Plan month', async () => {
    render(<AssignmentSubmissionWizard {...props} initialMonth="2026-03" />);
    await screen.findByText('Step 1 of 8 — Assignment answer');
    expect(screen.getByLabelText('Submission month')).toHaveValue('2026-03');
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
      monthlyAssignment: expect.objectContaining({ month: '2026-03' }),
    })));
  });

  it('preserves the saved month when opened from a different Training Plan month', async () => {
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({ status: 'draft',
      monthlyAssignment: emptyMonthlyAssignment([], '2026-04'),
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    render(<AssignmentSubmissionWizard {...props} initialMonth="2026-03" />);
    await screen.findByText('Step 1 of 8 — Assignment answer');
    expect(screen.getByLabelText('Submission month')).toHaveValue('2026-04');
  });

  it('renders HTML stored in a legacy question field and removes unsafe markup', async () => {
    render(<AssignmentSubmissionWizard {...props} questionText={'<span style="font-size:14px" onclick="alert(1)">What have you learned this month?</span><script>alert(1)</script>'} />);
    const question = await screen.findByText('What have you learned this month?');
    expect(question.tagName).toBe('SPAN');
    expect(question).toHaveStyle({ fontSize: '14px' });
    expect(question).not.toHaveAttribute('onclick');
    expect(question.parentElement?.querySelector('script')).toBeNull();
  });

  it('preserves plain question text with line breaks and comparison symbols', async () => {
    const text = 'Compare results: 2 < 3 and 5 > 4.\nExplain your findings.';
    render(<AssignmentSubmissionWizard {...props} questionText={text} />);
    await screen.findByLabelText(/Your answer \(/);
    expect(screen.getByText(/Compare results/).textContent).toBe(text);
    expect(screen.getByText(/Compare results/)).toHaveClass('whitespace-pre-line');
  });

  it('opens historical originals through their resolver and never saves the imported record', async () => {
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
      status: 'accepted', submissionOrigin: 'imported_legacy',
      monthlyAssignment: emptyMonthlyAssignment([], '2025-06'),
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    const file = { id: 'legacy:20128:file', filename: 'Original.pdf', status: 'approved', contentType: 'application/pdf',
      sizeBytes: 0, scanResult: null, sectionRef: 'COMP-1', uploadedAt: null, trainingPlanDetails: null };
    const resolveEvidenceUrl = vi.fn().mockResolvedValue('https://example.test/original');
    render(<AssignmentSubmissionWizard {...props} historicalReadOnly evidenceFiles={[file]} resolveEvidenceUrl={resolveEvidenceUrl}
      renderEvidencePreview={(record, url) => <a href={url}>{record.filename} preview</a>} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    expect(screen.getAllByText(/Not captured as a separate field/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByRole('button', { name: 'Preview' }).at(-1)!);
    expect(await screen.findByText('Original.pdf preview')).toHaveAttribute('href', 'https://example.test/original');
    expect(resolveEvidenceUrl).toHaveBeenCalledWith(file);
    cleanup();
    expect(saveLearningReflectionSubmission).not.toHaveBeenCalled();
  });
  it('blocks Next for an incomplete answer while allowing draft saving', async () => {
    vi.mocked(checkMonthlyAssignment).mockResolvedValue([{ key: 'answer', label: 'Assignment answer: at least 120 words', passed: false }, { key: 'learning', label: 'Learning statements: 20 words each', passed: false }]);
    render(<AssignmentSubmissionWizard {...props} />);
    await screen.findByText('Step 1 of 8 — Assignment answer');
    expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^Next/ }));
    await screen.findByText('Complete the following before selecting Next:');
    expect(screen.getByRole('button', { name: /^Next/ })).toBeDisabled();
    expect(screen.getByText('Step 1 of 8 — Assignment answer')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalled());
    const saved = vi.mocked(saveLearningReflectionSubmission).mock.calls[0][0];
    expect(saved.submissionMode).toBe('draft');
    expect(saved.monthlyAssignment?.version).toBe(2);
    expect(saved.assignmentAnswer).toBe('');
    expect(saved.actualTimeHours).toBe('');
    expect(saved.monthlyAssignment?.timeEntries).toEqual([]);
    expect(props.onSubmitProgress).not.toHaveBeenCalled();
  });

  it('restores the saved step, all monthly fields and time source', async () => {
    const monthly = { ...emptyMonthlyAssignment(['K1'], '2026-09'), step: 5, actionPlan: 'Continue learning next month.' };
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
      monthlyAssignment: monthly, status: 'draft', assignmentAnswer: 'Saved answer', whatYouLearned: 'Saved learning',
      actualTimeHours: '8', assignmentTimeSource: 'timer',
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    render(<AssignmentSubmissionWizard {...props} />);
    await screen.findByDisplayValue('Continue learning next month.');
    expect(screen.getByText('Step 6 of 8 — Action plan & EPA')).toBeInTheDocument();
    expect(props.onRestoreTime).toHaveBeenCalledWith(28800, 'timer');
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalled());
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls[0][0].monthlyAssignment).toEqual(monthly);
  });

  it('does not overwrite a saved assignment when loading fails', async () => {
    vi.mocked(loadLearningReflectionSubmission).mockRejectedValue(new Error('Server unavailable'));
    render(<AssignmentSubmissionWizard {...props} />);
    await screen.findByText('Server unavailable');
    expect(screen.getByRole('button', { name: 'Save draft' })).toBeDisabled();
    expect(screen.getByLabelText(/Your answer \(/)).toBeDisabled();
    cleanup();
    expect(saveLearningReflectionSubmission).not.toHaveBeenCalled();
  });

  it('makes preview available for submitted assignments without autosaving them', async () => {
    vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
      status: 'submitted_for_tutor_review', assignmentAnswer: 'Previously submitted answer',
      monthlyAssignment: emptyMonthlyAssignment([], '2026-09'), actualTimeHours: '8',
    } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
    render(<AssignmentSubmissionWizard {...props} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    expect(screen.getByText('Submission preview')).toBeInTheDocument();
    expect(screen.getAllByText('Previously submitted answer').length).toBeGreaterThan(0);
    cleanup();
    expect(saveLearningReflectionSubmission).not.toHaveBeenCalled();
  });

  it('flushes the last edit on in-app navigation instead of discarding the debounce', async () => {
    const view = render(<AssignmentSubmissionWizard {...props} />);
    const input = await screen.findByLabelText(/Your answer \(/);
    fireEvent.change(input, { target: { value: 'Last unsaved change' } });
    view.unmount();
    await act(async () => { await Promise.resolve(); });
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].assignmentAnswer).toBe('Last unsaved change');
  });

  it('recovers a newer tab-local draft without discarding its extra fields', async () => {
    sessionStorage.setItem('monthly-assignment-draft:commercial:1:COMP-1', JSON.stringify({ at: Date.now(), payload: {
      activityId: 'COMP-1', assignmentAnswer: 'Recovered answer', actualTimeHours: '7',
      monthlyAssignment: { ...emptyMonthlyAssignment([], '2026-09'), step: 5, actionPlan: 'Recovered action plan' },
    } }));
    render(<AssignmentSubmissionWizard {...props} />);
    await screen.findByDisplayValue('Recovered action plan');
    expect(screen.getByText(/Recovered your most recent unsaved changes/)).toBeInTheDocument();
  });

  it('waits for navigation saves before reopening the same assignment', async () => {
    let finish!: (value: { id: string; status: string }) => void;
    vi.mocked(saveLearningReflectionSubmission).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const first = render(<AssignmentSubmissionWizard {...props} />);
    fireEvent.change(await screen.findByLabelText(/Your answer \(/), { target: { value: 'My latest answer before navigation' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledOnce());
    first.unmount();
    render(<AssignmentSubmissionWizard {...props} />);
    await act(async () => { await Promise.resolve(); });
    expect(loadLearningReflectionSubmission).toHaveBeenCalledOnce();
    await act(async () => { finish({ id: 'submission-1', status: 'draft' }); });
    expect(await screen.findByLabelText(/Your answer \(/)).toHaveValue('My latest answer before navigation');
    expect(loadLearningReflectionSubmission).toHaveBeenLastCalledWith(expect.objectContaining({ activityId: 'COMP-1' }), { revalidate: true });
  });

  it('keeps the final draft with its original assignment when navigation changes the activity', async () => {
    const view = render(<AssignmentSubmissionWizard {...props} />);
    fireEvent.change(await screen.findByLabelText(/Your answer \(/), { target: { value: 'Answer for the first assignment' } });
    view.rerender(<AssignmentSubmissionWizard {...props} componentId="COMP-2" />);
    expect(await screen.findByLabelText(/Your answer \(/)).toHaveValue('');
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
      activityId: 'COMP-1', assignmentAnswer: 'Answer for the first assignment',
    })));
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.some(([draft]) =>
      draft.activityId === 'COMP-2' && draft.assignmentAnswer === 'Answer for the first assignment')).toBe(false);
  });

  it('does not claim newer edits are saved when an older save finishes', async () => {
    let finish!: (value: { id: string; status: string }) => void;
    vi.mocked(saveLearningReflectionSubmission).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    render(<AssignmentSubmissionWizard {...props} />);
    const input = await screen.findByLabelText(/Your answer \(/);
    fireEvent.change(input, { target: { value: 'First edit' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledOnce());
    fireEvent.change(input, { target: { value: 'Newer unsaved edit' } });
    await act(async () => { finish({ id: 'submission-1', status: 'draft' }); });
    expect(screen.queryByText('Draft saved')).not.toBeInTheDocument();
    expect(JSON.parse(sessionStorage.getItem('monthly-assignment-draft:commercial:1:COMP-1')!).payload.assignmentAnswer).toBe('Newer unsaved edit');
  });

  it('keeps submit locked until checking, then uses the atomic completion endpoint only', async () => {
    render(<AssignmentSubmissionWizard {...props} />);
    await enterTopicTime();
    confirmLearning();
    fireEvent.click(await screen.findByRole('button', { name: /Quality checks/ }));
    expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
    expect(props.onSubmitProgress).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await screen.findByText('Submission preview');
    expect(props.onSubmitProgress).toHaveBeenCalledOnce();
    expect(props.onSubmitProgress).toHaveBeenCalledWith(expect.objectContaining({ timeTakenSeconds: 12600, timeEntrySource: 'input' }));
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].actualTimeHours).toBe('3.5');
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].plannedOtjh).toBe('2');
    expect(props.onRestoreTime).toHaveBeenCalledWith(12600, 'input');
    expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.every(([payload]) => payload.submissionMode === 'draft')).toBe(true);
    expect(sessionStorage.getItem('monthly-assignment-draft:commercial:1:COMP-1')).toBeNull();
  });

  it('does not submit when the final validation returns an incomplete check set', async () => {
    render(<AssignmentSubmissionWizard {...props} />);
    await enterTopicTime();
    confirmLearning();
    fireEvent.click(await screen.findByRole('button', { name: /Quality checks/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).not.toBeDisabled());
    vi.mocked(checkMonthlyAssignment).mockResolvedValueOnce([]);
    fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
    expect(props.onSubmitProgress).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    await screen.findByText(/Complete the outstanding checks/);
    expect(props.onSubmitProgress).not.toHaveBeenCalled();
    expect(screen.queryByText('Submission preview')).not.toBeInTheDocument();
  });

  it('discards previously passed checks when revalidation fails, and can retry', async () => {
    render(<AssignmentSubmissionWizard {...props} />);
    await enterTopicTime();
    confirmLearning();
    fireEvent.click(await screen.findByRole('button', { name: /Quality checks/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).not.toBeDisabled());
    vi.mocked(checkMonthlyAssignment).mockRejectedValueOnce(new Error('Validation service unavailable'));
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await screen.findByText('Validation service unavailable');
    expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).not.toBeDisabled());
  });
});


it('opens the question attachment automatically inside the answer step without downloading it', async () => {
  render(<AssignmentSubmissionWizard {...props} questionText="" questionFileUrl="/curriculum_api/curriculum/uploads/brief.pdf" questionFileName="brief.pdf" />);
  await userEvent.click(await screen.findByText('Assignment brief & instructions'));
  expect(await screen.findByText('Preview the attached file for your assignment question.')).toBeVisible();
  expect(await screen.findByTestId('question-preview')).toHaveAttribute('data-url', '/curriculum_api/curriculum/uploads/brief.pdf');
  expect(screen.getByRole('button', { name: 'Hide preview' })).toHaveAttribute('aria-expanded', 'true');
});

it.each(['commercial', 'apprenticeship'] as const)('previews both %s instruction PDFs once and keeps the answer when one is hidden', async kind => {
  const files = ['brief', 'guidance'].map(name => ({ url: `/curriculum_api/curriculum/uploads/${name}.pdf`, fileName: `${name}.pdf` }));
  render(<AssignmentSubmissionWizard {...props} kind={kind} questionFileUrl={files[0].url} questionFileName={files[0].fileName}
    questionFiles={files} questionHtml={`<p>Read both documents.</p><a href="${files[1].url}">Guidance PDF</a>`} />);
  const previews = await screen.findAllByTestId('question-preview');
  expect(previews.map(preview => preview.getAttribute('data-url'))).toEqual(files.map(file => file.url));
  const answer = screen.getByRole('textbox', { name: /Your answer/ });
  fireEvent.change(answer, { target: { value: 'My draft answer stays here.' } });
  const attachments = screen.getAllByRole('region', { name: 'Assignment attachment' });
  fireEvent.click(within(attachments[0]).getByRole('button', { name: 'Hide preview' }));
  expect(within(attachments[0]).queryByTestId('question-preview')).toBeNull();
  expect(within(attachments[1]).getByTestId('question-preview')).toBeVisible();
  expect(answer).toHaveValue('My draft answer stays here.');
  expect(screen.getAllByRole('link', { name: 'Download file' }).map(link => link.getAttribute('href'))).toEqual(files.map(file => file.url));
});

it('previews instruction links even when there is no primary attachment', async () => {
  render(<AssignmentSubmissionWizard {...props} questionHtml={'<a href="/instructions.pdf">Instructions PDF</a><a href="/worksheet.pdf">Worksheet PDF</a>'} />);
  expect((await screen.findAllByTestId('question-preview')).map(preview => preview.getAttribute('data-url'))).toEqual(['/instructions.pdf', '/worksheet.pdf']);
});

it.each(['commercial', 'apprenticeship'] as const)('requires every learning declaration for %s submission even when server checks pass', async kind => {
  render(<AssignmentSubmissionWizard {...props} kind={kind} initialMonth="2026-09" />);
  await enterTopicTime();
  confirmLearning();
  fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());

  for (const name of learningDeclarations) {
    fireEvent.click(screen.getByRole('button', { name: /KSBs & hours claimed/ }));
    fireEvent.click(screen.getByRole('checkbox', { name }));
    fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save draft' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await screen.findByText('13/13 checks passed at last check');
    const submit = screen.getByRole('button', { name: 'Submit assignment' });
    expect(submit).toBeDisabled();
    expect(submit).toHaveAccessibleDescription('Confirm all four learning declarations in Step 3 before submitting your assignment.');
    fireEvent.click(submit);
    expect(props.onSubmitProgress).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /KSBs & hours claimed/ }));
    expect(screen.getByRole('checkbox', { name })).not.toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name }));
    fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());
  }
});
it.each(['commercial', 'apprenticeship'] as const)('places coaching before final quality checks for %s learners', async kind => {
  render(<AssignmentSubmissionWizard {...props} kind={kind} initialMonth="2026-09" />);
  fireEvent.click(await screen.findByRole('button', { name: /Coaching & presentation/ }));
  expect(screen.getByText('Step 7 of 8 — Coaching & presentation')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Submit assignment' })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole('button', { name: /^Next/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /^Next/ }));
  expect(await screen.findByText('Step 8 of 8 — Quality checks')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Run quality checks' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(screen.getByText('Step 7 of 8 — Coaching & presentation')).toBeVisible();
  expect(props.onSubmitProgress).not.toHaveBeenCalled();
});

it('restores and saves an uploaded presentation without requiring generated slides', async () => {
  const monthly = { ...emptyMonthlyAssignment([], '2026-09'), step: 6, uploadedPresentation: { id: 'file-mcm', name: 'My MCM.pptx' } };
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({ monthlyAssignment: monthly, status: 'draft' } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
  render(<AssignmentSubmissionWizard {...props} initialMonth="2026-09" />);
  expect(await screen.findByText('My MCM.pptx')).toBeVisible();
  fireEvent.click(screen.getByRole('checkbox', { name: 'I have reviewed the slides and they accurately represent my own work.' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
    evidenceFiles: ['My MCM.pptx'],
    monthlyAssignment: expect.objectContaining({ uploadedPresentation: monthly.uploadedPresentation, presentationReviewed: true, slides: [] }),
  })));
});

it.each(['commercial', 'apprenticeship'] as const)('saves a changed %s MCM link and submits with fresh checks without losing the answer or presentation', async kind => {
  const oldMeeting = { eventKey: 'mcr:1:old', source: 'mcr', status: 'scheduled', scheduledDate: '2026-09-22', scheduledTime: '09:00', coachName: 'Coach' } as LearnerCalendarEvent;
  const newMeeting = { ...oldMeeting, eventKey: 'mcr:1:new', scheduledDate: '2026-09-24' };
  vi.mocked(fetchLearnerCalendarEvents).mockResolvedValueOnce({ learner: { kind, id: 1 }, events: [oldMeeting, newMeeting] });
  vi.mocked(loadAssignmentTopicStates).mockResolvedValueOnce([{ topicId: '1', status: 'submitted_for_tutor_review', elapsedSeconds: 0, month: '2026-09', meetingKey: oldMeeting.eventKey }]);
  const monthly = { ...emptyMonthlyAssignment([], '2026-09'), step: 6, meetingKey: oldMeeting.eventKey,
    timeEntries: [{ topic: 'Research', hours: '3.5', date: '2026-09-15' }],
    uploadedPresentation: { id: 'file-mcm', name: 'My MCM.pptx' }, presentationReviewed: true, presentationToken: 'saved-token',
    plannedReviewed: true, newKnowledge: true, newSkills: true, sharingConsent: true };
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValueOnce({ status: 'draft', assignmentAnswer: 'Keep my assignment answer',
    actualTimeHours: '3.5', monthlyAssignment: monthly } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
  render(<MemoryRouter><AssignmentSubmissionWizard {...props} kind={kind} assignmentTopicId="2" initialMonth="2026-09" /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Change linked meeting' }));
  fireEvent.change(screen.getByLabelText('Use an existing coaching booking'), { target: { value: newMeeting.eventKey } });
  fireEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
    learnerKind: kind, assignmentTopicId: '2', assignmentAnswer: 'Keep my assignment answer',
    monthlyAssignment: expect.objectContaining({ meetingKey: newMeeting.eventKey, uploadedPresentation: monthly.uploadedPresentation,
      presentationReviewed: true, presentationToken: 'saved-token' }),
  })));
  fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
  expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeEnabled());
  expect(vi.mocked(checkMonthlyAssignment).mock.calls.at(-1)?.[0]).toMatchObject({ monthlyAssignment: { meetingKey: newMeeting.eventKey } });
  fireEvent.click(screen.getByRole('button', { name: 'Submit assignment' }));
  await waitFor(() => expect(props.onSubmitProgress).toHaveBeenCalledWith(expect.objectContaining({
    assignmentTopicId: '2', assignmentAnswer: 'Keep my assignment answer',
    timeTakenSeconds: 12600, timeEntrySource: 'input',
  })));
  expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0]).toMatchObject({
    // The wizard saves the draft; the completion callback owns the atomic
    // declaration and final submission rather than a second reflection POST.
    actualTimeHours: '3.5', submissionMode: 'draft', otjhConfirmed: false, signedDeclaration: false,
  });
  expect(vi.mocked(saveLearningReflectionSubmission).mock.calls.at(-1)?.[0].monthlyAssignment.meetingKey).toBe(newMeeting.eventKey);
});


it.each(['commercial', 'apprenticeship'] as const)('requires fresh checks when revising a rejected %s submission and after editing', async kind => {
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
    id: 'rejected-original', status: 'rejected', assignmentAnswer: 'Original submitted answer',
    monthlyAssignment: { ...emptyMonthlyAssignment([], '2026-09'), step: 7, meetingKey: 'existing-mcm' },
  } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
  render(<AssignmentSubmissionWizard {...props} kind={kind} />);
  await screen.findByText(/Run quality checks again for this revised submission/);
  expect(screen.getByText('Quality checks not run yet')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await screen.findByText('13/13 checks passed at last check');
  fireEvent.click(screen.getByRole('button', { name: /Check answer/ }));
  const answer = screen.getByDisplayValue('Original submitted answer');
  fireEvent.change(answer, { target: { value: 'Corrected submitted answer' } });
  fireEvent.click(screen.getByRole('button', { name: /Quality checks/ }));
  expect(screen.getByText('Quality checks not run yet')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  await screen.findByText('13/13 checks passed at last check');
  expect(vi.mocked(checkMonthlyAssignment).mock.calls.at(-1)?.[0]).toMatchObject({
    assignmentAnswer: 'Corrected submitted answer', monthlyAssignment: { meetingKey: 'existing-mcm' },
  });
});


it('discards in-flight quality results if submission data changes before the response', async () => {
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
    id: 'revision', status: 'rejected', monthlyAssignment: { ...emptyMonthlyAssignment([], '2026-09'), step: 7 },
  } as Awaited<ReturnType<typeof loadLearningReflectionSubmission>>);
  const view = render(<AssignmentSubmissionWizard {...props} />);
  await screen.findByText(/Run quality checks again for this revised submission/);
  let resolveChecks!: (checks: Awaited<ReturnType<typeof checkMonthlyAssignment>>) => void;
  vi.mocked(checkMonthlyAssignment).mockImplementationOnce(() => new Promise(resolve => { resolveChecks = resolve; }));
  fireEvent.click(screen.getByRole('button', { name: 'Run quality checks' }));
  view.rerender(<AssignmentSubmissionWizard {...props} weekTitle="Week 2" />);
  await act(async () => resolveChecks(Array.from({ length: 13 }, (_, i) => ({ key: String(i), label: `Old check ${i}`, passed: true }))));
  expect(screen.getByText('Quality checks not run yet')).toBeInTheDocument();
  expect(screen.queryByText('Old check 0')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Submit assignment' })).toBeDisabled();
});

it.each([
  [false, 'My own typed answer.', 0],
  [true, 'Readable content from the uploaded assignment.', 1],
])('asks before an uploaded file replaces a typed answer (confirmed: %s)', async (confirmed, expectedAnswer, requests) => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    answerText: 'Readable content from the uploaded assignment.',
    whatYouLearned: 'Draft knowledge', understood: 'Draft understanding', gainedSkills: 'Draft skills',
  }) });
  vi.stubGlobal('fetch', fetch);
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(confirmed);
  render(<AssignmentSubmissionWizard {...props} />);
  const answer = await screen.findByRole('textbox', { name: /Your answer/ });
  fireEvent.change(answer, { target: { value: 'My own typed answer.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Upload answer file' }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Use this file for your answer?'));
  expect(screen.getByText('Selected answer: Work.pdf')).toBeVisible();
  await waitFor(() => expect(answer).toHaveValue(expectedAnswer));
  expect(fetch.mock.calls.filter(([url]) => String(url).includes('learning-statements'))).toHaveLength(requests);
  confirm.mockRestore();
});
