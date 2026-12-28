import { StudioLoading } from '../shared/StudioLoading';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Lightbulb } from 'lucide-react';
import type { LearnerComponentEntry, LearnerKind } from '@/api/learnerDetail';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { AuthoredContent } from '@/components/feature/AuthoredContent';
import { isRiskModule, isStudioNavigationOnly } from '../week/presentation';
import { useReferenceStudio } from './context';
import { guidanceResourceKey, navigationGuidanceHtml } from './navigationGuidance';
import { readStudioGuidance } from './studioGuidanceRead';
import { useVisibleResource } from './useVisibleResource';

type Entry = { html?: string; error?: string };
const GuidanceContext = createContext<{ enabled: boolean; entries: Record<string, Entry>; request: (ids: string[], retry?: boolean) => void }>({ enabled: true, entries: {}, request: () => {} });

/** Only visible guidance requests content; ordinary activity details stay unopened. */
export function StudioGuidanceProvider({ week, selected, children }: { week: CanonicalWeek; selected: CanonicalSelectedWeek; children: ReactNode }) {
  const { identity } = useReferenceStudio();
  const guideIds = selected.activities.filter(isStudioNavigationOnly).map(activity => activity.id);
  const scope = JSON.stringify([identity?.kind, identity?.id, week.moduleId, week.weekId, guideIds]);
  return <GuidanceStore key={scope} kind={identity?.kind} learnerId={identity?.id} week={week} guideIds={guideIds}>{children}</GuidanceStore>;
}

function GuidanceStore({ kind, learnerId, week, guideIds, children }: {
  kind?: LearnerKind; learnerId?: string; week: CanonicalWeek; guideIds: string[]; children: ReactNode;
}) {
  const [raw, setRaw] = useState<Record<string, { component?: LearnerComponentEntry; error?: string }>>({});
  const [urls, setUrls] = useState<string[]>([]);
  const requested = useRef(new Set<string>());
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const allowed = JSON.stringify(guideIds);
  const request = useCallback((ids: string[], retry = false) => {
    if (!kind || !learnerId || !week.weekId) return;
    const guides = new Set<string>(JSON.parse(allowed));
    const pending = [...new Set(ids)].filter(id => guides.has(id) && (retry || !requested.current.has(id)));
    if (!pending.length) return;
    pending.forEach(id => requested.current.add(id));
    setRaw(previous => ({ ...previous, ...Object.fromEntries(pending.map(id => [id, {}])) }));
    for (let start = 0; start < pending.length; start += 20) {
      const batch = pending.slice(start, start + 20);
      void readStudioGuidance(kind, learnerId, week.moduleId, week.weekId, batch, retry).then(data => {
        if (!mounted.current) return;
        setUrls(previous => [...new Set([...previous, ...data.resourceUrls])]);
        setRaw(previous => ({ ...previous, ...Object.fromEntries(data.components.map(component => [component.componentId!, { component }])) }));
      }).catch(error => {
        if (mounted.current) setRaw(previous => ({ ...previous, ...Object.fromEntries(batch.map(id => [id, {
          error: error instanceof Error ? error.message : 'The assigned guidance could not be loaded or verified.',
        }])) }));
      });
    }
  }, [kind, learnerId, week.moduleId, week.weekId, allowed]);
  const entries = useMemo(() => {
    const seen = new Set(urls.map(guidanceResourceKey)), guides = new Set<string>(JSON.parse(allowed));
    const result: Record<string, Entry> = {};
    for (const id of guides) {
      const entry = raw[id];
      if (entry?.component) result[id] = { html: navigationGuidanceHtml(entry.component, seen, guides) };
      else if (entry?.error) result[id] = { error: entry.error };
    }
    return result;
  }, [raw, urls, allowed]);
  return <GuidanceContext.Provider value={{ enabled: !isRiskModule(week.moduleId), entries, request }}>{children}</GuidanceContext.Provider>;
}

export function StudioGuidance({ ids, title }: { ids: string[]; title: string }) {
  const { enabled } = useContext(GuidanceContext);
  return enabled && ids.length ? <VisibleGuidance ids={ids} title={title} /> : null;
}

function VisibleGuidance({ ids, title }: { ids: string[]; title: string }) {
  const { entries, request } = useContext(GuidanceContext);
  const { ref, visible } = useVisibleResource();
  const key = JSON.stringify(ids);
  useEffect(() => { if (visible) request(JSON.parse(key)); }, [visible, key, request]);
  return <section ref={ref} className="border-l-2 border-info-ink/40 pl-5 text-sm" aria-label={`Learning guidance: ${title}`}>
    <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-info-ink"><Lightbulb size={16} />Learning guidance</h3>
    {ids.map(id => <div key={id} data-guidance-id={id}>
      {entries[id]?.error ? <p role="alert">{entries[id].error} <button onClick={() => request([id], true)}>Retry guidance</button></p>
        : entries[id]?.html === undefined ? <StudioLoading compact label="Loading authored guidance…" />
        : <AuthoredContent value={entries[id].html!} className="studio-authored-guidance" />}
    </div>)}
  </section>;
}
