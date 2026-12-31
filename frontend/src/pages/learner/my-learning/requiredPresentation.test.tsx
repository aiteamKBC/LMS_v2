import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { StudentActivityPanel } from './SubjectWorkspace';
import type { LearnerDetail } from '@/api/learnerDetail';
import { buildUnifiedLearningSummary } from './learningSummary';
import { certificateEligible, subjectMapWeeks } from './subjectLearning';
import type { StudentActivityItem } from '@/api/studentActivity';
import { SubjectActivityWorkspace } from './SubjectActivityWorkspace';

vi.mock('@/api/learnerCertificates', () => ({ fetchLearnerCertificateTemplate: async () => ({ template: null, csrfToken: '' }) }));
vi.mock('@/hooks/useWebPointPlan', () => ({ useWebPointPlan: () => ({ data: null, loading: false, error: '' }) }));
vi.mock('./CombinedStudentMaterial', () => ({ CombinedStudentMaterial: () => <div>Required material</div> }));
vi.mock('./DeferredStudentMaterial', () => ({ DeferredStudentMaterial: () => <div>Required material</div> }));
afterEach(cleanup);

const required = { componentId: 'R', component: 'Core reading', module: 'Sample course', moduleId: 'M',
  week: 'Week 1', weekId: 'W', sessionDate: '2026-12-01', expectedOtjh: 1, type: 'reading', contentAvailable: true };
const optional = { ...required, componentId: 'O', component: '', expectedOtjh: 0 };
const detail = { id: '11', name: 'Sample learner', programme: 'Sample programme', modules: ['Sample course'], week: [],
  components: [required], quizAttempts: [], videoProgress: [], componentProgress: [{ componentId: 'O', completed: true }] } as unknown as LearnerDetail;
const facts = { detail: { ...detail, components: [required, optional] }, activity: null };
const metadata = { covers: {}, current_subjects: [{ id: 'M', title: 'Sample course' }], builder_subjects: {} };

it.each(['commercial', 'apprenticeship'])('keeps full progress but only shows supplied required activities and no filter (%s)', kind => {
  render(<MemoryRouter initialEntries={[`/learner/my-learning/${kind}/11?subject=current%3AM&filter=all`]}>
    <StudentActivityPanel kind={kind} learnerId="11" real={detail} data={null} resolvedMetadata={metadata}
      schedule={{ modules: [], moduleLinks: {}, generatedAt: '' }} loading={false} error={null} onRetry={() => {}}
      requiredActivitiesOnly progressFacts={facts} />
  </MemoryRouter>);
  expect(screen.queryByRole('button', { name: 'All activities' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Required only' })).toBeNull();
  const moduleProgress = screen.getByRole('region', { name: 'Module progress' });
  expect(within(moduleProgress).getByText('1 of 2 completed')).toBeVisible();
  expect(within(moduleProgress).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
  expect(screen.getAllByText('Core reading').length).toBeGreaterThan(0);
});

it('retains the existing filter when the setting is absent', () => {
  render(<MemoryRouter initialEntries={['/learner/my-learning/commercial/11?subject=current%3AM&activity=R']}>
    <StudentActivityPanel kind="commercial" learnerId="11" real={detail} data={null} resolvedMetadata={metadata}
      schedule={{ modules: [], moduleLinks: {}, generatedAt: '' }} loading={false} error={null} onRetry={() => {}} />
  </MemoryRouter>);
  expect(screen.getByRole('button', { name: 'All activities' })).toBeVisible();
});

it('accounting facts use the existing summary, week grouping and certificate rules', () => {
  const original = { ...facts.detail, components: [required, { ...optional, component: 'Extra practice', resourceUrl: '/extra.pdf' }] };
  const before = buildUnifiedLearningSummary(null, original, metadata);
  const after = buildUnifiedLearningSummary(null, facts.detail, metadata);
  expect(after.activityCount).toBe(before.activityCount);
  expect(after.completedActivityCount).toBe(before.completedActivityCount);
  expect(after.percent).toBe(before.percent);
  expect(subjectMapWeeks(after.subjects[0]).map(week => [week.id, week.activities.length]))
    .toEqual(subjectMapWeeks(before.subjects[0]).map(week => [week.id, week.activities.length]));
  expect(certificateEligible(after.subjects[0], null)).toBe(certificateEligible(before.subjects[0], null));
});

it('keeps paired Reading + Quiz sidebar counts while hiding optional rows', () => {
  const reading: StudentActivityItem = { activity_id: 'reading', source_activity_id: 1, catalogue_kind: 'material',
    group_id: 1, group_name: 'Sample course', activity: 'Required reading', category: 'Reading + Quiz',
    date: '2026-12-01', status: 'completed', completed: true, actual: 1, planned: 1,
    planned_hours_mapped: true, hours_mapped: true, quiz_score: null, quiz_maximum_score: null };
  const quiz = { ...reading, activity_id: 'quiz', source_activity_id: 2, catalogue_kind: 'quiz', category: 'Quiz',
    source_material_activity_id: 'reading', activity: 'Companion quiz', completed: false, planned: 0 };
  const extra = { ...reading, activity_id: 'optional', category: 'Reading', activity: '', planned: 0 };
  const subject = buildUnifiedLearningSummary({ activities: [reading, quiz] }, null, { covers: {} }).subjects[0];
  const full = buildUnifiedLearningSummary({ activities: [reading, quiz, extra] }, null, { covers: {} }).subjects[0];
  render(<MemoryRouter><SubjectActivityWorkspace subject={subject} weeks={subjectMapWeeks(subject)}
    accountingWeeks={subjectMapWeeks(full)} requiredActivitiesOnly kind="commercial" learnerId="11"
    search="" progress={<span>Original progress</span>} renderActivity={() => <span>Required material</span>}
    renderWeekProgress={() => null} /></MemoryRouter>);
  const sidebar = screen.getByRole('complementary', { name: 'Module activities' });
  expect(within(sidebar).getByText(/1 done/).closest('p')).toHaveTextContent(/2 components.*1 done/);
  expect(within(sidebar).getByRole('button', { name: /Week 1.*2 components/ })).toBeVisible();
  expect(within(sidebar).queryByText(/3 components/)).toBeNull();
  expect(within(sidebar).queryByRole('group', { name: 'Activity filter' })).toBeNull();
});
