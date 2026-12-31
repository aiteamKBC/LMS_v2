import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { lectureProgressFixture, lectureSummaryFixture } from '@/test/lectureProgressFixture';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { programmeLectureProgress } from '../attendance/lectureProgress';
import { ProgressCard } from './ProgressCard';
import { OverviewCharts } from '@/pages/workspace/learner/OverviewCharts';
import { DashboardLectureProgress } from '@/pages/workspace/learner/DashboardLectureProgress';
import type { HomeProgress } from '@/api/learnerOverview';

afterEach(cleanup);
const workspace = lectureProgressFixture();
const read = () => ({ data: lectureSummaryFixture(workspace), progress: programmeLectureProgress(workspace), loading: false, error: '', refresh: vi.fn() });
const home: HomeProgress = { period: { start: '2026-01-01', end: '2026-12-06' },
  otjh: { actual: 10, submitted: 0, planned: 20, percent: 50, missingPlannedActivities: 0 },
  activities: { completed: 1, total: 2 }, assignments: { completed: 0, total: 1 },
  lectures: { completed: 38, total: 43 }, modules: { completed: 1, total: 2 }, undatedActivities: 0 };
const wrapper = ({ children }: { children: React.ReactNode }) => <MemoryRouter>{children}</MemoryRouter>;

