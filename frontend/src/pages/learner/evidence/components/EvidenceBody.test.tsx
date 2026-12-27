import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { fetchEvidence, type EvidenceRecord } from '@/api/evidence';
import { readLearnerJson } from '@/api/learnerRead';
import { EvidenceBody } from './EvidenceBody';

vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn(), invalidateLearnerReads: vi.fn() }));
vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn() }));
vi.mock('./HistoricalEvidencePreview', () => ({ HistoricalEvidencePreview: () => null }));

const file: EvidenceRecord = {
  id: 'file-1', filename: 'Reading.pdf', contentType: 'application/pdf', sizeBytes: 2048,
  status: 'approved', scanResult: 'clean', sectionRef: 'reading-1', uploadedAt: '2026-10-07T09:00:00Z',
  trainingPlanDetails: { componentTitle: 'Independent reading', componentType: 'reading' },
  canDelete: true, markingStatus: '', completedActivity: { timeTaken: '75:09', reviewRequired: false },
};

function library(records: EvidenceRecord[]) {
  render(<EvidenceBody learnerKind="apprenticeship" learnerId="17" real={null} canProgress
    showReadOnlyNotice={false} evidenceRecords={records} evidenceLoading={false}
    evidenceError={null} reloadEvidence={vi.fn()} />);
  return screen.getByRole('button', { name: 'Open evidence: Reading.pdf' });
}

it('requests completion details only for the library', async () => {
  vi.mocked(readLearnerJson).mockResolvedValue({ results: [file] });
  await fetchEvidence('apprenticeship', '17', { includeActivity: true });
  expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/evidence/apprenticeship/17/?include_activity=1', expect.anything());
  await fetchEvidence('commercial', '19', { sectionRef: 'reading-1' });
  expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/evidence/commercial/19/?section_ref=reading-1', expect.anything());
});

it('shows the saved activity clock and Recorded throughout the library without implying approval', () => {
  const row = library([file]);
  expect(row).toHaveTextContent('Recorded');
  expect(row).toHaveTextContent('Activity time 01:15:09');
  expect(row).toHaveAccessibleDescription('Recorded Activity time 01:15:09');
  expect(screen.getByRole('button', { name: /Drafts/ })).toHaveTextContent('0');
  expect(screen.getByRole('button', { name: /Approved/ })).toHaveTextContent('0');
  fireEvent.click(row);
  expect(screen.getByText('Activity time')).toBeVisible();
  expect(screen.getByText('01:15:09')).toBeVisible();
  expect(screen.queryByText('OTJH')).not.toBeInTheDocument();
  expect(screen.queryByText('Pending')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Delete Evidence' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'View Full Evidence' }));
  expect(screen.getByText(/2 KB · Recorded/)).toBeVisible();
});

it('keeps genuine drafts separate in counts and filters and never substitutes upload hours for a missing clock', () => {
  const row = library([
    { ...file, completedActivity: { timeTaken: null, reviewRequired: false } },
    { ...file, id: 'manual', filename: 'Note.pdf', sectionRef: 'evidence-library-week-2', completedActivity: null,
      trainingPlanDetails: { componentTitle: 'Weekly note', otjhHours: 2 } },
  ]);
  expect(row).toHaveTextContent('Recorded');
  expect(screen.queryByText(/Activity time/)).not.toBeInTheDocument();
  const drafts = screen.getByRole('button', { name: /Drafts/ });
  expect(drafts).toHaveTextContent('1');
  fireEvent.click(drafts);
  expect(row).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Open evidence: Note.pdf' }));
  expect(screen.getByText('OTJH')).toBeVisible();
  expect(screen.getByText('2h')).toBeVisible();
  fireEvent.keyDown(document, { key: 'Escape' });
  fireEvent.click(screen.getByRole('button', { name: 'Filters' }));
  fireEvent.click(screen.getByRole('button', { name: /Recorded/ }));
  expect(screen.queryByText('Note.pdf')).not.toBeInTheDocument();
  expect(screen.getByText('Reading.pdf')).toBeVisible();
});

it.each([
  [{ markingStatus: 'draft' }, 'Draft'],
  [{ markingStatus: 'unknown' }, 'Draft'],
  [{ markingStatus: 'accepted' }, 'Validated'],
  [{ markingStatus: 'submitted_for_tutor_review' }, 'Pending tutor'],
  [{ markingStatus: 'referred' }, 'Needs work'],
  [{ status: 'rejected' }, 'Needs work'],
  [{ status: 'pending' }, 'Draft'],
  [{ completedActivity: undefined }, 'Draft'],
  [{ completedActivity: { timeTaken: '00:08', reviewRequired: true } }, 'Draft'],
] as const)('preserves the existing status for %j', (overrides, expected) => {
  expect(library([{ ...file, ...overrides }])).toHaveTextContent(expected);
});
