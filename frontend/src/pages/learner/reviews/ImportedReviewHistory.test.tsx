import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { ImportedReviewHistory } from './ImportedReviewHistory';

const api = vi.hoisted(() => ({ fetchReviewHistory: vi.fn() }));
vi.mock('@/api/reviewHistory', () => ({ fetchReviewHistory: api.fetchReviewHistory }));

const importedMcm = {
  id: '7', aptemReviewId: 'source-7', name: 'Monthly Coaching Meeting 2',
  type: 'Monthly Coaching Meeting', reviewerName: 'Synthetic Coach',
  targetDate: '2026-11-25', plannedDate: '2027-01-12', plannedTime: '14:00',
  aptemDateVerified: true, completedDate: null, status: 'scheduled',
  extractionStatus: 'partial', detailsAvailable: false, sections: [],
};

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  api.fetchReviewHistory.mockReset();
  api.fetchReviewHistory.mockResolvedValue({ reviews: [importedMcm] });
});

it('keeps the imported MCM target month separate from its Aptem appointment in history', async () => {
  render(<ImportedReviewHistory kind="apprenticeship" learnerId="42" category="monthly-coaching" />);

  const table = within(await screen.findByRole('table'));
  expect(table.getByRole('columnheader', { name: 'Target date' })).toBeVisible();
  expect(table.getByText('25 Nov 2026')).toBeVisible();
  await userEvent.click(table.getByRole('button', { name: /View Monthly Coaching Meeting/ }));

  expect(screen.getByText('Original target date')).toBeVisible();
  expect(screen.getByText('Scheduled in Aptem')).toBeVisible();
  expect(screen.getByText('12 Jan 2027 at 14:00')).toBeVisible();
});

it('does not present an unverified old target as a confirmed Aptem appointment', async () => {
  api.fetchReviewHistory.mockResolvedValue({ reviews: [{ ...importedMcm,
    aptemDateVerified: false, plannedDate: '2026-11-25', plannedTime: '09:00',
  }] });
  render(<ImportedReviewHistory kind="apprenticeship" learnerId="42" category="monthly-coaching" />);

  const table = within(await screen.findByRole('table'));
  await userEvent.click(table.getByRole('button', { name: /View Monthly Coaching Meeting/ }));
  expect(screen.getByText('Scheduled in Aptem')).toBeVisible();
  expect(screen.getByText('Date not verified')).toBeVisible();
  expect(screen.queryByText('25 Nov 2026 at 09:00')).not.toBeInTheDocument();
});

it('keeps a saved LMS continuation reachable from an absent source review in history', async () => {
  api.fetchReviewHistory.mockResolvedValue({ reviews: [{ ...importedMcm,
    modernVisibility: 'absent', lmsEventKey: 'imported-review:source-7',
  }] });
  render(<ImportedReviewHistory kind="apprenticeship" learnerId="42" category="monthly-coaching" />);
  const table = within(await screen.findByRole('table'));
  await userEvent.click(table.getByRole('button', { name: /View Monthly Coaching Meeting/ }));
  expect(screen.getByRole('button', { name: 'View saved LMS review' })).toBeVisible();
});
