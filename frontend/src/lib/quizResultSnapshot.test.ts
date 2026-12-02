import { describe, expect, it } from 'vitest';
import type { QuizQuestion } from '@/api/quizzes';
import { resolveQuizResultSnapshot } from './quizResultSnapshot';

const live = { id: 1, text: 'Changed question', type: 'single_choice', points: 9,
  imageUrl: 'https://example.invalid/new.png', answers: [{ id: 4, text: 'Changed choice' }, { id: 5, text: 'Changed key' }] } as QuizQuestion;
const saved = { questionId: 1, questionText: 'Original question', type: 'single_choice', possible: 0,
  imageUrl: 'https://example.invalid/saved.png', chosenText: 'Saved choice', correctText: 'Saved key',
  chosenAnswerId: [4], correctAnswerId: [5], correct: false, earned: 0 };

describe('historical result snapshots', () => {
  it('keeps every saved field and zero scores after live edits or removal', () => {
    const original = structuredClone(saved);
    expect(resolveQuizResultSnapshot(saved, live)).toEqual(resolveQuizResultSnapshot(saved));
    expect(resolveQuizResultSnapshot(saved, live).possible).toBe(0);
    expect(saved).toEqual(original);
  });
  it('preserves explicit empty text, no selection and no image', () => {
    const result = resolveQuizResultSnapshot({ ...saved, questionText: '', chosenText: null, correctText: '', imageUrl: '' }, live);
    expect(result).toMatchObject({ questionText: '', chosenAnswer: null, correctAnswer: '', imageUrl: '' });
  });
  it('falls back per missing legacy field', () => {
    const result = resolveQuizResultSnapshot({ questionId: 1, questionText: 'Saved', chosenAnswerId: 4, correctAnswerId: [5], correct: false, earned: 0 }, live);
    expect(result).toMatchObject({ questionText: 'Saved', chosenAnswer: 'Changed choice', correctAnswer: 'Changed key', possible: 9 });
  });
  it('uses saved options for incomplete answer labels and never supplements them', () => {
    const result = resolveQuizResultSnapshot({ questionId: 1, chosenAnswerId: 4, correctAnswerId: [5], correct: false, earned: 0,
      answerOptions: [{ id: 4, text: 'Original choice' }] }, live);
    expect(result.chosenAnswer).toBe('Original choice');
    expect(result.correctAnswer).toBe('Answer text unavailable for this historical attempt');
  });
  it('retains legacy structural answer display', () => {
    const result = resolveQuizResultSnapshot({ questionId: 1, earned: 0, correct: false }, { ...live, type: 'fill_gap' });
    expect(result.correctAnswer).toBe('Changed choice / Changed key');
  });
});
