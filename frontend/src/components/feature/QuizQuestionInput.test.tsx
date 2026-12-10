import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { QuizQuestion } from '@/api/quizzes';
import { QuestionInput } from './QuizQuestionInput';

afterEach(cleanup);

const base = {
  id: 7, text: 'Synthetic question', points: 4,
  answers: [{ id: 10, text: 'Alpha' }, { id: 11, text: 'Beta' }],
} as QuizQuestion;

describe('shared quiz input without a route or learner session', () => {
  it.each(['single_choice', 'true_false', 'multiple_choice'] as const)('%s preserves answer IDs', type => {
    const onChange = vi.fn();
    render(<QuestionInput question={{ ...base, type }} value={undefined} onChange={onChange} />);
    fireEvent.click(screen.getByText('Beta'));
    expect(onChange).toHaveBeenCalledWith(type === 'multiple_choice' ? [11] : 11);
  });

  it('fill gap preserves the entered text', () => {
    const onChange = vi.fn();
    render(<QuestionInput question={{ ...base, type: 'fill_gap' }} value="" onChange={onChange} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My answer' } });
    expect(onChange).toHaveBeenCalledWith('My answer');
  });

  it('keywords preserves other entries', () => {
    const onChange = vi.fn();
    render(<QuestionInput question={{ ...base, type: 'keywords', answerCount: 2 }} value={['One', '']} onChange={onChange} />);
    fireEvent.change(screen.getAllByRole('textbox')[1], { target: { value: 'Two' } });
    expect(onChange).toHaveBeenCalledWith(['One', 'Two']);
  });

  it('ordering emits the complete reordered ID list', () => {
    const onChange = vi.fn();
    render(<QuestionInput question={{ ...base, type: 'ordering' }} value={[10, 11]} onChange={onChange} />);
    fireEvent.click(screen.getAllByRole('button')[1]);
    expect(onChange).toHaveBeenCalledWith([11, 10]);
  });

  it.each(['matching', 'image_matching'] as const)('%s preserves stable pair keys', type => {
    const onChange = vi.fn();
    render(<QuestionInput question={{ ...base, type, rightOptions: ['Match'], answers: [
      { id: 10, left: 'Label', leftKey: '10', imageUrl: type === 'image_matching' ? '/synthetic.png' : undefined },
    ] }} value={{ other: 'Retained' }} onChange={onChange} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Match' } });
    expect(onChange).toHaveBeenCalledWith({ other: 'Retained', '10': 'Match' });
    if (type === 'image_matching') expect(screen.getByRole('img')).toHaveAttribute('src', '/synthetic.png');
  });
});
