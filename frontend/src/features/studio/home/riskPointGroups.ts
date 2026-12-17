import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { isRiskModule, studioMetadata, weeklyContainer } from '../week/presentation';

/** Supplement saved groups with verified source sections, never title/number guesses. */
export function riskPointPlan(week: CanonicalWeek, selected: CanonicalSelectedWeek, plan: WebPointPlan | null): WebPointPlan | null {
  if (!isRiskModule(week.moduleId) || !week.weekId) return plan;
  const saved = plan?.weeks[week.weekId];
  const points = saved?.moduleId === week.moduleId
    ? saved.points.map(point => ({ ...point, componentIds: [...point.componentIds] })) : [];
  const teachingGroups = () => points.filter(point => !['overview', 'other'].includes(weeklyContainer(point.title, true) ?? ''));
  const sections = new Map<string, { title: string; kind: string; ids: string[] }>();
  for (const activity of selected.activities) {
    const metadata = studioMetadata(activity);
    if (!metadata.sectionId || !metadata.sectionTitle || !['point', 'case-study'].includes(metadata.sectionKind ?? '') || metadata.weeklyRole) continue;
    const section = sections.get(metadata.sectionId) ?? { title: metadata.sectionTitle, kind: metadata.sectionKind!, ids: [] };
    section.ids.push(activity.id); sections.set(metadata.sectionId, section);
  }
  for (const [id, section] of sections) {
    const owners = teachingGroups().filter(point => point.componentIds.some(cid => section.ids.includes(cid)));
    // Conflicting saved memberships are left visible for review, not merged.
    if (owners.length > 1) continue;
    const owner = owners[0] ?? { id: `studio-risk-section-${id}`,
      title: section.kind === 'case-study' ? `Week's Case Study: ${section.title}` : section.title.replace(/^Week \d+ \| \d+ - /, ''), componentIds: [] };
    owner.componentIds = [...new Set([...owner.componentIds, ...section.ids])];
    if (!owners.length) points.push(owner);
  }
  // Audio belongs with the explicitly linked reading, including copied IDs
  // normalized by the assigned-only server projection. Multiple owners stay unmatched.
  for (const activity of selected.activities) {
    if (teachingGroups().some(point => point.componentIds.includes(activity.id)) || studioMetadata(activity).weeklyRole) continue;
    const refs = activity.sourceReadingComponentIds ?? [];
    if (!refs.length) continue;
    const owners = teachingGroups().filter(point => refs.some(id => point.componentIds.includes(id)));
    if (owners.length === 1 && refs.every(id => owners[0].componentIds.includes(id))) owners[0].componentIds.push(activity.id);
  }
  return { weeks: { [week.weekId]: { moduleId: week.moduleId, points } } };
}
