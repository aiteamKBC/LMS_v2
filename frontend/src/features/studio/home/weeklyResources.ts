import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { studioWeekGroups } from '../learning/model';
import { isStudioNavigationOnly, weeklyContainer, weeklyResourceRole, type WeeklyResourceRole } from '../week/presentation';

/** Only assigned weekly roles participate; Point content and title guesses do not. */
export function weeklyCompanionResources(resources: Record<WeeklyResourceRole, CanonicalSelectedWeek['activities']>, currentId: string) {
  const roles: WeeklyResourceRole[] = ['song', 'podcast', 'chapter_reading'];
  const current = roles.find(role => resources[role].some(activity => String(activity.id) === currentId));
  return current ? roles.filter(role => role !== current && resources[role].length)
    .map(role => ({ role, activities: resources[role] })) : [];
}

export function partitionHomeResources(week: CanonicalWeek, selected: CanonicalSelectedWeek, points: WebPointPlan | null) {
  const groups = studioWeekGroups(week, selected, points);
  const pointGroups = groups.filter(group => group.point && !weeklyContainer(group.point.title));
  const caseGroups = groups.filter(group => group.point && weeklyContainer(group.point.title) === 'case-study');
  // Use authored membership, even if an overlapping overview group was first
  // in the canonical display order and claimed the activity for rendering.
  const pointIds = new Set([...pointGroups, ...caseGroups].flatMap(group => group.point?.componentIds ?? []));
  for (const activity of selected.activities) {
    if ((Number.isSafeInteger(activity.pointNumber) && (activity.pointNumber ?? 0) > 0)
      || activity.sourceContentType?.startsWith('point_')) pointIds.add(activity.id);
  }
  // Linked readings and their Point media stay together, including chained
  // relationships. Unknown IDs never add activities to the selected week.
  let changed = true;
  while (changed) {
    const size = pointIds.size;
    for (const activity of selected.activities) {
      const readings = activity.sourceReadingComponentIds ?? [];
      if (pointIds.has(activity.id) || readings.some(id => pointIds.has(id))) {
        pointIds.add(activity.id);
        readings.forEach(id => pointIds.add(id));
      }
    }
    changed = pointIds.size !== size;
  }
  const resources: Record<WeeklyResourceRole, CanonicalSelectedWeek['activities']> = { song: [], podcast: [], chapter_reading: [] };
  for (const activity of selected.activities) {
    const role = weeklyResourceRole(week, activity, points);
    if (role && !pointIds.has(activity.id)) {
      resources[role].push(activity);
    }
  }
  const weeklyIds = new Set(Object.values(resources).flat().map(activity => activity.id));
  // Reassign overlapping overview membership to the teaching Point rather
  // than dropping it. Keep all assigned IDs represented exactly once.
  const claimed = new Set(weeklyIds);
  const allAssigned = selected.activities.map(activity => ({ ...activity, componentId: activity.id,
    expectedOtjh: activity.expectedHours, moduleId: week.moduleId, weekId: week.weekId ?? null }));
  const assigned = allAssigned.filter(activity => !isStudioNavigationOnly(activity));
  const guides = allAssigned.filter(isStudioNavigationOnly);
  const uniqueGroups = [...pointGroups, ...caseGroups].map(group => ({ ...group,
    activities: assigned.filter(activity => group.point?.componentIds.includes(activity.id) && !claimed.has(activity.id))
      .map(activity => { claimed.add(activity.id); return activity; }),
  })).filter(group => group.activities.length || !(group.point?.componentIds.some(id => guides.some(guide => guide.id === id))));
  // Authored membership wins. A guide outside the group can join only an
  // unambiguous matching canonical pointNumber; titles never classify content.
  const guidanceOwners = new Map<string, typeof uniqueGroups[number]>();
  for (const guide of guides) {
    const members = uniqueGroups.filter(group => group.activities.length && group.point?.componentIds.includes(guide.id));
    const numbered = uniqueGroups.filter(group => group.activities.length && (guide.pointNumber ?? 0) > 0
      && group.activities.some(activity => activity.pointNumber === guide.pointNumber));
    const owner = members[0] ?? (numbered.length === 1 ? numbered[0] : undefined);
    if (owner) guidanceOwners.set(guide.id, owner);
  }
  uniqueGroups.forEach(group => { group.guidance = guides.filter(guide => guidanceOwners.get(guide.id) === group); });
  // Explicit source roles also identify a weekly case when this curriculum
  // copy has no authored grouping. Generic quizzes remain unclassified.
  const caseActivities = assigned.filter(activity => !claimed.has(activity.id)
    && (activity.sourceContentType === 'case_reading' || activity.sourceContentType === 'case_study'));
  caseActivities.forEach(activity => claimed.add(activity.id));
  const other = assigned.filter(activity => !claimed.has(activity.id));
  return { resources, groups: uniqueGroups.filter(group => !weeklyContainer(group.point?.title ?? '')),
    caseStudies: [...uniqueGroups.filter(group => weeklyContainer(group.point?.title ?? '') === 'case-study'), ...(caseActivities.length ? [{ point: null, activities: caseActivities }] : [])],
    other, guidance: guides.filter(guide => !guidanceOwners.has(guide.id)) };
}
