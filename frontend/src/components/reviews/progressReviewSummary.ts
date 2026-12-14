import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';

export type ProgressReviewSummaryDefinition = Pick<ReviewInstanceFormDefinition,
  'sections' | 'migratedForm' | 'progressReviewCompletion'>;

export function progressReviewSummaryField(definition: ProgressReviewSummaryDefinition) {
  if (!definition.migratedForm || !definition.progressReviewCompletion?.enabled) return undefined;
  return definition.sections.flatMap(section => section.fields)
    .find(field => field.id === definition.progressReviewCompletion!.summaryFieldId);
}

/** The summary lives in its separate popup/addendum. Keep the full saved definition and answers intact. */
export function progressReviewFormSections(definition: ProgressReviewSummaryDefinition) {
  const summary = progressReviewSummaryField(definition);
  if (!summary) return definition.sections;
  return definition.sections.flatMap(section => {
    if (!section.fields.some(field => field.id === summary.id)) return [section];
    const fields = section.fields.filter(field => field.id !== summary.id);
    return fields.length ? [{ ...section, fields }] : [];
  });
}
