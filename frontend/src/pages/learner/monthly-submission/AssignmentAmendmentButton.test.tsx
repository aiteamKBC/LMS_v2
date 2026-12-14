import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { loadLearningReflectionSubmission, type StoredLearningReflectionSubmission } from '@/api/reflectionSubmission';
import { amendAssignmentSubmission, AssignmentAmendmentError } from '@/api/assignmentAmendments';
import { fetchEvidence, uploadEvidence } from '@/api/evidence';
import { emptyMonthlyAssignment } from '@/api/monthlyAssignment';
import { AssignmentAmendmentButton } from './AssignmentAmendmentButton';

vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: vi.fn() }));
vi.mock('@/api/assignmentAmendments', async importOriginal => ({ ...await importOriginal<typeof import('@/api/assignmentAmendments')>(), amendAssignmentSubmission: vi.fn() }));
vi.mock('@/api/evidence', () => ({ fetchEvidence: vi.fn(), uploadEvidence: vi.fn() }));

let submission: StoredLearningReflectionSubmission;
const onSaved = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  submission = { id: '10000000-0000-4000-8000-000000000001', activityTitle: 'Example assignment', status: 'submitted_for_tutor_review',
    assignmentAnswer: 'Original answer', assignmentTopicId: '2',
    assignmentEdit: { canEdit: true, expiresAt: new Date(Date.now() + 3_600_000).toISOString(), revision: 1 },
    monthlyAssignment: { ...emptyMonthlyAssignment([], '2026-11'), answerFile: { id: 'old-answer', name: 'Original.pdf' },
      evidence: [{ id: 'old-evidence', name: 'Evidence.pdf', points: '1' }], uploadedPresentation: { id: 'old-deck', name: 'Slides.pptx' } },
  } as StoredLearningReflectionSubmission;
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(submission);
  vi.mocked(fetchEvidence).mockResolvedValue([]);
  vi.mocked(uploadEvidence).mockResolvedValue({ id: 'new-file', filename: 'Additional.pdf', status: 'approved', scanResult: '', sectionRef: 'assignment-1' });
  vi.mocked(amendAssignmentSubmission).mockResolvedValue({ assignmentAnswer: 'Updated answer', assignmentEdit: { ...submission.assignmentEdit!, revision: 2 } });
});
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
function button(kind: 'commercial' | 'apprenticeship' = 'apprenticeship') {
  return <AssignmentAmendmentButton kind={kind} learnerId="101" activityId="assignment-1" submission={submission} onSaved={onSaved} />;
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: 'Edit submission' }));
  await screen.findByRole('textbox', { name: 'Assignment answer' });
}

it.each(['commercial', 'apprenticeship'] as const)('edits the answer and adds files while retaining every existing file for %s', async kind => {
  const user = userEvent.setup();
  render(button(kind));
  await open();
  expect(loadLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({ learnerKind: kind, learnerId: '101', assignmentTopicId: '2' }), { revalidate: true });
  for (const name of ['Original.pdf', 'Evidence.pdf', 'Slides.pptx']) expect(screen.getByText(name)).toBeVisible();
  expect(screen.queryByRole('button', { name: /remove|delete|replace/i })).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox', { name: 'Assignment answer' }), { target: { value: 'Updated answer' } });
  const fileInput = screen.getByLabelText('Add a file');
  await waitFor(() => expect(fileInput).toBeEnabled());
  await user.upload(fileInput, new File(['content'], 'Additional.pdf', { type: 'application/pdf' }));
  await screen.findByText('Additional.pdf — added');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(amendAssignmentSubmission).toHaveBeenCalledExactlyOnceWith({ learnerKind: kind, learnerId: '101', activityId: 'assignment-1',
    submissionId: submission.id, revision: 1, assignmentAnswer: 'Updated answer', addedFileIds: ['new-file'] });
  expect(onSaved).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(fetchEvidence).toHaveBeenCalledTimes(1);
});

it('does not offer editing after the deadline or for a reviewed submission', () => {
  submission.assignmentEdit = { canEdit: true, expiresAt: new Date(Date.now() - 1).toISOString(), revision: 0 };
  const view = render(button());
  expect(screen.queryByRole('button', { name: 'Edit submission' })).not.toBeInTheDocument();
  submission = { ...submission, status: 'accepted', assignmentEdit: { canEdit: false, expiresAt: new Date(Date.now() + 60_000).toISOString(), revision: 0 } };
  view.rerender(button());
  expect(screen.queryByRole('button', { name: 'Edit submission' })).not.toBeInTheDocument();
  expect(loadLearningReflectionSubmission).not.toHaveBeenCalled();
});

it('rechecks review state when opening and keeps the form locked if the coach has reviewed', async () => {
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({ ...submission, status: 'accepted', assignmentEdit: { ...submission.assignmentEdit!, canEdit: false } });
  render(button());
  await open();
  expect(screen.getByRole('textbox', { name: 'Assignment answer' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(screen.getByLabelText('Add a file')).toBeDisabled();
});

it('closes the edit window locally without polling and preserves unsaved text', async () => {
  vi.useFakeTimers();
  render(button());
  fireEvent.click(screen.getByRole('button', { name: 'Edit submission' }));
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  fireEvent.change(screen.getByRole('textbox', { name: 'Assignment answer' }), { target: { value: 'My unsaved changes' } });
  await act(async () => { await vi.advanceTimersByTimeAsync(3_600_001); });
  expect(screen.getByRole('textbox', { name: 'Assignment answer' })).toHaveValue('My unsaved changes');
  expect(screen.getByRole('textbox', { name: 'Assignment answer' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(loadLearningReflectionSubmission).toHaveBeenCalledTimes(1);
  expect(fetchEvidence).toHaveBeenCalledTimes(1);
  expect(amendAssignmentSubmission).not.toHaveBeenCalled();
});

it('keeps unsaved work visible if review or another edit wins the save race', async () => {
  vi.mocked(amendAssignmentSubmission).mockRejectedValue(new AssignmentAmendmentError('This submission was updated elsewhere.', 409));
  render(button());
  await open();
  fireEvent.change(screen.getByRole('textbox', { name: 'Assignment answer' }), { target: { value: 'My unsaved changes' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('This submission was updated elsewhere.');
  expect(screen.getByRole('textbox', { name: 'Assignment answer' })).toHaveValue('My unsaved changes');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(onSaved).not.toHaveBeenCalled();
});

it('requires an explicit refresh for pending uploads and never attaches an unapproved file', async () => {
  const user = userEvent.setup();
  vi.mocked(uploadEvidence).mockResolvedValue({ id: 'pending-file', filename: 'Pending.pdf', status: 'pending', scanResult: '', sectionRef: 'assignment-1' });
  render(button());
  await open();
  const fileInput = screen.getByLabelText('Add a file');
  await waitFor(() => expect(fileInput).toBeEnabled());
  await user.upload(fileInput, new File(['content'], 'Pending.pdf', { type: 'application/pdf' }));
  expect(uploadEvidence).toHaveBeenCalledTimes(1);
  expect(await screen.findByRole('alert')).toHaveTextContent('not ready to attach');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  expect(fetchEvidence).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button', { name: 'Refresh uploaded files' }));
  expect(fetchEvidence).toHaveBeenCalledTimes(2);
  expect(amendAssignmentSubmission).not.toHaveBeenCalled();
});

it('asks before discarding unsaved answer changes', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  render(button());
  await open();
  fireEvent.change(screen.getByRole('textbox', { name: 'Assignment answer' }), { target: { value: 'Unsaved answer' } });
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('dialog')).toBeVisible();
});
