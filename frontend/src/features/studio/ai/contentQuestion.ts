import patterns from './contentQuestionPatterns.json';

const context = new RegExp(patterns.context, 'i');
const question = new RegExp(patterns.question, 'i');
const learnerRequest = new RegExp(patterns.learnerRequest, 'i');

/** Explicit teaching requests take precedence over incidental "next/recommend".
 * Personal and mixed requests retain the canonical learner-information route.
 * The backend uses the same patterns and still enforces the selected scope.
 */
export function isContentQuestion(text: string): boolean {
  return context.test(text) && question.test(text) && !learnerRequest.test(text);
}
