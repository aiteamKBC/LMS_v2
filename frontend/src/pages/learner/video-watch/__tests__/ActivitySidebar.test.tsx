import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ActivitySidebar } from '../ActivitySidebar';
import { componentRoute } from '../componentRoute';
import type { SidebarWeek } from '../weekPreview';
import { learningSchedule } from '@/api/learnerOverview';
import type { TrainingPlanDashboard } from '@/api/trainingPlanDashboard';

const weeks: SidebarWeek[] = Array.from({ length: 10 }, (_, index) => ({
  key: `W${index + 1}`, week: `Week ${index + 1}`, count: 1, completed: index === 0 ? 1 : 0, active: index === 5,
  components: [{ title: `Reading: Lesson ${index + 1}`, componentId: `C${index + 1}`, type: 'reading',
    expectedOtjh: null, contentHtml: '<p>Lesson content</p>' }],
}));

function Location() { return <output data-testid="location">{useLocation().pathname}</output>; }

afterEach(() => vi.restoreAllMocks());

describe('module activity sidebar', () => {
  it.each(['commercial', 'apprenticeship'])('preserves optional video time outside the Required filter (%s)', async kind => {
    vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
    vi.spyOn(learningSchedule, 'read').mockResolvedValue({ modules: [] } as unknown as TrainingPlanDashboard);
    const video = { componentId: 'V', title: 'Extra clip', type: 'video', expectedOtjh: 0.08,
      videoUrl: 'https://example.invalid/clip.mp4', optionalVideo: true };
    const lesson = { ...video, componentId: 'R', title: 'Core clip', optionalVideo: false };
    render(<MemoryRouter><ActivitySidebar kind={kind} id="132" moduleTitle="Course" weekTitle="Week 1"
      weekComponents={[lesson, video]} weeks={[]} currentComponentId="R" completedIds={new Set()}
      routeFor={item => `/learning/${kind}/${item.componentId}`} /></MemoryRouter>);
    const optional = await screen.findByText('Optional');
    expect(optional.parentElement).toHaveTextContent('Planned time:');
    fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
    expect(screen.queryByText('Extra clip')).not.toBeInTheDocument();
    expect(screen.getByText('Core clip')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'All activities' }));
    expect(screen.getByText('Extra clip')).toBeVisible();
  });

  it.each(['commercial', 'apprenticeship'])('keeps London recordings accessible from a later required activity (%s)', async kind => {
    vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
    vi.spyOn(learningSchedule, 'read').mockResolvedValue({ modules: [] } as unknown as TrainingPlanDashboard);
    const london = { componentId: 'LONDON', title: 'London recording', type: 'video',
      videoUrl: 'https://example.invalid/london.mp4', expectedOtjh: 0 };
    const current = { componentId: 'CURRENT', title: 'Current lesson', type: 'reading',
      contentHtml: '<p>Current lesson</p>', expectedOtjh: 1 };
    const londonWeek = { key: 'LONDON-WEEK', week: 'London Master Class Event', count: 1, completed: 1,
      active: false, components: [london] };
    const routeFor = vi.fn(component => `/learning/${kind}/${component.componentId}`);
    render(<MemoryRouter><ActivitySidebar kind={kind} id="132" moduleTitle="Marketing" weekTitle="Week 2"
      weekComponents={[current]} weeks={[londonWeek, { key: 'CURRENT-WEEK', week: 'Week 2',
        count: 1, completed: 0, active: true, components: [current] }]}
      currentComponentId="CURRENT" completedIds={new Set(['LONDON'])} routeFor={routeFor} /><Location /></MemoryRouter>);

    const section = await screen.findByRole('region', { name: 'London Master Class' });
    fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
    const shortcut = within(section)
      .getByRole('button', { name: /Open Week 1.*London Master Class Event/ });
    expect(shortcut).toBeVisible();
    fireEvent.click(shortcut);
    expect(routeFor).toHaveBeenCalledWith(london, londonWeek.week);
    expect(screen.getByTestId('location')).toHaveTextContent(`/learning/${kind}/LONDON`);
  });

  it('opens the matching London week by activity identity when titles repeat', () => {
    const first = { componentId: 'FIRST', title: 'First recording', type: 'video', videoUrl: 'https://example.invalid/first.mp4', expectedOtjh: 0 };
    const second = { componentId: 'SECOND', title: 'Second recording', type: 'video', videoUrl: 'https://example.invalid/second.mp4', expectedOtjh: 0 };
    const routeFor = vi.fn(component => `/activity/${component.componentId}`);
    render(<MemoryRouter><ActivitySidebar moduleTitle="MSP" weekTitle="Current lesson" weekComponents={[]}
      completedIds={new Set()} weeks={[
        { key: 'W1', week: 'London subject masterclass', count: 1, completed: 0, active: false, components: [first] },
        { key: 'W2', week: 'London subject masterclass', count: 1, completed: 0, active: false, components: [second] },
      ]} routeFor={routeFor} /><Location /></MemoryRouter>);
    fireEvent.click(within(screen.getByRole('region', { name: 'London Master Class' }))
      .getByRole('button', { name: /Open Week 2.*London subject masterclass/ }));
    expect(routeFor).toHaveBeenCalledWith(second, 'London subject masterclass');
    expect(screen.getByTestId('location')).toHaveTextContent('/activity/SECOND');
  });

  it('preserves access restrictions on the London shortcut', () => {
    const blocked = vi.fn(), routeFor = vi.fn(() => '/activity/LONDON');
    render(<MemoryRouter><ActivitySidebar moduleTitle="Marketing" weekTitle="Current lesson" weekComponents={[]}
      completedIds={new Set()} accessOpen={false} onAccessBlocked={blocked} weeks={[
        { key: 'W1', week: 'London Master Class', count: 1, completed: 0, active: false,
          components: [{ componentId: 'LONDON', title: 'Recording', type: 'video', videoUrl: 'https://example.invalid/london.mp4', expectedOtjh: 0 }] },
      ]} routeFor={routeFor} /><Location /></MemoryRouter>);
    const shortcut = within(screen.getByRole('region', { name: 'London Master Class' })).getByRole('button');
    expect(shortcut).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(shortcut);
    expect(blocked).toHaveBeenCalledOnce();
    expect(routeFor).not.toHaveBeenCalled();
    expect(screen.getByTestId('location')).toHaveTextContent('/');
  });

  it('uses the source availability check and opens slides when a recording is unavailable', () => {
    const unavailable = { componentId: 'VIDEO', title: 'Recording', type: 'video', videoUrl: 'https://example.invalid/london.mp4', expectedOtjh: 0 };
    const slides = { componentId: 'SLIDES', title: 'Event slides', type: 'powerpoint', resourceUrl: 'https://example.invalid/slides.pptx', expectedOtjh: 0 };
    const routeFor = vi.fn(component => `/activity/${component.componentId}`);
    render(<MemoryRouter><ActivitySidebar moduleTitle="Marketing" weekTitle="Current lesson" weekComponents={[]}
      completedIds={new Set()} canOpen={component => component.componentId === 'SLIDES'} weeks={[
        { key: 'W1', week: 'London Master Class Event', count: 2, completed: 0, active: false, components: [unavailable, slides] },
      ]} routeFor={routeFor} /><Location /></MemoryRouter>);
    fireEvent.click(within(screen.getByRole('region', { name: 'London Master Class' })).getByRole('button'));
    expect(routeFor).toHaveBeenCalledWith(slides, 'London Master Class Event');
    expect(screen.getByTestId('location')).toHaveTextContent('/activity/SLIDES');
  });

  it('does not advertise a London placeholder without content or another masterclass', () => {
    render(<MemoryRouter><ActivitySidebar moduleTitle="Marketing" weekTitle="Current lesson" weekComponents={[]}
      completedIds={new Set()} weeks={[
        { key: 'EMPTY', week: 'London Master Class', count: 1, completed: 0, active: false,
          components: [{ componentId: 'EMPTY', title: 'Recorded Event', type: 'video', expectedOtjh: 0 }] },
        { key: 'OTHER', week: 'Other masterclass', count: 1, completed: 0, active: false,
          components: [{ componentId: 'OTHER', title: 'Other recording', type: 'video', videoUrl: 'https://example.invalid/other.mp4', expectedOtjh: 0 }] },
      ]} routeFor={component => `/activity/${component.componentId}`} /></MemoryRouter>);
    expect(screen.queryByRole('region', { name: 'London Master Class' })).not.toBeInTheDocument();
  });

  it('opens a future live session from the sidebar while its time entry is locked', () => {
    render(<MemoryRouter><ActivitySidebar weekTitle="Week 8" moduleTitle="Module" weeks={[]} completedIds={new Set()}
      weekComponents={[{ title: 'Upcoming lecture', componentId: 'LIVE', type: 'live_session', expectedOtjh: 2.5,
        liveSessionAccess: { open: false, status: 'upcoming', message: 'Time entry is waiting for the recording.' } }]}
      routeFor={component => `/activity/${component.componentId}`} /><Location /></MemoryRouter>);
    const activity = screen.getByRole('button', { name: /Upcoming lecture/ });
    expect(activity).toBeEnabled();
    fireEvent.click(activity);
    expect(screen.getByTestId('location')).toHaveTextContent('/activity/LIVE');
  });
  it.each(['component', 'quiz', 'catalogue'])('numbers named weeks in the current card and navigation without changing activity routes (%s)', mode => {
    const namedWeeks = weeks.map((week, index) => {
      const title = index === 0 ? 'London Master Class Event' : `L${index}: Topic`;
      return { ...week, week: mode === 'catalogue' ? `Week ${index + 1} · ${title}` : title, active: index === 6 };
    });
    const routeFor = vi.fn((component, week) => `/activity/${component.componentId}?week=${encodeURIComponent(week)}`);
    render(<MemoryRouter><ActivitySidebar weekComponents={namedWeeks[6].components} weekTitle={namedWeeks[6].week} moduleTitle="Module"
      weeks={namedWeeks} completedIds={new Set()} currentComponentId={mode === 'component' ? 'C7' : undefined}
      currentQuizId={mode === 'quiz' ? 7 : undefined} currentWeekKey={mode === 'catalogue' ? 'W7' : undefined}
      routeFor={routeFor} /><Location /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Week 7 · L6: Topic' })).toBeVisible();
    expect(screen.getByRole('button', { name: /^Week 7 · L6: Topic,/ })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /^Week 1 · London Master Class Event,/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('/');
    fireEvent.click(screen.getByRole('button', { name: /Lesson 1/ }));
    expect(routeFor).toHaveBeenCalledWith(namedWeeks[0].components[0], namedWeeks[0].week);
    expect(screen.getByTestId('location')).toHaveTextContent('/activity/C1');
  });

  it('expands catalogue weeks in place without replacing the current week or navigating', () => {
    const select = vi.fn();
    render(<MemoryRouter><ActivitySidebar weekComponents={weeks[5].components} weekTitle="Week 6" moduleTitle="Module"
      weeks={weeks} completedIds={new Set()} currentComponentId="C6" currentWeekKey="W6"
      onSelectWeek={select} routeFor={c => `/activity/${c.componentId}`} /><Location /></MemoryRouter>);
    const button = screen.getByRole('button', { name: /^Week 9\b/ });
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(within(button.closest('li')!).getByRole('button', { name: /Lesson 9/ })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Week 6' })).toBeVisible();
    expect(screen.getByRole('button', { name: /Lesson 6/ })).toBeVisible();
    expect(select).not.toHaveBeenCalled();
    expect(screen.getByTestId('location')).toHaveTextContent('/');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: /Lesson 9/ })).not.toBeInTheDocument();
  });

  it('shows a colour key and distinct type colours for the activity icons', () => {
    const mixed: SidebarWeek[] = [{ key: 'W1', week: 'Week 1', count: 2, completed: 0, active: true, components: [
      { title: 'Reading material', componentId: 'READ', type: 'reading', expectedOtjh: 1, contentHtml: '<p>Read</p>' },
      { title: 'Knowledge check', componentId: 'QUIZ', type: 'quiz', isQuiz: true, expectedOtjh: null,
        quizMeta: { quizId: 9, questions: 3, duration: null, timeUnit: null } },
    ] }];
    render(<MemoryRouter><ActivitySidebar weekComponents={mixed[0].components} weekTitle="Week 1" moduleTitle="Leadership"
      weeks={mixed} completedIds={new Set()} currentComponentId="READ" routeFor={c => `/activity/${c.componentId}`} /></MemoryRouter>);

    const key = screen.getByRole('region', { name: 'Activity type key' });
    expect(within(key).getByText('Reading')).toBeVisible();
    expect(within(key).getByText('Quiz')).toBeVisible();
    const readingTone = document.querySelector('[data-activity-type="reading"]') as HTMLElement;
    const quizTone = document.querySelector('[data-activity-type="quiz"]') as HTMLElement;
    expect(readingTone.style.backgroundColor).not.toBe(quizTone.style.backgroundColor);
    expect(readingTone.style.color).not.toBe(quizTone.style.color);
  });

  it('loads month names from the matching training-plan module even when another module has the same title', async () => {
    const plan = { modules: [
      { id: 'OTHER', title: 'Leadership', start_date: '2026-01-01' },
      { id: 'M1', title: 'Leadership', start_date: '2026-08-03', curriculumSlots: weeks.map((week, index) => {
        const date = new Date('2026-08-03T12:00:00Z'); date.setUTCDate(date.getUTCDate() + index * 7);
        return { date: date.toISOString().slice(0, 10), weekId: week.key, weekTitle: week.week, type: 'live-session', sessionNumber: index + 1, slotNumber: index + 1, day: 'Monday', holidays: [] };
      }) },
    ] } as TrainingPlanDashboard;
    vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
    const read = vi.spyOn(learningSchedule, 'read').mockResolvedValue(plan);
    const assignedWeeks = weeks.map(week => ({ ...week, weekId: week.key, components: week.components.map(component => ({ ...component, moduleId: 'M1', weekId: week.key })) }));
    render(<MemoryRouter><ActivitySidebar kind="commercial" id="132" weekComponents={assignedWeeks[5].components} weekTitle="Week 6"
      moduleTitle="Leadership" weeks={assignedWeeks} completedIds={new Set()} currentComponentId="C6" routeFor={c => `/activity/${c.componentId}`} /></MemoryRouter>);
    expect(await screen.findByRole('heading', { name: 'August 2026' })).toBeVisible();
    expect(screen.getAllByRole('heading').map(heading => heading.textContent))
      .toEqual(['Week 6', 'Leadership', 'August 2026', 'September 2026', 'October 2026']);
    expect(read).toHaveBeenCalledWith('commercial', '132', expect.any(AbortSignal), false);
  });

  it('keeps all ten undated weeks visible without inventing four-week months', () => {
    render(<MemoryRouter><ActivitySidebar weekComponents={weeks[5].components} weekTitle="Week 6" moduleTitle="Leadership"
      weeks={weeks} completedIds={new Set(['C1'])} currentComponentId="C6" routeFor={c => `/activity/${c.componentId}`} /></MemoryRouter>);
    const sidebar = screen.getByRole('complementary', { name: 'Module activities' });
    expect(within(sidebar).getAllByRole('heading').map(heading => heading.textContent))
      .toEqual(['Week 6', 'Leadership', 'Dates not scheduled yet']);
    for (let number = 1; number <= 10; number++) {
      expect(within(sidebar).getByRole('button', { name: new RegExp(`^Week ${number}\\b`) })).toBeVisible();
    }
    expect(within(sidebar).getByText('Current week')).toBeVisible();
    expect(within(sidebar).getByRole('button', { name: /Lesson 6/ })).toHaveClass('bg-emerald-100/80');
    expect(within(sidebar).getByText('Current week').parentElement?.parentElement)
      .toHaveClass('border-emerald-200', 'bg-emerald-50/70');
  });

  it('expands another week in place and opens its chosen activity within the same learner', () => {
    render(<MemoryRouter initialEntries={['/learner/component/commercial/132/C6']}>
      <ActivitySidebar weekComponents={weeks[5].components} weekTitle="Week 6" moduleTitle="Leadership" weeks={weeks}
        completedIds={new Set()} currentComponentId="C6" routeFor={(c, week) => componentRoute('commercial', '132', c, 'Leadership', week)} />
      <Location />
    </MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /^Week 9\b/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('/learner/component/commercial/132/C6');
    expect(screen.getByRole('button', { name: /^Week 9\b/ })).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: /Lesson 9/ }));
    expect(screen.getByTestId('location')).toHaveTextContent('/learner/component/commercial/132/C9');
  });
  describe("the curriculum team's published holiday hint", () => {
    const NOTE = 'No live session this week. Use the workshop days to finish Assignment 2.';
    const planWith = (slots: unknown[]) => ({ modules: [{ id: 'M1', title: 'Leadership', start_date: '2026-08-03', curriculumSlots: slots }] }) as TrainingPlanDashboard;
    const planWeeks = weeks.map((week, index) => ({
      ...week,
      weekId: `WK${index + 1}`,
      components: week.components.map(component => ({ ...component, moduleId: 'M1', weekId: `WK${index + 1}` })),
    }));
    const renderSidebar = (active: number) => render(<MemoryRouter><ActivitySidebar kind="commercial" id="132"
      weekComponents={planWeeks[active].components} weekTitle={`Week ${active + 1}`} moduleTitle="Leadership"
      weeks={planWeeks.map((week, index) => ({ ...week, active: index === active }))} completedIds={new Set()}
      currentComponentId={`C${active + 1}`} routeFor={c => `/activity/${c.componentId}`} /></MemoryRouter>);

    it('shows it against the week it was written for and no other', async () => {
      vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
      vi.spyOn(learningSchedule, 'read').mockResolvedValue(planWith([
        { slotNumber: 3, date: '2026-09-11', sessionNumber: 3, type: 'live-session', holidays: [], weekId: 'WK3' },
        { slotNumber: 9, date: '2026-10-02', sessionNumber: 9, type: 'live-session', holidays: [], weekId: 'WK9', holidayNote: NOTE },
      ]));
      renderSidebar(5);
      const hint = await screen.findByTestId('learner-week-holiday-note');
      expect(screen.getAllByTestId('learner-week-holiday-note')).toHaveLength(1);
      expect(hint).toHaveTextContent(NOTE);
      expect(hint.closest('li')).toHaveTextContent('Week 9');
    });

    it('repeats it in the current-week card when that week is the one open', async () => {
      vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
      vi.spyOn(learningSchedule, 'read').mockResolvedValue(planWith([
        { slotNumber: 9, date: '2026-10-02', sessionNumber: 9, type: 'live-session', holidays: [], weekId: 'WK9', holidayNote: NOTE },
      ]));
      renderSidebar(8);
      await screen.findAllByTestId('learner-week-holiday-note');
      expect(screen.getAllByTestId('learner-week-holiday-note')).toHaveLength(2);
      expect(screen.getByText('Current week').closest('div')).toHaveTextContent(NOTE);
    });

    it('shows nothing when the team published no hint for any week', async () => {
      vi.spyOn(learningSchedule, 'peek').mockReturnValue(undefined);
      const read = vi.spyOn(learningSchedule, 'read').mockResolvedValue(planWith([
        { slotNumber: 9, date: '2026-10-02', sessionNumber: 9, type: 'live-session', holidays: [], weekId: 'WK9' },
      ]));
      renderSidebar(8);
      await vi.waitFor(() => expect(read).toHaveBeenCalled());
      expect(screen.queryByTestId('learner-week-holiday-note')).toBeNull();
    });
  });
});
