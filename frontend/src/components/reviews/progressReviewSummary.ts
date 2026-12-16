import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';

export type ProgressReviewSummaryDefinition = Pick<ReviewInstanceFormDefinition,
  'sections' | 'migratedForm' | 'progressReviewCompletion'>;

export function progressReviewSummaryField(definition: ProgressReviewSummaryDefinition) {
  if (!definition.migratedForm || !definition.progressReviewCompletion?.enabled) return undefined;
  return definition.sections.flatMap(section => section.fields)
    .find(field => field.id === definition.progressReviewCompletion!.summaryFieldId);
}

/** Display the existing mapped answer in a Meeting Summary step without changing the template. */
export function progressReviewFormSections(definition: ProgressReviewSummaryDefinition) {
  const summary = progressReviewSummaryField(definition);
  if (!summary) return definition.sections;
  const source = definition.sections.find(section => section.fields.includes(summary))!;
  const field = { ...summary, title: 'Meeting Summary', required: false,
    configuration: { ...summary.configuration, respondentRoles: [] } };
  if (source.fields.length === 1 || source.title.trim().toLowerCase() === 'meeting summary') {
    return definition.sections.map(section => section === source
      ? { ...section, title: 'Meeting Summary', fields: section.fields.map(item => item === summary ? field : item) }
      : section);
  }
  return [
    ...definition.sections.map(section => section === source
      ? { ...section, fields: section.fields.filter(item => item !== summary) } : section),
    { ...source, id: `meeting-summary-${summary.id}`, title: 'Meeting Summary', fields: [field],
      displayOrder: Math.max(...definition.sections.map(section => section.displayOrder)) + 1 },
  ];
}
