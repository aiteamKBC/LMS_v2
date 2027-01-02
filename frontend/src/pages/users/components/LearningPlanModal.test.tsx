import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPlanModal } from './LearningPlanModal';
import type { LearningPlanResponse } from '@/api/learningPlan';
import type { MyLearningCard, MyLearningCatalogue } from '@/api/myLearning';
import { invalidateLearnerReads } from '@/api/learnerRead';

vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }));

beforeEach(() => vi.stubGlobal('AppIcon', () => null));
afterEach(() => { cleanup(); invalidateLearnerReads(); vi.unstubAllGlobals(); });

function catalogueFor(learner: LearningPlanResponse['learner'], modules: MyLearningCard[] = []): MyLearningCatalogue {
  const emptySummary = { subjects: 0, total: 0, completed: 0, percent: 0 };
  return {
    learner: { ...learner, kind: learner.learnerType ?? 'apprenticeship' },
    summary: { current: emptySummary, previous: emptySummary, subjectCount: modules.length },
    modules,
    otjh: { actual: null, planned: modules.length ? 567 : null },
    upcoming: [],
    hasMoreUpcoming: false,
  };
}

function card(id: string, title: string, hours: number | null, extra: Partial<MyLearningCard> = {}): MyLearningCard {
  return { id, title, source: 'legacy', plannedHours: hours, activityCount: 0, completedActivityCount: 0,
    progress: 0, status: 'Upcoming', finalTestPassed: false, ...extra };
}

