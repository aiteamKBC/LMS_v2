import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ImportedReviewHistory } from './ImportedReviewHistory';
import { clearAllCachedResources } from '@/api/cachedRequest';

afterEach(() => { clearAllCachedResources(); vi.unstubAllGlobals(); });

function reply(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as Response;
}

describe("Imported review forms", () => {




beforeEach(() => {
  clearAllCachedResources();
  vi.stubGlobal('AppIcon', ({ className }: { className?: string }) => <i className={className} />);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply({
    learnerId: 272,
    category: 'progress-review',
    reviews: [
      {
        id: '72', aptemReviewId: 'A72', name: 'Progress Review August', type: 'Progress Review',
        reviewerName: 'Coach One', plannedDate: '2026-08-13', plannedTime: '11:00',
        completedDate: '2026-08-13', status: 'completed', extractionStatus: 'success', detailsAvailable: true,
        sections: [{
          id: 235, name: 'Learning Progress', order: 1,
          fields: [{ label: 'Overall progress', value: '64%' }], tables: [], rawText: '',
        }],
      },
      {
        id: '71', aptemReviewId: 'A71', name: 'Progress Review September', type: 'Progress Review (+ Skills Radar)',
        reviewerName: 'Coach Two', plannedDate: '2026-09-30', plannedTime: null,
        completedDate: null, status: 'not-scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [],
      },
    ],
  })));
});

afterEach(() => { clearAllCachedResources(); vi.unstubAllGlobals(); });

describe('ImportedReviewHistory', () => {
  it('opens the imported review sections inside the list page', async () => {
    render(<ImportedReviewHistory kind="commercial" learnerId="125" category="progress-review" />);

    fireEvent.click(await screen.findByRole('button', { name: 'View Progress Review' }));

    expect(screen.getByRole('heading', { name: 'Progress Review' })).toBeInTheDocument();
    expect(screen.getByText('Learning Progress')).toBeInTheDocument();
    expect(screen.getByText('Overall progress')).toBeInTheDocument();
    expect(screen.getByText('64%')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Back to reviews/i }));
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Progress Review August' })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/learner_api/review-history/commercial/125/?category=progress-review',
      expect.objectContaining({ credentials: 'include', cache: 'no-store' }),
    );
  });

  it('filters the imported records by status', async () => {
    render(<ImportedReviewHistory kind="commercial" learnerId="125" category="progress-review" />);
    await screen.findByText('Progress Review August');

    fireEvent.change(screen.getByLabelText('Filter by status'), { target: { value: 'not-scheduled' } });

    expect(screen.queryByText('Progress Review August')).not.toBeInTheDocument();
    expect(screen.getByText('Progress Review September')).toBeInTheDocument();
  });

  it('shows when the table has no matching records', async () => {
    render(<ImportedReviewHistory kind="commercial" learnerId="125" category="progress-review" />);
    await screen.findByText('Progress Review August');
    fireEvent.change(screen.getByLabelText('Search reviews'), { target: { value: 'unmatched search' } });
    expect(screen.getByText('No reviews match these filters.')).toBeInTheDocument();
    expect(screen.queryByText('Progress Review August')).not.toBeInTheDocument();
  });

  it('opens only the requested Aptem form by its stable Aptem review id', async () => {
    render(<ImportedReviewHistory kind="commercial" learnerId="125" category="reviews" reviewId="A72" />);

    expect(await screen.findByRole('heading', { name: 'Progress Review' })).toBeInTheDocument();
    expect(screen.getByText('Overall progress')).toBeInTheDocument();
    expect(screen.getByText('64%')).toBeInTheDocument();
    expect(screen.queryByText('Progress Review September')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Search reviews')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Back to reviews/i })).not.toBeInTheDocument();
  });

  it('does not fuzzy-match a missing requested form id', async () => {
    render(<ImportedReviewHistory kind="commercial" learnerId="125" category="reviews" reviewId="A7" />);

    expect(await screen.findByText('The requested imported review form could not be found.')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Progress Review August' })).not.toBeInTheDocument();
  });
});
});

describe("Aptem appointment history", () => {



const importedMcm = {
  id: '7', aptemReviewId: 'source-7', name: 'Monthly Coaching Meeting 2',
  type: 'Monthly Coaching Meeting', reviewerName: 'Synthetic Coach',
  targetDate: '2026-11-25', plannedDate: '2027-01-12', plannedTime: '14:00',
  aptemDateVerified: true, completedDate: null, status: 'scheduled',
  extractionStatus: 'partial', detailsAvailable: false, sections: [],
};

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  clearAllCachedResources();
  vi.stubGlobal("fetch", vi.fn());
  vi.mocked(fetch).mockResolvedValue(reply({ reviews: [importedMcm] }));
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
  vi.mocked(fetch).mockResolvedValue(reply({ reviews: [{ ...importedMcm,
    aptemDateVerified: false, plannedDate: '2026-11-25', plannedTime: '09:00',
  }] }));
  render(<ImportedReviewHistory kind="apprenticeship" learnerId="42" category="monthly-coaching" />);

  const table = within(await screen.findByRole('table'));
  await userEvent.click(table.getByRole('button', { name: /View Monthly Coaching Meeting/ }));
  expect(screen.getByText('Scheduled in Aptem')).toBeVisible();
  expect(screen.getByText('Date not verified')).toBeVisible();
  expect(screen.queryByText('25 Nov 2026 at 09:00')).not.toBeInTheDocument();
});

it('keeps a saved LMS continuation reachable from an absent source review in history', async () => {
  vi.mocked(fetch).mockResolvedValue(reply({ reviews: [{ ...importedMcm,
    modernVisibility: 'absent', lmsEventKey: 'imported-review:source-7',
  }] }));
  render(<ImportedReviewHistory kind="apprenticeship" learnerId="42" category="monthly-coaching" />);
  const table = within(await screen.findByRole('table'));
  await userEvent.click(table.getByRole('button', { name: /View Monthly Coaching Meeting/ }));
  expect(screen.getByRole('button', { name: 'View saved LMS review' })).toBeVisible();
});
});
