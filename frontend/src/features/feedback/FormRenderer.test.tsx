import { useState } from 'react';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { FeedbackAnswerValue, FeedbackQuestion, FeedbackSection } from '@/api/feedback';
import { FormRenderer } from './FormRenderer';
import { missingRequiredQuestionIds } from './formPresentation';
import { previewQuestionScore, scoringReadiness } from './scorePreview';

afterEach(cleanup);
const question: FeedbackQuestion = {
  id: 7, type: 'yes_no_link', text: 'Would you like an information session?', required: true, helpText: '',
  config: { linkLabel: 'Book an information session', linkUrl: 'https://example.com/book',
    analytics: { scoring: 'options', optionScores: { yes: 100, no: 0 } } },
};
const section: FeedbackSection = { title: 'Next steps', description: '', questions: [question] };

function Respondent() {
  const [answers, setAnswers] = useState<Record<string, FeedbackAnswerValue>>({});
  return <FormRenderer sections={[section]} answers={answers} onChange={(id, value) => setAnswers(previous => ({ ...previous, [id]: value }))} />;
}

it('reveals the configured link only for Yes and removes it again for No', async () => {
  render(<Respondent />);
  const group = screen.getByRole('radiogroup', { name: /Would you like/ });
  expect(group).toHaveAttribute('aria-required', 'true');
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  await userEvent.click(within(group).getByRole('radio', { name: 'Yes' }));
  const link = screen.getByRole('link', { name: 'Book an information session' });
  expect(link).toHaveAttribute('href', 'https://example.com/book');
  expect(link).toHaveAttribute('target', '_blank');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  await userEvent.click(within(group).getByRole('radio', { name: 'No' }));
  expect(within(group).getByRole('radio', { name: 'No' })).toBeChecked();
  expect(within(group).getByRole('radio', { name: 'Yes' })).not.toBeChecked();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('supports keyboard selection and treats No as a complete required answer', async () => {
  render(<Respondent />);
  await userEvent.tab();
  expect(screen.getByRole('radio', { name: 'Yes' })).toHaveFocus();
  await userEvent.keyboard(' ');
  expect(screen.getByRole('link')).toBeInTheDocument();
  await userEvent.keyboard('{ArrowRight}');
  expect(screen.getByRole('radio', { name: 'No' })).toBeChecked();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  expect(missingRequiredQuestionIds(section, {})).toEqual(new Set([7]));
  expect(missingRequiredQuestionIds(section, { 7: 'no' }).size).toBe(0);
  expect(missingRequiredQuestionIds(section, { 7: false }).size).toBe(0);
});

it.each(['yes', true])('restores saved Yes (%s) in a read-only response', answer => {
  render(<FormRenderer sections={[section]} answers={{ 7: answer }} readOnly />);
  expect(screen.getByRole('radio', { name: 'Yes' })).toBeChecked();
  expect(screen.getByRole('radio', { name: 'Yes' })).toBeDisabled();
  expect(screen.getByRole('link', { name: 'Book an information session' })).toBeInTheDocument();
});

it('keeps preview answers local and supports separate unsaved questions with identical text', async () => {
  const onChange = vi.fn();
  const unsaved = { ...question, id: undefined };
  render(<FormRenderer sections={[{ ...section, questions: [unsaved, unsaved] }]} answers={{}} onChange={onChange} readOnly preview />);
  const groups = screen.getAllByRole('radiogroup');
  await userEvent.click(within(groups[0]).getByRole('radio', { name: 'Yes' }));
  await userEvent.click(within(groups[1]).getByRole('radio', { name: 'No' }));
  expect(within(groups[0]).getByRole('radio', { name: 'Yes' })).toBeChecked();
  expect(screen.getAllByRole('link')).toHaveLength(1);
  expect(onChange).not.toHaveBeenCalled();
});

it.each(['javascript:alert(1)', 'data:text/html,test', '//example.com', 'https://', 'https://example.com/with space'])('never renders an unsafe or invalid destination: %s', linkUrl => {
  render(<FormRenderer sections={[{ ...section, questions: [{ ...question, config: { ...question.config, linkUrl } }] }]} answers={{ 7: 'yes' }} />);
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('preserves the original Yes / No field and its preview behavior', () => {
  render(<FormRenderer sections={[{ ...section, questions: [{ ...question, type: 'yes_no' }] }]} answers={{ 7: 'yes' }} readOnly preview />);
  expect(screen.getByRole('radio', { name: 'Yes' })).toBeChecked();
  expect(screen.getByRole('radio', { name: 'Yes' })).toBeDisabled();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('uses both Yes and No scores and requires both before publication', () => {
  expect(scoringReadiness(question).state).toBe('ready');
  for (const answer of ['yes', true]) expect(previewQuestionScore(question, answer)).toBe(100);
  for (const answer of ['no', false]) expect(previewQuestionScore(question, answer)).toBe(0);
  expect(scoringReadiness({ ...question, config: { ...question.config, analytics: { scoring: 'options', optionScores: { yes: 100 } } } }).state).toBe('incomplete');
});
