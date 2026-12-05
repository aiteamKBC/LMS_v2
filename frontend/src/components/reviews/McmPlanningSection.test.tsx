import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import type { McmPlanning, McmTarget } from '@/api/reviewInstances';
import { McmPlanningSection } from './McmPlanningSection';
import { mcmPlanningFields, mcmSummaryAnswers, planningDisplayFields, progressReviewTargetAnswer, reviewPlanningFields } from './McmPlanningSection.helpers';

afterEach(cleanup);

const previous: McmTarget = {
  id: 'prior-goal', focus: 'Finish module one', evidence: 'Portfolio entry', dueAt: '2026-06-15T09:00:00Z',
};
const planning: McmPlanning = {
  targets: [], legacyTargets: [], previousInstanceId: 'mcm-1', previousTargets: [previous], previousOutcomes: {},
};

it('shows the prior agreed deadline and records its outcome in the current MCM', () => {
  const onOutcomeChange = vi.fn();
  render(<McmPlanningSection planning={planning} targets={[]} previousOutcomes={{}} readOnly={false}
    onTargetsChange={vi.fn()} onOutcomeChange={onOutcomeChange} />);
  fireEvent.click(screen.getByRole('button', { name: /Targets agreed in the previous MCM/ }));
  expect(screen.getByText(/15 Jun 2026.*10:00 UK time/)).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: /Outcome in this MCM/ }), { target: { value: 'partial' } });
  expect(onOutcomeChange).toHaveBeenCalledWith('prior-goal', 'partial');
});

it('does not show an empty previous-target accordion', () => {
  render(<McmPlanningSection planning={{ ...planning, previousTargets: [] }} targets={[]} previousOutcomes={{}} readOnly={false}
    onTargetsChange={vi.fn()} onOutcomeChange={vi.fn()} />);
  expect(screen.queryByRole('button', { name: /Targets agreed in the previous MCM/ })).not.toBeInTheDocument();
});

it('keeps separate target deadlines in UK time and the previous record read only', () => {
  const target: McmTarget = { id: 'new-goal', focus: 'Prepare module two', evidence: 'Draft report', dueAt: '' };
  const onTargetsChange = vi.fn();
  render(<McmPlanningSection planning={planning} targets={[target]} previousOutcomes={{ 'prior-goal': 'achieved' }} readOnly={false}
    onTargetsChange={onTargetsChange} onOutcomeChange={vi.fn()} />);
  expect(screen.queryByLabelText(/Deadline date and time/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Edit target 1/ }));
  fireEvent.change(screen.getByLabelText(/Deadline date and time/), { target: { value: '2026-06-20T10:30' } });
  expect(onTargetsChange).toHaveBeenCalledWith([{ ...target, dueLocal: '2026-06-20T10:30', dueAt: '2026-06-20T09:30:00.000Z' }]);
  expect(mcmSummaryAnswers([{ ...target, dueAt: '2026-06-20T09:30:00.000Z' }]).evidence).toContain('20 Jun 2026');
  expect(previous.dueAt).toBe('2026-06-15T09:00:00Z');
});

it('keeps entered values while switching between compact target rows', () => {
  const initialTargets: McmTarget[] = [
    { id: 'first', focus: 'Complete unit one', evidence: 'Portfolio one', dueAt: '2026-06-15T09:00:00Z' },
    { id: 'second', focus: 'Complete unit two', evidence: 'Portfolio two', dueAt: '2026-07-15T09:00:00Z' },
  ];
  function Harness() {
    const [targets, setTargets] = useState(initialTargets);
    return <McmPlanningSection planning={planning} targets={targets} previousOutcomes={{}} readOnly={false}
      onTargetsChange={setTargets} onOutcomeChange={vi.fn()} />;
  }
  render(<Harness />);
  expect(screen.getByText('Complete unit one')).toBeVisible();
  expect(screen.getByText('Complete unit two')).toBeVisible();
  expect(screen.queryByRole('textbox', { name: /Target \/ action/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Edit target 1/ }));
  expect(screen.getByRole('textbox', { name: /Target \/ action/ })).toHaveValue('Complete unit one');
  fireEvent.change(screen.getByRole('textbox', { name: /Target \/ action/ }), { target: { value: 'Complete revised unit one' } });
  fireEvent.click(screen.getByRole('button', { name: /Edit target 2/ }));
  expect(screen.getByRole('textbox', { name: /Target \/ action/ })).toHaveValue('Complete unit two');
  fireEvent.click(screen.getByRole('button', { name: /Edit target 1/ }));
  expect(screen.getByRole('textbox', { name: /Target \/ action/ })).toHaveValue('Complete revised unit one');
});

it('opens a new target and moves keyboard focus to its first field', () => {
  function Harness() {
    const [targets, setTargets] = useState<McmTarget[]>([]);
    return <McmPlanningSection planning={planning} targets={targets} previousOutcomes={{}} readOnly={false}
      onTargetsChange={setTargets} onOutcomeChange={vi.fn()} />;
  }
  render(<Harness />);
  fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
  expect(screen.getByRole('button', { name: /Edit target 1/ })).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('textbox', { name: /Target \/ action/ })).toHaveFocus();
});

it('preserves original questions when Curriculum lets the learner answer them', () => {
  const field = (id: string, title: string, respondentRoles: string[]) => ({
    id, title, fieldType: 'text_multiline' as const, required: true, displayOrder: 1,
    configuration: { respondentRoles },
  });
  const section = { id: 'next-month', title: 'Preparing for Next Month', enabled: true,
    estimatedMinutes: 10, displayOrder: 1, fields: [
      field('focus', 'Next Month Focus', ['participant']),
      field('evidence', 'Expected Evidence Next Month', []),
    ] };
  expect(mcmPlanningFields(section)?.preserveOriginal).toBe(true);
});

it('maps both imported progress review families to their agreed actions question', () => {
  const section = { id: 'actions', title: 'Progress Targets & Actions', enabled: true,
    estimatedMinutes: 0, displayOrder: 1, fields: [{ id: 'agreed-actions',
      title: 'Agreed progress targets & actions from this review.', fieldType: 'text_multiline' as const,
      required: true, displayOrder: 1, configuration: {} }] };
  expect(reviewPlanningFields(section, 'PR')?.focus.id).toBe('agreed-actions');
  expect(reviewPlanningFields(section, 'PR_SKILLS_RADAR')?.focus.id).toBe('agreed-actions');
  expect(reviewPlanningFields(section, 'MCM')).toBeNull();
  expect(progressReviewTargetAnswer([previous])).toContain('Deadline: 15 Jun 2026, 10:00 UK time');
});

it('hides a duplicate planning heading while preserving explanatory content', () => {
  const section = { id: 'next-month', title: 'Preparing for Next Month (10 minutes)', enabled: true,
    estimatedMinutes: 10, displayOrder: 1, fields: [] };
  const duplicate = { id: 'heading', title: 'Preparing for Next Month', fieldType: 'title_description' as const,
    required: false, displayOrder: 1, configuration: {} };
  const guidance = { ...duplicate, id: 'guidance', configuration: { description: 'Discuss any barriers.' } };
  expect(planningDisplayFields(section, [duplicate, guidance])).toEqual([guidance]);
});
