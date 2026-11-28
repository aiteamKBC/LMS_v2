import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AssignmentAnswerUpload } from './AssignmentAnswerUpload';
import { fetchEvidence, uploadEvidence } from '@/api/evidence';

vi.mock('@/api/evidence', () => ({
  uploadEvidence: vi.fn(), fetchEvidence: vi.fn(), getEvidenceDownloadUrl: vi.fn(),
}));

afterEach(() => vi.clearAllMocks());

const props = {
  kind: 'apprenticeship' as const, learnerId: '1', componentId: 'COMP-1', details: {},
  onSelected: vi.fn(), onEvidenceChanged: vi.fn(), disabled: false,
};

it('selects a scanned document and refreshes the learner evidence list', async () => {
  vi.mocked(uploadEvidence).mockResolvedValue({ id: 'answer-1', status: 'approved', scanResult: 'clean', filename: 'Work.pdf', sectionRef: 'COMP-1' });
  vi.mocked(fetchEvidence).mockResolvedValue([{ id: 'answer-1', filename: 'Work.pdf', status: 'approved' }] as Awaited<ReturnType<typeof fetchEvidence>>);
  const { rerender } = render(<AssignmentAnswerUpload {...props} />);
  fireEvent.change(screen.getByLabelText('Or upload your assignment answer'), { target: { files: [new File(['work'], 'Work.pdf', { type: 'application/pdf' })] } });
  await waitFor(() => expect(props.onSelected).toHaveBeenCalledWith({ id: 'answer-1', name: 'Work.pdf' }));
  expect(uploadEvidence).toHaveBeenCalledWith('apprenticeship', '1', expect.any(File), 'COMP-1', {});
  await waitFor(() => expect(props.onEvidenceChanged).toHaveBeenCalledWith(expect.arrayContaining([expect.objectContaining({ id: 'answer-1' })])));
  rerender(<AssignmentAnswerUpload {...props} selected={{ id: 'answer-1', name: 'Work.pdf' }} />);
  expect(screen.getByText('Work.pdf')).toBeVisible();
  expect(screen.queryByText('No file selected')).not.toBeInTheDocument();
});

it('does not accept an unsupported file or a rejected scan', async () => {
  const { rerender } = render(<AssignmentAnswerUpload {...props} />);
  const input = screen.getByLabelText('Or upload your assignment answer');
  fireEvent.change(input, { target: { files: [new File(['video'], 'Video.mp4', { type: 'video/mp4' })] } });
  expect(screen.getByRole('alert')).toHaveTextContent('PDF or Word');
  expect(uploadEvidence).not.toHaveBeenCalled();
  vi.mocked(uploadEvidence).mockResolvedValue({ id: 'bad-1', status: 'rejected', scanResult: 'malware', filename: 'Work.pdf', sectionRef: 'COMP-1' });
  rerender(<AssignmentAnswerUpload {...props} />);
  fireEvent.change(input, { target: { files: [new File(['work'], 'Work.pdf', { type: 'application/pdf' })] } });
  await screen.findByText('The file did not pass the upload scan. Choose another file.');
  expect(props.onSelected).not.toHaveBeenCalled();
});
