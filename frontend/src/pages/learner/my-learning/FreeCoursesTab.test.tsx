import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  fetchLearnerFreeCourse,
  fetchLearnerFreeCourses,
  markFreeCourseActivityComplete,
  peekLearnerFreeCourses,
  type FreeCourse,
  type FreeCourseSummary,
} from '@/api/freeCourses';
import { FreeCoursesTab } from './FreeCoursesTab';

vi.mock('@/api/freeCourses', () => ({
  fetchLearnerFreeCourses: vi.fn(),
  fetchLearnerFreeCourse: vi.fn(),
  markFreeCourseActivityComplete: vi.fn(),
  peekLearnerFreeCourses: vi.fn(),
}));
vi.mock('./FreeCourseMaterial', () => ({
  FreeCourseMaterial: ({ activity }: { activity: { title: string } }) => <div>Material: {activity.title}</div>,
}));
vi.mock('./FreeCourseQuiz', () => ({
  FreeCourseQuiz: ({ readOnly }: { readOnly?: boolean }) => <div>{readOnly ? 'Read-only quiz preview' : 'Interactive quiz'}</div>,
}));
vi.mock('./SubjectWorkspace', async importOriginal => ({ ...await importOriginal<typeof import('./SubjectWorkspace')>(), Cover: ({ title }: { title: string }) => <div>Cover {title}</div> }));
vi.mock('@/api/learnerCertificates', () => ({ fetchLearnerCertificateTemplate: vi.fn(async () => ({ template: null, csrfToken: '' })) }));

const summary: FreeCourseSummary = {
  freeCourseId: 'FREE-1', courseName: 'Canonical course', description: 'Description', coverImageUrl: '',
  weekCount: 2, activityCount: 2, completedActivities: 0, progressPercentage: 0,
  plannedHours: 2,
  ksbAchievement: { evidenceCount: 0, achievedEvidenceCount: 0, achievedDefinitionCount: 0, definitions: [] },
};
const detail: FreeCourse = {
  freeCourseId: 'FREE-1', courseName: 'Canonical course', description: 'Description', coverImageUrl: '',
  ksbAchievement: { evidenceCount: 0, achievedEvidenceCount: 0, achievedDefinitionCount: 0, definitions: [] },
  weeks: [
    { weekId: 'W-1', weekNumber: 1, weekTitle: 'First week', displayOrder: 0, activities: [
      { componentId: 'C-1', title: 'Read first', type: 'reading', contentHtml: '<p>Body</p>', completed: false },
    ] },
    { weekId: 'W-2', weekNumber: 2, weekTitle: 'Second week', displayOrder: 1, activities: [
      { componentId: 'Q-1', title: 'Final quiz', type: 'quiz', quizId: '7', completed: false },
    ] },
  ],
};

function mount(kind: 'commercial' | 'apprenticeship' = 'commercial', readOnly = false) {
  return render(<MemoryRouter><FreeCoursesTab kind={kind} id="19" readOnly={readOnly} /></MemoryRouter>);
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(peekLearnerFreeCourses).mockReturnValue(undefined);
  vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([summary]);
  vi.mocked(fetchLearnerFreeCourse).mockResolvedValue(detail);
  vi.mocked(markFreeCourseActivityComplete).mockResolvedValue(undefined);
});

