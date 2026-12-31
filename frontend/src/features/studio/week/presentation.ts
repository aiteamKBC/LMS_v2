import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import type { StudioPointGroup } from '../learning/model';
import reviewed from './reviewedWeeklyResources.json';

type Activity = CanonicalSelectedWeek['activities'][number];
export type WeeklyResourceRole = 'song' | 'podcast' | 'chapter_reading' | 'teaching_slides';
type StudioWeeklyRole = WeeklyResourceRole | 'poster' | 'chapter_overview';
const weeklyRole = (value: unknown): value is Exclude<WeeklyResourceRole, 'teaching_slides'> =>
  value === 'song' || value === 'podcast' || value === 'chapter_reading';
const studioWeeklyRole = (value: unknown): value is StudioWeeklyRole =>
  weeklyRole(value) || value === 'teaching_slides' || value === 'poster' || value === 'chapter_overview';
export const isStakeholderModule = (moduleId: string) => [
  'MOD-KBC-PMP-M01-SMR', 'MOD-202610042359447369635E44A6808359', 'MOD-202612032207125533093DC31D46D67A',
].includes(moduleId);
export const isRiskModule = (moduleId: string) => [
  'MOD-20260912133526796221', 'MOD-20260916132543446957B40D238B7516',
  'MOD-20261001110237531696ACBE5C3BB08E', 'MOD-20261205191403789707342B16AD810F',
].includes(moduleId);
export const isEditorialModule = (moduleId: string) => isStakeholderModule(moduleId) || isRiskModule(moduleId);

// Optional metadata is emitted only by the Studio projection. Legacy Tab
// payloads/types and canonical sourceContentType are not changed by this map.
export function studioMetadata(activity: Activity) {
  const value = 'studio' in activity ? activity.studio : null;
  if (!value || typeof value !== 'object') return {};
  return {
    weeklyRole: 'weeklyRole' in value && studioWeeklyRole(value.weeklyRole) ? value.weeklyRole : undefined,
    navigationOnly: 'navigationOnly' in value && value.navigationOnly === true,
    optionalQuiz: 'optionalQuiz' in value && value.optionalQuiz === true,
    guideTitle: 'guideTitle' in value && typeof value.guideTitle === 'string' ? value.guideTitle : undefined,
    sourceSectionTitle: 'sourceSectionTitle' in value && typeof value.sourceSectionTitle === 'string' ? value.sourceSectionTitle : undefined,
    sourceMaterialId: 'sourceMaterialId' in value && typeof value.sourceMaterialId === 'number' ? value.sourceMaterialId : undefined,
    sectionId: 'sectionId' in value && typeof value.sectionId === 'string' ? value.sectionId : undefined,
    sectionTitle: 'sectionTitle' in value && typeof value.sectionTitle === 'string' ? value.sectionTitle : undefined,
    sectionKind: 'sectionKind' in value && (value.sectionKind === 'point' || value.sectionKind === 'case-study' || value.sectionKind === 'overview') ? value.sectionKind : undefined,
  };
}

/** Canonical Studio metadata is decoded by the server; optional is not navigation-only. */
export function isStudioNavigationOnly(activity: Activity): boolean {
  return studioMetadata(activity).navigationOnly === true;
}

/** Display counts only. Never replace the shared week progress or persisted awards. */
export function studioActionableCounts(activities: Activity[]) {
  const actionable = activities.filter(activity => !isStudioNavigationOnly(activity));
  return { total: actionable.length, completed: actionable.filter(activity => activity.status === 'completed').length };
}

export function weeklyResourceRole(week: CanonicalWeek, activity: Activity, points: WebPointPlan | null): WeeklyResourceRole | null {
  if (isStudioNavigationOnly(activity)) return null;
  const verified = studioMetadata(activity).weeklyRole;
  if (isStakeholderModule(week.moduleId) || isRiskModule(week.moduleId) && verified)
    return weeklyRole(verified) || verified === 'teaching_slides' ? verified : null;
  // An authored role always wins, including a non-weekly role.
  if (activity.sourceContentType) return weeklyRole(activity.sourceContentType) ? activity.sourceContentType : null;
  const row = reviewed.find(entry => entry.moduleId === week.moduleId && entry.weekId === week.weekId && entry.componentId === activity.id);
  if (!row || !weeklyRole(row.role)) return null;
  const metadata = studioMetadata(activity);
  if (row.sourceMaterialId !== null && metadata.sourceMaterialId !== row.sourceMaterialId) return null;
  if (row.sourceSectionTitle !== null && metadata.sourceSectionTitle !== row.sourceSectionTitle) return null;
  if (row.overviewGroupId) {
    const configured = week.weekId ? points?.weeks[week.weekId] : null;
    if (configured?.moduleId !== week.moduleId || !configured.points.some(point =>
      point.id === row.overviewGroupId && point.componentIds.includes(activity.id))) return null;
  }
  return row.role;
}

export function weeklyContainer(title: string, stakeholder = false): 'overview' | 'case-study' | 'other' | null {
  const normalized = title.trim().toLowerCase().replaceAll('’', "'");
  if (stakeholder && normalized === 'live & week overview') return 'overview';
  if (stakeholder && normalized.startsWith("week's case study:")) return 'case-study';
  switch (title.trim().toLowerCase().replaceAll('’', "'")) {
    case 'live & overview': return 'overview';
    case "week's case study": case 'weekly case study': return 'case-study';
    case 'other assigned activities': return 'other';
    default: return null;
  }
}

export function pointTopicTitle(group: StudioPointGroup): string {
  // A Section Guide is authoritative only inside this actual Point membership.
  // Strip its structural prefix for display, never to classify a resource.
  const guides = [...(group.guidance ?? []), ...group.activities].filter(activity => isStudioNavigationOnly(activity) && (activity.pointNumber ?? 0) > 0);
  const topics = [...new Set(guides.map(activity => {
    const title = studioMetadata(activity).guideTitle;
    return title?.replace(/^Week\s+\d+\s*[|:–—-]\s*\d+\s*[-–—]\s*/i, '').trim();
  }).filter((title): title is string => !!title))];
  return topics.length === 1 ? topics[0] : group.point?.title ?? '';
}
