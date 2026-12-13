import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AssignmentAnswerUpload } from './AssignmentAnswerUpload';
import { importAssignmentAnswer } from '@/api/assignmentAnswer';
import { fetchEvidence, uploadEvidence } from '@/api/evidence';

vi.mock('@/api/assignmentAnswer', () => ({ importAssignmentAnswer: vi.fn() }));
vi.mock('@/api/evidence', () => ({ uploadEvidence: vi.fn(), fetchEvidence: vi.fn(), getEvidenceDownloadUrl: vi.fn() }));
afterEach(() => vi.resetAllMocks());

const props = {
  kind: 'apprenticeship' as const, learnerId: '1', componentId: 'COMP-1',
  onSelected: vi.fn(), onTextRead: vi.fn(() => true), disabled: false,
};
function selectFile(name = 'Work.pdf') {
  fireEvent.change(screen.getByLabelText('Or upload your assignment answer'), {
    target: { files: [new File(['work'], name, { type: 'application/pdf' })] },
  });
}

it('fills the answer from document text without storage or evidence requests', async () => {
  vi.mocked(importAssignmentAnswer).mockResolvedValue('Extracted answer');
  props.onTextRead.mockReturnValue(true);
  render(<AssignmentAnswerUpload {...props} />);
  selectFile();
  await waitFor(() => expect(props.onTextRead).toHaveBeenCalledWith('Extracted answer'));
  expect(importAssignmentAnswer).toHaveBeenCalledWith('apprenticeship', '1', expect.any(File), expect.any(AbortSignal));
  expect(uploadEvidence).not.toHaveBeenCalled();
  expect(fetchEvidence).not.toHaveBeenCalled();
  expect(props.onSelected).not.toHaveBeenCalled();
  expect(screen.getByText('Work.pdf')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Text added to your answer');
  expect(screen.queryByRole('button', { name: 'Open file' })).not.toBeInTheDocument();
});

it('rejects unsupported files and shows parsing failures without replacing an answer', async () => {
  render(<AssignmentAnswerUpload {...props} />);
  selectFile('video.mp4');
  expect(screen.getByRole('alert')).toHaveTextContent('PDF or Word');
  expect(importAssignmentAnswer).not.toHaveBeenCalled();
  vi.mocked(importAssignmentAnswer).mockRejectedValue(new Error('No readable text was found.'));
  selectFile();
  expect(await screen.findByRole('alert')).toHaveTextContent('No readable text was found.');
  expect(props.onTextRead).not.toHaveBeenCalled();
});

it('does not claim text was applied when the learner cancels replacement', async () => {
  vi.mocked(importAssignmentAnswer).mockResolvedValue('Extracted answer');
  props.onTextRead.mockReturnValue(false);
  render(<AssignmentAnswerUpload {...props} />);
  selectFile();
  await waitFor(() => expect(props.onTextRead).toHaveBeenCalled());
  expect(screen.queryByText('Text added to your answer.', { exact: false })).not.toBeInTheDocument();
});

it('discards a late response after the learner or assignment changes', async () => {
  let finish!: (text: string) => void;
  vi.mocked(importAssignmentAnswer).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const { rerender } = render(<AssignmentAnswerUpload {...props} />);
  selectFile();
  const signal = vi.mocked(importAssignmentAnswer).mock.calls[0][3];
  rerender(<AssignmentAnswerUpload {...props} learnerId="2" componentId="COMP-2" />);
  expect(signal.aborted).toBe(true);
  await act(async () => finish('Stale answer'));
  expect(props.onTextRead).not.toHaveBeenCalled();
});

it('retains access to a previously stored answer file', () => {
  render(<AssignmentAnswerUpload {...props} selected={{ id: 'old-file', name: 'Previous.pdf' }} />);
  expect(screen.getByRole('button', { name: 'Open file' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Remove from answer' }));
  expect(props.onSelected).toHaveBeenCalledWith(undefined);
});
