import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { LearnerMetrics } from '@/api/learnerMetrics';
import { readLearnerJson } from '@/api/learnerRead';
import ProgressPage from './page';

vi.mock('@/api/learnerRead', () => ({
  peekLearnerJson: () => undefined,
  readLearnerJson: vi.fn(),
  subscribeLearnerReadInvalidation: () => () => {},
}));
vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main>,
}));
vi.mock('@/hooks/useMyLearner', () => ({
  useResolvedLearner: (kind: string, id: string) => ({ kind, id }),
}));
vi.mock('@/hooks/useLearnerDetailParam', () => ({
  useLearnerDetailParam: () => ({ real: null, isRealMode: true, loading: false }),
}));
vi.mock('@/hooks/usePrefetchStudentActivity', () => ({ usePrefetchStudentActivity: () => {} }));
vi.mock('@/pages/learner/my-learning/useSubjectLearningData', () => ({
  useUnifiedLearningSummary: () => ({ data: { audit_tp_planned: 999 }, loading: false }),
}));
vi.mock('@/components/feature/RealOtjhView', () => ({ OtjhBody: () => <div>Hours detail</div> }));
vi.mock('@/components/feature/RealKsbView', () => ({ KsbProgressBody: () => <div>KSB detail</div> }));

afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); });

async function overview(otjh: Partial<Pick<LearnerMetrics['otjh'], 'actual' | 'targetToDate' | 'planned'>>, kind = 'apprenticeship') {
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected request'); }));
  const progress = { status: 'ready', completed: 3, total: 4, percent: 75 } as const;
  vi.mocked(readLearnerJson).mockResolvedValue({
    migrated: false, programme: progress, ksb: progress, otjh: { historical: null, new: 0, ...otjh },
  } as LearnerMetrics);
  render(
    <MemoryRouter initialEntries={[`/learner/otjh/${kind}/91`]}>
      <Routes><Route path="/learner/otjh/:kind/:id" element={<ProgressPage />} /></Routes>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Overview' }));
  return within(await screen.findByRole('button', { name: /OTJ Hours.+/ }));
}

describe('Learner progress Overview', () => {
  it.each(['commercial', 'apprenticeship'])('preserves the official programme planned-hours comparison for %s', async kind => {
    const tile = await overview({ actual: 24.5, targetToDate: 40, planned: 600 }, kind);
    expect(readLearnerJson).toHaveBeenCalledWith(`/learner_api/metrics/${kind}/91/?view=learner-overview`, expect.anything());
    expect(tile.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '4');
    expect(tile.getByText(/Official Planned Hours 600h/)).toBeVisible();
    expect(tile.queryByText(/Target to date/)).toBeNull();
    expect(screen.getByText('575h 30m behind the current target.')).toBeVisible();
    expect(screen.getByText('3 of 4 points achieved')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'View hours' }));
    expect(screen.getByText('Hours detail')).toBeVisible();
  });

  it.each([40, 45])('does not flag %s hours as behind an official plan of 40', async actual => {
    const tile = await overview({ actual, targetToDate: 5, planned: 40 });
    expect(tile.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
    expect(screen.queryByText(/behind the current target/)).not.toBeInTheDocument();
    expect(screen.getByText('Hours and KSBs both look on track.')).toBeVisible();
  });

  it.each([{ actual: 10, planned: null }, { actual: null, planned: 30 }, { actual: 10 }])(
    'avoids guessing progress when a metric is unavailable', async values => {
      const tile = await overview({ ...values, targetToDate: 40 });
      expect(tile.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
      if (values.actual == null) expect(tile.getByText('Unavailable')).toBeVisible();
      if (values.planned == null) expect(tile.getByText(/Official Planned Hours (Not set|Unavailable)/)).toBeVisible();
      expect(screen.queryByText(/behind the current target|both look on track/)).not.toBeInTheDocument();
    },
  );

  it('does not replace a missing official plan with a target-to-date value', async () => {
    const tile = await overview({ actual: 10, targetToDate: 40, planned: null });
    expect(tile.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
    expect(tile.getByText(/Official Planned Hours Not set/)).toBeVisible();
    expect(screen.queryByText(/behind the current target/)).toBeNull();
  });

  it('keeps zero distinct from missing before the programme starts', async () => {
    const tile = await overview({ actual: 0, targetToDate: 40, planned: 0 });
    expect(tile.getByText(/Official Planned Hours 0h/)).toBeVisible();
    expect(tile.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
    expect(screen.queryByText(/behind the current target/)).not.toBeInTheDocument();
  });

  it('compares against the full plan once the entire programme is due', async () => {
    const tile = await overview({ actual: 450, targetToDate: 600, planned: 600 });
    expect(tile.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '75');
    expect(screen.getByText('150h behind the current target.')).toBeVisible();
  });
});
