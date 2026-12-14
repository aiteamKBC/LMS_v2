import { useEffect, useState } from 'react';
import { fetchLearnerDetail, type LearnerComponentEntry } from '@/api/learnerDetail';
import { AuthoredContent } from '@/components/feature/AuthoredContent';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import type { PointActivity } from './workspace';
import { overviewGuideContent } from './presentation';

/** Reads authored orientation only; no lifecycle, timing or completion is mounted. */
export function PointOrientation({ identity, guide, moduleId, weekId, videoUrls = [] }: {
  identity: StudioLearnerIdentity; guide: PointActivity; moduleId: string; weekId?: string; videoUrls?: readonly string[];
}) {
  const [state, setState] = useState<{ component?: LearnerComponentEntry; error?: string }>({});
  const [revision, retry] = useState(0);
  useEffect(() => {
    let active = true;
    setState({});
    fetchLearnerDetail(identity.kind, identity.id, { componentId: guide.id, revalidate: revision > 0 })
      .then(detail => {
        const component = detail.components?.find(item => item.componentId === guide.id && item.moduleId === moduleId && (!weekId || item.weekId === weekId));
        if (active) setState(component ? { component } : { error: 'This Point guide could not be verified.' });
      }).catch(error => { if (active) setState({ error: error instanceof Error ? error.message : 'The Point guide could not be loaded.' }); });
    return () => { active = false; };
  }, [identity.kind, identity.id, guide.id, moduleId, weekId, revision]);
  if (state.error) return <div role="alert"><p>{state.error}</p><button className="mt-3 underline" onClick={() => retry(value => value + 1)}>Retry Point guide</button></div>;
  if (!state.component) return <p role="status">Loading Point introduction and guidance…</p>;
  const content = state.component.contentHtml || state.component.description;
  return content ? <AuthoredContent value={overviewGuideContent(content, videoUrls)} className="text-sm leading-7" /> : null;
}
