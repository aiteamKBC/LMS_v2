import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { learningSchedule } from '@/api/learnerOverview';
import { lectureFixture, lectureProgressFixture } from '@/test/lectureProgressFixture';
import AttendancePage from './page';

vi.mock('@/hooks/useMyLearner', () => ({ useMyLearner: () => ({ kind: 'commercial', id: '123' }) }));
vi.mock('@/hooks/useLiveLearnerRead', () => ({ useLiveLearnerRead: vi.fn() }));
vi.mock('@/hooks/useRefreshOnReturn', () => ({ useRefreshOnReturn: vi.fn() }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('./components/FeaturedLecture', () => ({ default: () => null }));

let workspace = lectureProgressFixture();
const schedule = { modules: [] };
beforeEach(() => {
  workspace = lectureProgressFixture();
  workspace.lectures[0] = { ...workspace.lectures[0], title: 'Programme expectations', countsTowardLectureProgress: false, componentHref: '/activity/extra-1' };
  workspace.lectures[1] = { ...workspace.lectures[1], title: 'Subject masterclass', countsTowardLectureProgress: false, componentHref: '/activity/extra-2' };
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
  vi.mocked(useLiveLearnerRead).mockImplementation((_kind, _id, _enabled, reader) => ({
    data: reader === learningSchedule.read ? schedule : workspace,
    loading: false, isFetching: false, error: '', refresh: vi.fn(),
  }) as ReturnType<typeof useLiveLearnerRead>);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

const mount = () => render(<MemoryRouter><AttendancePage /></MemoryRouter>);
const summary = () => screen.getByRole('group', { name: 'Lecture statistics' });
const expectStat = (label: string, value: number) => {
  expect(within(summary()).getByText(label).previousElementSibling).toHaveTextContent(new RegExp(`^${value}$`));
};

describe('Attendance lecture progress and additional sessions', () => {
  it('matches dashboard progress while preserving both additional attendance records and actions', () => {
    mount();
    expectStat('Total Lectures', 14);
    expectStat('Attended', 9);
    expectStat('Absent', 2);
    expectStat('Covered Missed', 0);
    expect(within(summary()).getByText('3 upcoming')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Module Overview' })).toBeVisible();
    expect(screen.getByText('64.3% lecture progress')).toBeVisible();
    expect(within(summary()).queryByText('Upcoming')).not.toBeInTheDocument();
    expect(within(summary()).getByText('3 upcoming').parentElement).toHaveTextContent('14Total Lectures');
    expect(screen.queryByText('85% attendance')).not.toBeInTheDocument();
    expect(screen.getByText('14 lectures · 2 additional sessions · 1 month')).toBeVisible();
    expect(screen.getAllByText('Additional session — excluded from lecture progress')).toHaveLength(2);
    for (const name of ['Programme expectations', 'Subject masterclass']) {
      const row = within(screen.getByRole('article', { name }));
      expect(row.getByText('Attended')).toBeVisible();
      expect(row.getByRole('button', { name: 'Open Activities' })).toBeEnabled();
    }
    fireEvent.click(screen.getByText('Search & filters', { exact: false }));
    fireEvent.click(screen.getByRole('button', { name: /Attended/ }));
    expect(screen.getByText('9 lectures · 2 additional sessions · 1 month')).toBeVisible();
    expectStat('Total Lectures', 14);
    expect(screen.getByRole('article', { name: 'Subject masterclass' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Group by month' }));
    expect(screen.getByRole('button', { name: 'December 2026' })).toHaveTextContent('9 lectures · 2 additional sessions');
  });

  it('scopes the summary and additional-session explanation to the selected module', () => {
    workspace.modules.push({ id: 'native:M2', title: 'Other module' });
    workspace.lectures.push(lectureFixture('other', 'completed', { moduleId: 'native:M2', module: 'Other module' }));
    mount();
    fireEvent.change(screen.getByRole('combobox', { name: 'Module' }), { target: { value: 'native:M2' } });
    expectStat('Total Lectures', 1);
    expectStat('Attended', 1);
    expectStat('Covered Missed', 0);
    expect(within(summary()).getByText('0 upcoming')).toBeVisible();
    expect(screen.getByText('100% lecture progress')).toBeVisible();
    expect(screen.queryByText(/Additional session —/)).not.toBeInTheDocument();
    expect(screen.queryByText(/listed below and excluded/)).not.toBeInTheDocument();
  });

  it('retains the covered card for completed catch-ups on required lectures without counting additional sessions', () => {
    workspace.lectures[11].catchupStatus = 'completed';
    workspace.lectures[0].catchupStatus = 'completed';
    mount();
    expectStat('Covered Missed', 1);
    expect(within(summary()).getByText('3 upcoming')).toBeVisible();
    expectStat('Total Lectures', 14);
    fireEvent.click(screen.getByText('Search & filters', { exact: false }));
    fireEvent.click(screen.getByRole('button', { name: /Covered/ }));
    expect(screen.getByRole('article', { name: 'Programme expectations' })).toBeVisible();
    expect(screen.getByRole('article', { name: 'Lecture 11' })).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(2);
  });

  it('does not invent progress when all scheduled sessions are additional', () => {
    workspace.lectures = workspace.lectures.slice(0, 2);
    mount();
    expectStat('Total Lectures', 0);
    expectStat('Attended', 0);
    expect(screen.getByText('No lectures scheduled')).toBeVisible();
    expect(within(summary()).getByText('0 upcoming')).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(screen.getByText('0 lectures · 2 additional sessions · 1 month')).toBeVisible();
  });
});
