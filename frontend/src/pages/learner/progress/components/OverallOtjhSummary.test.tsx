import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OverallOtjhSummary } from './OverallOtjhSummary';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';

vi.mock('@/hooks/useLiveLearnerRead', () => ({ useLiveLearnerRead: vi.fn() }));
const refresh = vi.fn();
const ready = {
  status: 'ready', actual_hours: 12, known_actual_hours: 12,
  programme_actual_hours: 10, historical_free_course_hours: 2,
  months: [{ month: '2025-11', known_actual_seconds: '43200', known_actual_hours: 12,
    programme_actual_hours: 10, historical_free_course_hours: 2 }],
};
function state(data: unknown, error = '', loading = false) {
  vi.mocked(useLiveLearnerRead).mockReturnValue({ data, error, loading, isFetching: false, refresh });
}
afterEach(cleanup);
beforeEach(() => { vi.clearAllMocks(); state(ready); });

describe('overall historical OTJ hours', () => {
  it('shows combined hours separately from programme and historical Free Courses', () => {
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByRole('heading', { name: 'Overall actual OTJ hours' })).toBeVisible();
    expect(screen.getByText('Programme: 10 h · Historical Free Courses: 2 h')).toBeVisible();
    expect(screen.getByText('2025-11')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.getByText(/Programme targets are shown separately/)).toBeVisible();
  });
  it('keeps incomplete history partial rather than presenting a complete total', () => {
    state({ ...ready, status: 'partial', actual_hours: null });
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByRole('status')).toHaveTextContent('Verified so far: 12 h');
    expect(screen.getByText('—')).toBeVisible();
  });
  it('does not replace unavailable history with zero', () => {
    state({ status: 'unavailable', actual_hours: null, months: [] });
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByText('Overall historical hours are not available yet.')).toBeVisible();
    expect(screen.queryByText('0 h')).not.toBeInTheDocument();
  });
  it('shows verified zero as zero', () => {
    state({ ...ready, actual_hours: 0, known_actual_hours: 0, months: [] });
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByText('0 h')).toBeVisible();
  });
  it('shows errors and retries without showing a stale total', () => {
    state(ready, 'Could not refresh hours.');
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByRole('alert')).toHaveTextContent('Could not refresh hours.');
    expect(screen.queryByText('12 h')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refresh).toHaveBeenCalledOnce();
  });
  it('shows loading independently of programme metrics', () => {
    state(null, '', true);
    render(<OverallOtjhSummary kind="apprenticeship" id="1" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading overall hours');
  });
});