describe('learning plan module targets', () => {
  it.each([
    { caseName: 'commercial plan with a per-learner exclusion', learnerType: 'commercial', exclusion: 'F1', total: 134, hoursLabel: 'Excluded from planned hours' },
    { caseName: 'commercial plan with the ordinary assignment', learnerType: 'commercial', exclusion: undefined, total: 164, hoursLabel: '30h in current plan' },
    { caseName: 'apprenticeship plan with the ordinary assignment', learnerType: 'apprenticeship', exclusion: undefined, total: 164, hoursLabel: '30h in current plan' },
  ] as const)('classifies the KSB course and preserves the saved hours in a $caseName', async ({ learnerType, exclusion, total, hoursLabel }) => {
    const data: LearningPlanResponse = {
      learner: { id: '1', name: 'Example learner', programme: 'Example', programmeId: 'P1',
        cohort: 'Example cohort', group: 'Example group', programmeStatus: 'Active', learnerType },
      plan: [
        { moduleId: 'M1', moduleTitle: 'Supplementary course', hours: 30, groupName: '',
          programmeId: 'P1', programmeName: 'Example', supplementaryFreeCourseId: exclusion },
        { moduleId: 'M2', moduleTitle: 'Programme module', hours: 134, groupName: 'Example group',
          programmeId: 'P1', programmeName: 'Example' },
      ],
      standaloneCourses: [{ moduleId: 'NATIVE-F1', freeCourseId: 'F1', courseName: 'Supplementary course' }],
      preset: [], available: [], programmes: [], saved: false, freeCourses: [],
      totals: { moduleCount: exclusion ? 1 : 2, moduleHours: total, meetingCount: 0, meetingHours: 0, totalHours: total },
    };
    const catalogue = catalogueFor(data.learner, [
      card('current:M2', 'Programme module', 134, { source: 'current' }),
      card('legacy:unlinked', 'Previous delivery of Programme module', null),
      card('legacy:journey', 'Previous module one', 102),
      card('legacy:strategy', 'Previous module two', 114),
      card('legacy:continuation', 'Linked previous delivery', 114, { previousLearningFor: 'legacy:strategy' }),
      card('legacy:supplementary', 'Supplementary course', 30, { moduleId: 'M1', freeCourseId: 'LEGACY-F1' }),
      card('legacy:free', 'Historical free course', 6, { freeCourseId: 'F2' }),
    ]);
    const fetchPlan = vi.fn(async (input, init?: RequestInit) => {
      const path = String(input);
      if (path === '/learner_api/learning-plan/1/') return Response.json({ ...data, saved: init?.method === 'PATCH' });
      if (path === `/learner_api/my-learning/${learnerType}/1/`) return Response.json(catalogue);
      if (path.endsWith('/curriculum/free-programmes/FREE-COURSES/modules/')) return Response.json([]);
      throw new Error('Unexpected API request');
    });
    vi.stubGlobal('fetch', fetchPlan);

    const onClose = vi.fn();
    render(<LearningPlanModal learnerId="1" learnerName="Example learner" onClose={onClose} />);

    const historical = await screen.findByText('Previous delivery of Programme module');
    const historicalRow = within(historical.closest('tr')!);
    expect(historicalRow.getByText('Old LMS')).toBeVisible();
    expect(historicalRow.getByText('Unavailable')).toBeVisible();
    expect(historicalRow.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByText('Linked previous delivery')).not.toBeInTheDocument();
    expect(screen.getByText('350h')).toBeVisible();
    expect(screen.getByText('1 module has unavailable hours')).toBeVisible();
    expect(screen.getByText('567h')).toBeVisible();
    expect(screen.getByText(/4 modules · 2 free courses/)).toBeVisible();
    const course = screen.getByText('Supplementary course');
    expect(within(course.closest('li')!).getByText(hoursLabel)).toBeVisible();
    expect(within(screen.getByRole('region', { name: 'Programme modules' })).queryByText('Supplementary course')).not.toBeInTheDocument();
    const oldFree = within(screen.getByText('Historical free course').closest('li')!);
    expect(oldFree.getByText('Old LMS')).toBeVisible();
    expect(oldFree.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Programme module').closest('tr')).toBeVisible();
    expect(screen.getByText(`${total}h`, { selector: 'strong' }).parentElement).toHaveTextContent(`${total}h current plan`);

    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    const save = fetchPlan.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(save?.[1]?.body))).toEqual({
      modules: [{ moduleId: 'M1' }, { moduleId: 'M2' }], freeCourses: [],
    });
  });

  it('keeps the current plan visible and retries only the selected learner’s programme record', async () => {
    const data: LearningPlanResponse = {
      learner: { id: '2', name: 'Another learner', programme: 'Example', programmeId: 'P1',
        cohort: 'Example cohort', group: 'Example group', programmeStatus: 'Active', learnerType: 'apprenticeship' },
      plan: [{ moduleId: 'M2', moduleTitle: 'Assigned module', programmeId: 'P1', programmeName: 'Example',
        groupName: 'Example group', hours: 20 }],
      preset: [], available: [], programmes: [], saved: true, freeCourses: [],
      totals: { moduleCount: 1, moduleHours: 20, meetingCount: 0, meetingHours: 0, totalHours: 20 },
    };
    const record = vi.fn()
      .mockImplementationOnce(() => Response.json({ error: 'Unavailable' }, { status: 404 }))
      .mockImplementationOnce(() => Response.json(catalogueFor(data.learner, [card('legacy:own', 'Another learner’s past module', 40)])));
    vi.stubGlobal('fetch', vi.fn(async input => {
      const path = String(input);
      if (path === '/learner_api/learning-plan/2/') return Response.json(data);
      if (path === '/learner_api/my-learning/apprenticeship/2/') return record();
      throw new Error('Unexpected API request');
    }));

    render(<LearningPlanModal learnerId="2" learnerName="Another learner" onClose={() => {}} readOnly />);

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(screen.getByText('Assigned module')).toBeVisible();
    expect(await screen.findByText('Another learner’s past module')).toBeVisible();
    expect(screen.getByText('60h')).toBeVisible();
    expect(screen.queryByText('Previous module one')).not.toBeInTheDocument();
  });

  it.each([120, null])('shows the learner target and its complete plan total when imported hours are %s', async hours => {
    const data: LearningPlanResponse = {
      learner: { id: '1', name: 'Example learner', programme: 'PCP', programmeId: 'PCP',
        cohort: 'Example cohort', group: 'Example group', programmeStatus: 'Active', learnerType: 'apprenticeship' },
      plan: [
        { moduleId: 'M1', moduleTitle: 'Imported module', programmeId: 'PCP', programmeName: 'PCP', groupName: 'Example group', hours },
        { moduleId: 'M2', moduleTitle: 'Native module', programmeId: 'PCP', programmeName: 'PCP', groupName: 'Example group', hours: 30 },
      ], preset: [], available: [], programmes: [], saved: true, freeCourses: [],
      totals: { moduleCount: 2, moduleHours: hours == null ? null : 150, meetingCount: 0, meetingHours: 0,
        totalHours: hours == null ? null : 150 },
    };
    vi.stubGlobal('fetch', vi.fn(async input => {
      const path = String(input);
      if (path === '/learner_api/learning-plan/1/') return Response.json(data);
      if (path === '/learner_api/my-learning/apprenticeship/1/') return Response.json(catalogueFor(data.learner));
      throw new Error('Unexpected API request');
    }));
    render(<LearningPlanModal learnerId="1" learnerName="Example learner" onClose={() => {}} readOnly />);
    const row = (await screen.findByText('Imported module')).closest('tr')!;
    expect(within(row).getByText(hours == null ? 'Unavailable' : '120h')).toBeVisible();
    expect(screen.getAllByText(hours == null ? 'Unavailable' : '150h').length).toBeGreaterThan(1);
    expect(screen.queryByText('160h 24m')).not.toBeInTheDocument();
    if (hours == null) expect(screen.queryByText('0h')).not.toBeInTheDocument();
  });
});
