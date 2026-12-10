import type { McmTarget, ReviewFieldDefinition, ReviewSectionDefinition } from '@/api/reviewInstances';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';

export type TargetGap = { targetId: string | null; field: 'add' | 'focus' | 'evidence' | 'dueAt' };

export function firstTargetGap(targets: McmTarget[]): TargetGap | null {
  if (!targets.length) return { targetId: null, field: 'add' };
  for (const target of targets) {
    if (!target.focus.trim()) return { targetId: target.id, field: 'focus' };
    if (!target.evidence.trim()) return { targetId: target.id, field: 'evidence' };
    if (!target.dueMonth && !target.dueAt) return { targetId: target.id, field: 'dueAt' };
  }
  return null;
}

export function mcmPlanningFields(section: ReviewSectionDefinition) {
  const focus = section.fields.find(field => field.title.trim().toLowerCase() === 'next month focus');
  const evidence = section.fields.find(field => field.title.trim().toLowerCase() === 'expected evidence next month');
  if (!focus || !evidence || !['text', 'text_multiline'].includes(focus.fieldType)
      || !['text', 'text_multiline'].includes(evidence.fieldType)) return null;
  const preserveOriginal = [focus, evidence].some(field =>
    Array.isArray(field.configuration.respondentRoles) && field.configuration.respondentRoles.length > 0);
  return { focus, evidence, preserveOriginal };
}

export function reviewPlanningFields(section: ReviewSectionDefinition, family?: string) {
  if (family === 'MCM') return mcmPlanningFields(section);
  if (!['PR', 'PR_SKILLS_RADAR'].includes(family || '')) return null;
  const focus = section.fields.find(field => field.title.trim().replace(/[ .:]+$/, '').toLowerCase() === 'agreed progress targets & actions from this review');
  if (!focus || !['text', 'text_multiline'].includes(focus.fieldType)) return null;
  return { focus, evidence: null, preserveOriginal: Boolean(
    Array.isArray(focus.configuration.respondentRoles) && focus.configuration.respondentRoles.length > 0,
  ) };
}

export function planningDisplayFields(section: ReviewSectionDefinition, fields: ReviewFieldDefinition[]) {
  const sectionTitle = section.title.replace(/\s*\(\d+\s*minutes?\)\s*$/i, '').trim().toLocaleLowerCase();
  return fields.filter(field => !(field.fieldType === 'title_description'
    && field.title.trim().toLocaleLowerCase() === sectionTitle
    && !String(field.configuration?.description || '').trim()
    && !field.configuration?.importedTable));
}

export function dueLabel(target: McmTarget): string {
  if (target.dueMonth) {
    const [year, month] = target.dueMonth.split('-').map(Number);
    return new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', month: 'long', year: 'numeric' }).format(new Date(Date.UTC(year, month - 1, 1)));
  }
  if (!target.dueAt) return 'No target month recorded';
  return `${new Intl.DateTimeFormat('en-GB', {
    timeZone: BUSINESS_TIME_ZONE, dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(target.dueAt))} UK time`;
}

export function mcmSummaryAnswers(targets: McmTarget[]): { focus: string; evidence: string } {
  return {
    focus: targets.map((target, index) => `${index + 1}. ${target.focus.trim()}`).join('\n'),
    evidence: targets.map((target, index) => `${index + 1}. ${target.evidence.trim()} — ${target.dueMonth ? 'target month' : 'due'} ${dueLabel(target)}`).join('\n'),
  };
}

export function progressReviewTargetAnswer(targets: McmTarget[]): string {
  return targets.map((target, index) =>
    `${index + 1}. ${target.focus.trim()}\nExpected evidence: ${target.evidence.trim()}\n${target.dueMonth ? 'Target month' : 'Deadline'}: ${dueLabel(target)}`,
  ).join('\n\n');
}