describe('assigned Free Courses learner flow', () => {
  it('shows previously accepted ledger time without awarding completion', async () => {
    vi.mocked(fetchLearnerFreeCourse).mockResolvedValue({ ...detail, acceptedActualSeconds: 137310 });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    expect(await screen.findByText(/Free Course Actual: 137,310 seconds/)).toBeVisible();
    expect(screen.getByText(/Tracked separately from your main programme hours/)).toBeVisible();
    expect(screen.getByText('0 of 2 completed')).toBeVisible();
    expect(markFreeCourseActivityComplete).not.toHaveBeenCalled();
  });
  it('keeps existing completion separate from additional accepted time', async () => {
    vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([
      { ...summary, completedActivities: 2, progressPercentage: 100, acceptedActualSeconds: 68427 },
    ]);
    vi.mocked(fetchLearnerFreeCourse).mockResolvedValue({
      ...detail, acceptedActualSeconds: 68427,
      weeks: detail.weeks.map(week => ({ ...week, activities: week.activities.map(activity => ({
        ...activity, completed: true, is_completed: true,
      })) })),
    });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    expect(await screen.findByText(/Free Course Actual: 68,427 seconds/)).toBeVisible();
    expect(screen.getByText('2 of 2 completed')).toBeVisible();
    expect(markFreeCourseActivityComplete).not.toHaveBeenCalled();
  });
  it.each(['commercial', 'apprenticeship'] as const)('loads cards first and %s details only after opening', async kind => {
    mount(kind);
    const card = await screen.findByRole('button', { name: /Canonical course/ });
    expect(screen.getByText('0 of 2 completed')).toBeVisible();
    expect(fetchLearnerFreeCourse).not.toHaveBeenCalled();

    fireEvent.click(card);
    expect(await screen.findByText('Material: Read first')).toBeVisible();
    expect(fetchLearnerFreeCourse).toHaveBeenCalledWith(kind, '19', 'FREE-1', false);
    expect(screen.getByText('First week')).toBeVisible();
    expect(screen.getByText('Second week')).toBeVisible();
  });

  it('shows activity completion and course actual hours on the card', async () => {
    vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([{
      ...summary, completedActivities: 1, progressPercentage: 50,
      acceptedActualSeconds: 5400, plannedHours: 4,
    }]);
    mount();
    expect(await screen.findByText('1 of 2 completed')).toBeVisible();
    expect(screen.getByText('Actual: 1.5h')).toBeVisible();
    expect(screen.queryByText(/of 4h/)).not.toBeInTheDocument();
  });

  it.each([undefined, 0, -1, Number.NaN])('hides the hours row without positive actual time (%s)', async acceptedActualSeconds => {
    vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([{ ...summary, acceptedActualSeconds }]);
    mount();
    await screen.findByRole('button', { name: /Canonical course/ });
    expect(screen.queryByText(/Actual:/)).not.toBeInTheDocument();
  });

  it.each(['commercial', 'apprenticeship'] as const)('keeps actual hours on their own course for %s', async kind => {
    vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([
      { ...summary, acceptedActualSeconds: 8964 },
      { ...summary, freeCourseId: 'FREE-2', courseName: 'Untimed course' },
      { ...summary, freeCourseId: 'FREE-3', courseName: 'Short activity course', acceptedActualSeconds: 1 },
    ]);
    mount(kind);
    expect(await screen.findByText('Actual: 2.49h')).toBeVisible();
    expect(screen.getByText('Actual: <0.01h')).toBeVisible();
    expect(screen.getAllByText(/Actual:/)).toHaveLength(2);
    expect(screen.getByRole('button', { name: /Untimed course/ })).not.toHaveTextContent('Actual:');
  });

  it('keeps completion visible after the isolated save succeeds', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as complete' }));
    await waitFor(() => expect(markFreeCourseActivityComplete).toHaveBeenCalledWith('commercial', '19', 'C-1'));
    expect(await screen.findByText('1 of 2 completed')).toBeVisible();
  });

  it('keeps staff preview read-only for materials and quizzes', async () => {
    mount('commercial', true);
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    expect(await screen.findByText(/Staff preview is read-only/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Mark as complete' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Final quiz/ }));
    expect(await screen.findByText('Read-only quiz preview')).toBeVisible();
  });

  it.each([
    ['learner', false],
    ['coach preview', true],
  ] as const)('shows independent KSB achievement in the %s UI', async (_label, readOnly) => {
    vi.mocked(fetchLearnerFreeCourse).mockResolvedValue({
      ...detail,
      ksbAchievement: {
        evidenceCount: 3,
        achievedEvidenceCount: 2,
        achievedDefinitionCount: 1,
        definitions: [
          { standardKsbId: '11', code: 'K1', description: 'Resolved', resolved: true, evidenceCount: 2, achievedEvidenceCount: 2, achieved: true },
          { standardKsbId: null, code: 'S-old', description: 'Historical', resolved: false, evidenceCount: 1, achievedEvidenceCount: 0, achieved: false },
        ],
      },
    });
    mount('commercial', readOnly);
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    expect(await screen.findByRole('region', { name: 'Free Course KSB achievement' })).toBeVisible();
    expect(screen.getByText('1 of 2 achieved')).toBeVisible();
    expect(screen.getByText(/2 of 3 evidence records achieved/)).toBeVisible();
    expect(screen.getByText('K1: Achieved')).toBeVisible();
    expect(screen.getByText('S-old: Evidence retained')).toBeVisible();
  });

  it('shows the existing empty state when nothing is assigned', async () => {
    vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([]);
    mount();
    expect(await screen.findByText('No free courses yet')).toBeVisible();
  });
});


describe('migrated activity states', () => {
  it('counts a completion without a date and resumes the viewed incomplete reading', async () => {
    vi.mocked(fetchLearnerFreeCourse).mockResolvedValue({ ...detail, weeks: [
      { ...detail.weeks[0], activities: [
        { ...detail.weeks[0].activities[0], completed: false, is_completed: true,
          activity_state: 'completed', completed_at: null },
        { componentId: 'READ-2', title: 'Read next', type: 'reading', contentHtml: '<p>Next</p>',
          is_completed: false, activity_state: 'reading_viewed' },
      ] },
    ] });
    mount();
    fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
    expect(await screen.findByText('Material: Read next')).toBeVisible();
    expect(screen.getByText('1 of 2 completed')).toBeVisible();
    expect(screen.getByText(/Viewed/)).toBeVisible();
    expect(markFreeCourseActivityComplete).not.toHaveBeenCalled();
  });
});

it('counts historical denominator rows and opens them only for review', async () => {
  const native = Array.from({ length: 24 }, (_, i) => ({ componentId: `N${i}`, title: `Native ${i}`,
    type: 'reading', contentHtml: '<p>Retained</p>', is_completed: true }));
  const historical = Array.from({ length: 6 }, (_, i) => ({ componentId: `history:H${i}`, title: `Historical ${i}`,
    type: 'quiz', historyOnly: true, quizId: null, is_completed: false }));
  vi.mocked(fetchLearnerFreeCourses).mockResolvedValue([{ ...summary, activityCount: 30, completedActivities: 24 }]);
  vi.mocked(fetchLearnerFreeCourse).mockResolvedValue({ ...detail,
    activityOrder: [...native, ...historical].map(a => a.componentId),
    weeks: [{ ...detail.weeks[0], activities: native }, { ...detail.weeks[1], activities: historical }] });
  mount();
  fireEvent.click(await screen.findByRole('button', { name: /Canonical course/ }));
  expect(await screen.findByText('24 of 30 completed')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /Historical 0/ }));
  expect(await screen.findByText('Read-only quiz preview')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Mark as complete' })).not.toBeInTheDocument();
  expect(markFreeCourseActivityComplete).not.toHaveBeenCalled();
});
