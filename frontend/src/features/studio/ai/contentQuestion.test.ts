import { expect, it } from 'vitest';
import cases from './contentQuestionCases.json';
import { isContentQuestion } from './contentQuestion';
import { intelligenceTopics } from './intelligence';
import { platformMatches } from './platformKnowledge';

it.each(cases.teaching)('keeps teaching on the content path: %s', text => {
  expect(isContentQuestion(text)).toBe(true);
  expect(intelligenceTopics(text)).toEqual([]);
  expect(platformMatches(text)).toEqual([]);
});

it.each(cases.personal)('preserves canonical learner facts: %s', text => {
  expect(isContentQuestion(text)).toBe(false);
  expect(intelligenceTopics(text).length).toBeGreaterThan(0);
});

it.each(cases.navigation)('preserves navigation intent: %s', text => {
  expect(isContentQuestion(text)).toBe(false);
});
