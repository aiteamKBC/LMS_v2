import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { DashboardTabsProps } from '../DashboardTabs';
import DashboardWeeklyTab from '../tabs/DashboardWeeklyTab';
const weekly = vi.hoisted(() => ({ refresh: vi.fn(), read: vi.fn() }));
vi.mock('@/hooks/useWeeklyLearning', () => ({ useWeeklyLearning: (...args: unknown[]) => {
  weekly.read(...args);
  return { real: null, loading: false, loadError: 'Offline', refresh: weekly.refresh };
},
  useWeeklyLearningWeek: () => ({ data: null, loading: false, error: null, refresh: vi.fn() }) }));

afterEach(() => { cleanup(); weekly.read.mockClear(); });

describe('weekly dashboard tab errors', () => {
  it.each(['commercial', 'apprenticeship'] as const)('loads the %s weekly plan independently of current-module availability', kind => {
    const props = { kind, learnerId: '125', initialWeeklyModuleId: 'PAST' } as unknown as DashboardTabsProps;
    render(<DashboardWeeklyTab {...props} />);
    expect(weekly.read).toHaveBeenCalledWith(kind, '125', true, 'PAST', undefined, true, true);
    expect(screen.getByRole('alert')).toHaveTextContent('Offline');
  });

  it('does not request weekly content when the page has failed', () => {
    const props = { kind: 'commercial', learnerId: '125', pageError: 'Access denied' } as unknown as DashboardTabsProps;
    render(<DashboardWeeklyTab {...props} />);
    expect(weekly.read).not.toHaveBeenCalled();
  });
  it('shows a retry instead of an endless weekly skeleton when plan loading fails', () => {
    const refresh = weekly.refresh;
    refresh.mockClear();
    const props = {
      kind: 'commercial', learnerId: '125',
      plan: {
        data: null, subjects: undefined, error: 'Offline', refresh,
        schedule: { data: null, loading: true, error: '' },
      },
    } as unknown as DashboardTabsProps;

    render(<DashboardWeeklyTab {...props} />);

    expect(screen.getByRole('alert')).toHaveTextContent('Offline');
    expect(screen.queryByRole('region', { name: 'Weekly learning plan' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Loading your weekly learning plan')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refresh).toHaveBeenCalledTimes(1);
  });
});
