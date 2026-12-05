import type { QualityForm, QualityTemplate } from '@/api/coachingQualityReviews';

export function blankQualityForm(template: QualityTemplate, activityDate: string): QualityForm {
  return { header: { employer: '', programme: '', activityDate, startDate: '', endDate: '' }, criteria: Object.fromEntries(template.sections.flatMap(section => section.criteria.filter(item => !item.type || item.type === 'rating').map(item => [item.id, { rating: '', evidence: '' }]))), answers: {}, images: {}, actions: [], sources: [] };
}

export interface QualityCompletionIssue { message: string; section: string; target: string }

export function qualityCompletionIssue(template: QualityTemplate, form: QualityForm, teaching = false): QualityCompletionIssue | null {
  const details = ([['employer', 'Employer'], ['programme', 'Programme / standard'], ['activityDate', 'Activity date'], ['startDate', 'Start date'], ['endDate', 'Planned end date']] as const)
    .filter(([key]) => !teaching || key === 'programme' || key === 'activityDate');
  for (const [key, label] of details) {
    if (!form.header[key].trim()) return { message: `Complete ${label} before completing the review.`, section: 'details', target: `header:${key}` };
  }
  if (!teaching && form.header.endDate < form.header.startDate) {
    return { message: 'Planned end date must follow the start date.', section: 'details', target: 'header:endDate' };
  }
  if (!form.sources.length) return { message: 'Select at least one evidence source before completing the review.', section: 'details', target: 'sources' };
  for (const section of template.sections) for (const item of section.criteria) {
    const kind = item.type || 'rating', required = item.required !== false;
    if (kind === 'rating') {
      const row = form.criteria[item.id];
      if (required && !row?.rating) return { message: `Choose a rating for ${item.text}.`, section: section.id, target: `rating:${item.id}` };
      if (row?.rating && row.rating !== 'na' && !row.evidence.trim()) return { message: `Explain the evidence for ${item.text}.`, section: section.id, target: `evidence:${item.id}` };
    } else if (kind === 'file') {
      if (required && !form.attachments?.[item.id]?.length) return { message: `Attach evidence: ${item.text}`, section: section.id, target: `file:${item.id}` };
    } else if (kind === 'image') {
      if (required && !form.images[item.id]?.length) return { message: `Attach an image: ${item.text}`, section: section.id, target: `image:${item.id}` };
    } else {
      const value = form.answers?.[item.id];
      if (required && (value == null || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && !value.length))) {
        return { message: `Answer the required question: ${item.text}`, section: section.id, target: `answer:${item.id}` };
      }
    }
  }
  for (const [index, action] of form.actions.entries()) {
    if (!Object.values(action).some(value => value.trim())) continue;
    for (const [key, label] of ([['action', 'Target / action'], ['outcome', 'Planned outcome'], ['supportedBy', 'Supported by']] as const)) {
      if (!action[key].trim()) return { message: `Complete ${label} for this action.`, section: 'actions', target: `action:${index}:${key}` };
    }
  }
  return null;
}

