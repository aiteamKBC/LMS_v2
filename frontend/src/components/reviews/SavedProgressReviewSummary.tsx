import { progressReviewSummaryField, type ProgressReviewSummaryDefinition } from './progressReviewSummary';

export function SavedProgressReviewSummary({ definition }: { definition: ProgressReviewSummaryDefinition }) {
  const answer = progressReviewSummaryField(definition)?.answer;
  if (typeof answer !== 'string' || !answer.trim()) return null;
  return <details className="rounded-xl border border-primary-100 bg-white p-4 text-sm text-foreground-800">
    <summary className="cursor-pointer font-bold">{definition.progressReviewCompletion?.summarySavedAt ? 'Saved Meeting Summary' : 'Meeting Summary draft'}</summary>
    <p className="mt-3 whitespace-pre-wrap break-words">{answer}</p>
  </details>;
}
