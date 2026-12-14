import { useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReviewSectionDefinition } from '@/api/reviewInstances';
import { COMPETENCE_LEVELS } from '@/mocks/enrolment-console';
import { SkillsRadarSection } from './SkillsRadarSection';

afterEach(cleanup);
const levels = [...COMPETENCE_LEVELS].reverse().map(level => ({ value: String(level.score), label: `${level.label} — ${level.help}` }));
const oldLevels = Array.from({ length: 5 }, (_, i) => ({ value: String(i + 1), label: `Original level ${i + 1}` }));

function section(legacy = false): ReviewSectionDefinition {
  const scale = legacy ? oldLevels : levels;
  return { id: 'radar', title: 'Skills Radar', enabled: true, displayOrder: 0, estimatedMinutes: 0,
    fields: ['Programme A', 'Programme B'].flatMap((standard, standardIndex) => ['learner', 'coach', 'goal'].map((kind, index) => ({
      id: `${standardIndex}:${kind}`, title: `Example skill ${kind}`, fieldType: 'list_item', displayOrder: standardIndex * 3 + index, required: false,
      configuration: { options: scale.map(level => level.value), skillsRadar: {
        questionId: `question-${standardIndex}`, standardId: String(standardIndex), standard, question: `Example skill ${standardIndex}`,
        kind, role: kind === 'learner' ? 'participant' : 'advisor', levels: scale,
        ...(kind === 'coach' ? { baseline: [{ role: 'participant', value: '5', at: '2026-11-01' }], baselineLevels: oldLevels } : {}),
      } },
    }))) };
}

function Editable({ respondentRole }: { respondentRole?: 'participant' | 'employer' }) {
  const [answers, setAnswers] = useState<Record<string, unknown>>({});
  return <SkillsRadarSection section={section()} answers={answers} respondentRole={respondentRole}
    onAnswerChange={(key, value) => setAnswers(current => ({ ...current, [key]: value }))} />;
}

describe('Skills Radar nine-point assessments', () => {
  it.each(['0', '1'])('allows the coach to save a nine-point assessment and goal for standard %s', standard => {
    render(<Editable />);
    fireEvent.change(screen.getByRole('combobox', { name: 'Skills Radar standard' }), { target: { value: standard } });
    fireEvent.click(screen.getByRole('button', { name: `Assess Example skill ${standard}` }));
    const coach = screen.getByRole('group', { name: 'Coach assessment' });
    expect(within(coach).getAllByRole('radio')).toHaveLength(9);
    fireEvent.click(within(coach).getByRole('radio', { name: /^Champion/ }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Goal' }), { target: { value: '9' } });
    expect(within(screen.getByRole('dialog')).getByText('Achieved')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(screen.getByRole('img', { name: 'Coach assessment: 9' })).toHaveStyle({ width: '100%' });
    expect(screen.getByText('Goal: 9')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: `Assess Example skill ${standard}` }));
    expect(screen.getByRole('radio', { name: /^Champion/ })).toBeChecked();
    expect(screen.getByRole('combobox', { name: 'Goal' })).toHaveValue('9');
  });

  it('allows the learner to select nine but keeps the coach goal locked', () => {
    render(<Editable respondentRole="participant" />);
    fireEvent.click(screen.getByRole('button', { name: 'Assess Example skill 0' }));
    expect(screen.getAllByRole('radio')).toHaveLength(9);
    fireEvent.click(screen.getByRole('radio', { name: /^Champion/ }));
    expect(screen.getByRole('radio', { name: /^Champion/ })).toBeChecked();
    expect(screen.getByRole('combobox', { name: 'Goal' })).toBeDisabled();
    expect(within(screen.getByRole('group', { name: 'Coach assessment' })).queryByRole('radio')).not.toBeInTheDocument();
  });

  it('keeps employer viewing read only', () => {
    const change = vi.fn();
    render(<SkillsRadarSection section={section()} answers={{ '0:coach': '9' }} respondentRole="employer" onAnswerChange={change} />);
    fireEvent.click(screen.getByRole('button', { name: 'Assess Example skill 0' }));
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Goal' })).toBeDisabled();
    expect(change).not.toHaveBeenCalled();
  });

  it('preserves a saved five-point scale and its full bar in historical views', () => {
    render(<SkillsRadarSection section={section(true)} answers={{ '0:coach': '5', '0:goal': '5' }} readOnly onAnswerChange={vi.fn()} />);
    expect(screen.getByRole('img', { name: 'Coach assessment: 5' })).toHaveStyle({ width: '100%' });
    fireEvent.click(screen.getByRole('button', { name: 'Assess Example skill 0' }));
    const radios = screen.getAllByRole('radio');
    expect(radios).toHaveLength(5);
    radios.forEach(radio => expect(radio).toBeDisabled());
    expect(screen.getByRole('radio', { name: 'Original level 5' })).toBeChecked();
    expect(screen.queryByRole('radio', { name: /^Champion/ })).not.toBeInTheDocument();
  });

  it('labels the imported reference on its own old scale alongside new nine-point assessments', () => {
    render(<SkillsRadarSection section={section()} answers={{ '0:coach': '9' }} onAnswerChange={vi.fn()} />);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Show history' }));
    fireEvent.click(screen.getByText(/Imported Aptem reference/));
    expect(screen.getByText(/Imported learner assessment: 5 \/ 5 — Original level 5/)).toBeVisible();
    expect(screen.getByRole('img', { name: 'Coach assessment: 9' })).toHaveStyle({ width: '100%' });
  });
});
