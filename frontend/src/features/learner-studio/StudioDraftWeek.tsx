import { useEffect, useState } from 'react';
import { authoredWeekPoints, type WebPoint } from '@/api/webWeekPoints';
import type { ModuleCatalogueItem } from '@/pages/curriculum/module-builder/moduleAuthoringData';
import type { WeekPointDrafts } from '@/pages/curriculum/module-builder/useWeekPointDrafts';
import { previewComponent } from '@/pages/curriculum/module-builder/learnerPreviewData';
import { activityExpectedTimeLabel } from '@/pages/workspace/learner/weeklyPlanHelpers';
import type { StudioActivity, StudioPoint, StudioWeek } from './studioModel';
import { LearnerStudioWeek } from './LearnerStudioWeek';

export function StudioDraftWeek({ module, weekId, pointDrafts, onInspect, onReturn }: {
  module: ModuleCatalogueItem; weekId: string; pointDrafts?: WeekPointDrafts;
  onInspect: (id: string) => void; onReturn: () => void;
}) {
  const week = module.weekStructure.find(item => item.id === weekId);
  const moduleId = module.catalogueId || module.id;
  const draft = pointDrafts?.get(moduleId, weekId);
  const [saved, setSaved] = useState<{ key: string; points: WebPoint[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const scope = `${moduleId}:${weekId}`;
  useEffect(() => {
    if (draft) return;
    let current = true;
    authoredWeekPoints(moduleId, weekId).then(data => { if (current) { setSaved({ key: scope, points: data.points }); setError(null); } })
      .catch(() => { if (current) setError('Point groups could not load.'); });
    return () => { current = false; };
  }, [moduleId, weekId, scope, draft]);
  if (!week) return <p>This draft week is unavailable.</p>;
  const activities: StudioActivity[] = week.components.map(item => ({
    id: item.id, title: item.title, type: item.type, timeLabel: activityExpectedTimeLabel(previewComponent(item)),
  }));
  const used = new Set<string>();
  const points: StudioPoint[] = (draft?.points || (saved?.key === scope ? saved.points : [])).flatMap(point => {
    const members = activities.filter(item => point.componentIds.includes(item.id) && !used.has(item.id));
    members.forEach(item => used.add(item.id));
    return members.length ? [{ id: point.id, title: point.title, subtitle: 'Preview your authored activities together.', sections: [], activities: members }] : [];
  });
  const other = activities.filter(item => !used.has(item.id));
  if (other.length) points.push({ id: 'other-activities', title: points.length ? 'Other activities' : 'Your learning activities', subtitle: 'The current module draft.', sections: [], activities: other });
  const display: StudioWeek = { title: week.title || module.title, subtitle: module.title,
    weekLabel: `Week ${week.weekNumber}`, intro: ['Preview the current draft. Open an activity to inspect its content without submitting learner work.'], points, ksbs: [] };
  return <LearnerStudioWeek week={display} mode="author-preview" onInspectActivity={onInspect} onReturn={onReturn} groupingError={error} />;
}
