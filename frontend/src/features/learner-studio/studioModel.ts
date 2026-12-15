import type { CanonicalSelectedWeek, CanonicalWeek, ReflectionKsbSelection } from '@/api/weeklyLearningContract';
import type { LearnerKind } from '@/api/learnerDetail';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { canonicalActivityRows } from '@/pages/workspace/learner/weeklyPlanPresentation';
import { activityExpectedTimeLabel, activityHref } from '@/pages/workspace/learner/weeklyPlanHelpers';
import { studioHref } from './studioContext';

const previewSetting = import.meta.env.VITE_LEARNER_STUDIO_PREVIEW;
export const STUDIO_PREVIEW_ENABLED = previewSetting === '1' || (previewSetting !== '0' && import.meta.env.DEV);

export interface StudioPassage { id: string; page: number; kind: string; text: string }
export interface StudioDocument {
  documentId: string; documentVersion: string; title: string; sourceTitle: string;
  label: string; pages: number; pdfUrl: string; passages: StudioPassage[];
}
export interface StudioSection {
  id: string; title: string; standfirst: string; paragraphs: string[]; takeaway: string; reflection: string;
}
export interface StudioActivity {
  id: string; title: string; type: string; timeLabel: string; status?: string;
  href?: string | null; ksbCodes?: string[]; actualHours?: number | null;
  reflectionKsbs?: ReflectionKsbSelection[]; recordedKsbCodes?: string[];
  liveSessionLearning?: CanonicalSelectedWeek['activities'][number]['liveSessionLearning'];
  liveSessionAccess?: CanonicalSelectedWeek['activities'][number]['liveSessionAccess'];
}
export interface StudioPoint {
  id: string; title: string; subtitle: string; sections: StudioSection[]; activities: StudioActivity[];
  reading?: { core: StudioDocument; extended: StudioDocument };
  narration?: { title: string; url: string; transcriptUrl: string; durationSeconds: number; description: string };
  media?: { title: string; label: string; url: string }[];
}
export interface StudioWeek {
  title: string; subtitle: string; intro: string[]; weekLabel: string; points: StudioPoint[];
  introMedia?: NonNullable<StudioPoint['media']>;
  ksbs: { code: string; description: string; reflection: string }[];
  summary?: { progress: number; completed: number; total: number; actualHours: number | null; plannedHours: number };
  sourceUrl?: string;
}

/** Display projection only. The server's original status, IDs and hours survive intact. */
export function studioWeekFromCanonical(
  week: CanonicalWeek, detail: CanonicalSelectedWeek, moduleTitle: string,
  kind: LearnerKind, learnerId: string, plan: WebPointPlan | null, canOpen: boolean,
): StudioWeek {
  const rows = canonicalActivityRows(detail);
  const activities: StudioActivity[] = detail.activities.map((activity, index) => ({
    id: activity.id, title: activity.title, type: activity.type, status: activity.status,
    timeLabel: activityExpectedTimeLabel(rows[index]), actualHours: activity.actualHours,
    ksbCodes: activity.ksbCodes,
    reflectionKsbs: activity.reflectionKsbs, recordedKsbCodes: activity.recordedKsbCodes,
    liveSessionLearning: activity.liveSessionLearning, liveSessionAccess: activity.liveSessionAccess,
    href: canOpen && activity.contentAvailable !== false
      ? ((href) => href ? studioHref(href) : null)(activityHref(rows[index], week.title, kind, learnerId, activity.status === 'completed')) : null,
  }));
  const configured = week.weekId ? plan?.weeks[week.weekId] : undefined;
  const points: StudioPoint[] = [];
  const assigned = new Set<string>();
  if (configured?.moduleId === week.moduleId) {
    for (const point of configured.points) {
      const members = new Set(point.componentIds);
      const selected = activities.filter(activity => members.has(activity.id) && !assigned.has(activity.id));
      if (!selected.length) continue;
      selected.forEach(activity => assigned.add(activity.id));
      points.push({ id: point.id, title: point.title, subtitle: 'Explore this idea through your learning activities.', sections: [], activities: selected });
    }
  }
  const remaining = activities.filter(activity => !assigned.has(activity.id));
  if (remaining.length) points.push({ id: 'other-activities', title: points.length ? 'Other activities' : 'Your learning activities', subtitle: 'Your original activities, availability and completion rules.', sections: [], activities: remaining });
  return {
    title: week.title, subtitle: moduleTitle, weekLabel: `Week ${week.weekNumber}`,
    intro: ['Make space for one idea at a time. Read, watch, practise and connect what you learn to your work.'],
    points,
    ksbs: [...new Set(detail.activities.flatMap(activity => activity.ksbCodes))].map(code => ({ code, description: 'Mapped learning link', reflection: 'Use your existing reflection and evidence workflow to demonstrate this learning.' })),
    summary: { progress: week.progress, completed: week.completedActivities, total: week.totalActivities,
      actualHours: detail.summary.otjhHours, plannedHours: detail.summary.plannedOtjhHours },
  };
}

export function publicAssetUrl(value: string): string | null {
  try {
    const url = new URL(value, 'https://kentbusinesscollege.com');
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

export function formatPreviewTime(seconds: number): string {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60]
    .map(value => String(value).padStart(2, '0')).join(':');
}