describe('learner lecture progress cards', () => {
  const freeCourses = { modules: { completed: 0, total: 3 }, activities: { completed: 3, total: 146 } };

  it('separates Free Courses from programme counts and preserves hours and learner navigation', () => {
    render(<ProgressCard data={{ ...home, freeCourses }} loading={false} error="" refresh={vi.fn()}
      dashboardHref="/dashboard" lectureRead={read()} link={href => `${href}&learner=123`} />, { wrapper });
    const free = within(screen.getByRole('region', { name: 'Free courses progress' }));
    expect(free.getByText(/Modules completed/)).toHaveTextContent('0 of 3 Modules completed');
    expect(free.getByText(/Activities completed/)).toHaveTextContent('3 of 146 Activities completed');
    expect(free.getByRole('link', { name: 'Free Courses' })).toHaveAttribute('href', '/learner/my-learning?mode=free&learner=123');
    expect(screen.getByRole('link', { name: /Modules completed/ })).toHaveTextContent('1 of 2');
    expect(screen.getByRole('link', { name: /Activities completed/ })).toHaveTextContent('1 of 2');
    expect(screen.getByRole('progressbar', { name: 'OTJ progress' })).toHaveAttribute('aria-valuenow', '50');
    expect(screen.getByText('Planned OTJH').parentElement).toHaveTextContent('20 h');
  });

  it('shows an explicit free-course read failure and retries without fabricating zero counts', () => {
    const retry = vi.fn();
    render(<ProgressCard data={{ ...home, freeCourses: null }} loading={false} error="" refresh={retry}
      dashboardHref="/dashboard" lectureRead={read()} />, { wrapper });
    const free = within(screen.getByRole('region', { name: 'Free courses progress' }));
    expect(free.getByRole('status')).toHaveTextContent('Free course progress unavailable.');
    expect(free.queryByText(/0 of/)).not.toBeInTheDocument();
    fireEvent.click(free.getByRole('button', { name: 'Retry free course progress' }));
    expect(retry).toHaveBeenCalledOnce();
    expect(screen.getByRole('link', { name: /Activities completed/ })).toHaveTextContent('1 of 2');
  });

  it('shows the same separate summary in Overview without adding free modules to the programme picker', () => {
    const payload = { ...dashboardOverviewFixture(), freeCourses };
    render(<OverviewCharts payload={payload} freeCoursesHref="/learner/my-learning?mode=free" />, { wrapper });
    const free = within(screen.getByRole('region', { name: 'Free courses progress' }));
    expect(free.getByText(/Modules completed/)).toHaveTextContent('0 of 3 Modules completed');
    expect(free.getByText(/Activities completed/)).toHaveTextContent('3 of 146 Activities completed');
    expect(within(screen.getByRole('combobox', { name: 'Select module' })).getAllByRole('option')).toHaveLength(payload.modules.length);
    expect(free.getByRole('link')).toHaveAttribute('href', '/learner/my-learning?mode=free');
  });

  it('distinguishes known empty Free Courses from an older payload without a summary', () => {
    const view = render(<OverviewCharts payload={dashboardOverviewFixture()} />, { wrapper });
    expect(screen.queryByRole('region', { name: 'Free courses progress' })).not.toBeInTheDocument();
    view.rerender(<OverviewCharts payload={{ ...dashboardOverviewFixture(), freeCourses: {
      modules: { completed: 0, total: 0 }, activities: { completed: 0, total: 0 },
    } }} />);
    const free = within(screen.getByRole('region', { name: 'Free courses progress' }));
    expect(free.getByText(/Modules completed/)).toHaveTextContent('0 of 0');
    expect(free.getByText(/Activities completed/)).toHaveTextContent('0 of 0');
    expect(free.queryByRole('status')).not.toBeInTheDocument();
  });

  it('labels shared activity and module counts as whole programme including undated learning', () => {
    render(<ProgressCard data={{ ...home, undatedActivities: 219 }} loading={false} error="" refresh={vi.fn()}
      dashboardHref="/dashboard" lectureRead={read()} />, { wrapper });
    for (const label of ['Activities completed', 'Modules completed']) {
      expect(screen.getByRole('link', { name: new RegExp(label) })).toHaveTextContent('1 of 2');
      expect(screen.getByRole('link', { name: new RegExp(label) })).toHaveTextContent('Whole programme');
    }
    expect(screen.getByRole('link', { name: /Assignments completed/ })).toHaveTextContent('Period shown above');
    expect(screen.getByText(/include previous learning and undated activities/)).toBeVisible();
    expect(screen.queryByText(/undated activities excluded/)).not.toBeInTheDocument();
  });

  it('shows full-plan counts in Home rather than the old period-limited totals', () => {
    render(<ProgressCard data={home} loading={false} error="" refresh={vi.fn()} dashboardHref="/dashboard"
      lectureRead={read()} link={href => `${href}/commercial/123`} />, { wrapper });
    const link = screen.getByRole('link', { name: /Lectures attended/ });
    expect(link).toHaveTextContent('11 of 16');
    expect(link).toHaveTextContent('68.8% attended');
    expect(link).toHaveTextContent('Whole programme');
    expect(link).toHaveTextContent('2 absent · 3 upcoming');
    expect(link).toHaveAttribute('href', '/learner/attendance/commercial/123');
    expect(screen.queryByText('38 of 43')).not.toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'OTJ progress' })).toHaveAttribute('aria-valuenow', '50');
  });

  it('uses the same programme counts in the dashboard and preserves learner links', () => {
    render(<DashboardLectureProgress read={read()} href="/learner/attendance/apprenticeship/123" />, { wrapper });
    expect(screen.getByRole('img', { name: 'Attendance: 68.8%' })).toBeVisible();
    expect(screen.getByRole('link')).toHaveTextContent('11 / 16 lectures attended');
    expect(screen.getByRole('link')).toHaveAttribute('href', '/learner/attendance/apprenticeship/123');
    expect(screen.getByText(/2 absent · 3 upcoming/)).toBeVisible();
  });

  it('uses the same selected-module register in Overview, without changing activity progress', () => {
    render(<OverviewCharts payload={dashboardOverviewFixture()} lectureSummary={lectureSummaryFixture(workspace)} />, { wrapper });
    fireEvent.change(screen.getByRole('combobox', { name: 'Select module' }), { target: { value: 'current:M1' } });
    const module = within(screen.getByRole('region', { name: 'Module progress' }));
    expect(module.getByRole('img', { name: 'Attendance: 68.8%' })).toBeVisible();
    expect(module.getByText('2 absent · 3 upcoming')).toBeVisible();
    expect(module.getByRole('img', { name: 'Activities: 50%' })).toBeVisible();
  });

  it('does not substitute old attendance ratios while the shared register is unavailable', () => {
    render(<OverviewCharts payload={dashboardOverviewFixture()} lectureSummary={null} />, { wrapper });
    fireEvent.change(screen.getByRole('combobox', { name: 'Select module' }), { target: { value: 'current:M1' } });
    expect(screen.getByRole('img', { name: 'Attendance: N/A' })).toBeVisible();
    expect(screen.queryByRole('img', { name: /Attendance: \d/ })).not.toBeInTheDocument();
  });

  it('renders previous learning through its explicit catalogue link rather than showing N/A', () => {
    const payload = dashboardOverviewFixture();
    payload.modules[0] = { ...payload.modules[0], id: 'legacy:subject-7', title: 'Previous title', moduleId: 'M1' };
    render(<OverviewCharts payload={payload} lectureSummary={lectureSummaryFixture(workspace)} />, { wrapper });
    fireEvent.change(screen.getByRole('combobox', { name: 'Select module' }), { target: { value: 'legacy:subject-7' } });
    const module = within(screen.getByRole('region', { name: 'Module progress' }));
    expect(module.getByRole('img', { name: 'Attendance: 68.8%' })).toBeVisible();
    expect(module.getByText('11 / 16')).toBeVisible();
    expect(module.queryByText('Attendance unavailable')).not.toBeInTheDocument();
  });

  it('shows the fourteen required lectures after excluding two non-lecture sessions', () => {
    const data = lectureProgressFixture();
    data.lectures[0].countsTowardLectureProgress = false;
    data.lectures[11].countsTowardLectureProgress = false;
    const lectureRead = { ...read(), data: lectureSummaryFixture(data), progress: programmeLectureProgress(data) };
    render(<><ProgressCard data={home} loading={false} error="" refresh={vi.fn()} dashboardHref="/dashboard" lectureRead={lectureRead}/>
      <OverviewCharts payload={dashboardOverviewFixture()} lectureSummary={lectureSummaryFixture(data)}/></>, { wrapper });
    expect(screen.getByRole('link', { name: /Lectures attended/ })).toHaveTextContent('10 of 14');
    fireEvent.change(screen.getByRole('combobox', { name: 'Select module' }), { target: { value: 'current:M1' } });
    expect(screen.getByRole('img', { name: 'Attendance: 71.4%' })).toBeVisible();
    expect(screen.getByText('10 / 14')).toBeVisible();
  });

  it('shows an independent lecture error and retry without hiding the other home metrics', () => {
    const failed = { ...read(), progress: null, error: 'Unavailable' };
    render(<ProgressCard data={home} loading={false} error="" refresh={vi.fn()} dashboardHref="/dashboard" lectureRead={failed} />, { wrapper });
    expect(screen.getByRole('alert')).toHaveTextContent('Lecture attendance unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry lecture attendance' }));
    expect(failed.refresh).toHaveBeenCalledOnce();
    expect(screen.queryByText('38 of 43')).not.toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'OTJ progress' })).toBeVisible();
  });
});
