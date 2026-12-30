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
  it.each(['commercial', 'apprenticeship'] as const)('shows no current module without requesting old %s weekly content', kind => {
    const props = { kind, learnerId: '125', initialWeeklyModuleId: 'PAST',
      currentWeeklyModules: { modules: [], loading: false, error: '', refresh: vi.fn() },
    } as unknown as DashboardTabsProps;
    render(<DashboardWeeklyTab {...props} />);
    expect(screen.getByText('No current module')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Weekly learning plan' })).not.toBeInTheDocument();
    expect(weekly.read).not.toHaveBeenCalled();
  });

  it('waits for the header current-module read instead of showing an empty or historical plan', () => {
    const props = { kind: 'commercial', learnerId: '125',
      currentWeeklyModules: { modules: undefined, loading: true, error: '', refresh: vi.fn() },
    } as unknown as DashboardTabsProps;
    render(<DashboardWeeklyTab {...props} />);
    expect(screen.getByRole('status', { name: 'Loading current module' })).toBeVisible();
    expect(screen.queryByText('No current module')).not.toBeInTheDocument();
    expect(weekly.read).not.toHaveBeenCalled();
  });

  it('retries a failed current-module read without claiming that no module exists', () => {
    const refresh = vi.fn();
    const props = { kind: 'commercial', learnerId: '125',
      currentWeeklyModules: { modules: undefined, loading: false, error: 'Header offline', refresh },
    } as unknown as DashboardTabsProps;
    render(<DashboardWeeklyTab {...props} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Could not load your current module');
    expect(screen.queryByText('No current module')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refresh).toHaveBeenCalledOnce();
    expect(weekly.read).not.toHaveBeenCalled();
  });

  it('uses a current module instead of a retained historical selection and hides it when no longer current', () => {
    const props = { kind: 'commercial', learnerId: '125', initialWeeklyModuleId: 'PAST',
      currentWeeklyModules: { modules: [{ id: 'CURRENT', title: 'Current course' }], loading: false, error: '', refresh: vi.fn() },
    } as unknown as DashboardTabsProps;
    const view = render(<DashboardWeeklyTab {...props} />);
    expect(weekly.read).toHaveBeenCalledWith('commercial', '125', true, 'CURRENT', undefined, true, false);
    view.rerender(<DashboardWeeklyTab {...props} currentWeeklyModules={{ ...props.currentWeeklyModules!, modules: [] }} />);
    expect(screen.getByText('No current module')).toBeVisible();
    expect(screen.queryByText('Could not load your weekly plan')).not.toBeInTheDocument();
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
