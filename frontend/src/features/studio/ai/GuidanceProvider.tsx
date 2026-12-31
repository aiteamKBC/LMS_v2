import { useCallback, useContext, useId, useLayoutEffect, useMemo, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { studioPageForPath } from '../shared/navigation';
import { GuidanceContext, type GuidanceWorkflow, type GuidanceScreen, type Registration } from './guidance';

/** Scoped by the Studio account/learner provider. Memory only; never persisted or sent to an AI service. */
export function StudioGuidanceProvider({ children, externalAllowed = false }: { children: ReactNode; externalAllowed?: boolean }) {
  const existing = useContext(GuidanceContext);
  return existing ? <>{children}</> : <GuidanceSession externalAllowed={externalAllowed}>{children}</GuidanceSession>;
}
function GuidanceSession({ children, externalAllowed }: { children: ReactNode; externalAllowed: boolean }) {
  const location = useLocation();
  const routeKey = location.key;
  const [registrations, setRegistrations] = useState<Record<string, Registration>>({});
  const [workflow, start] = useState<GuidanceWorkflow | null>(null);
  const inScope = location.pathname.startsWith('/studio') || !!(externalAllowed && workflow && /^\/learner\/(monthly-logs|progress-reviews)(?:\/|$)/.test(location.pathname));
  const register = useCallback((id: string, screen: Registration | null) => setRegistrations(current => {
    const next = { ...current };
    if (screen) next[id] = screen; else delete next[id];
    return next;
  }), []);
  // Query strings can contain notes; neither they nor view-as learner IDs belong in the screen description.
  const route = location.pathname.replace(/^\/studio\/(commercial|apprenticeship)\/[^/]+/, '/studio/:kind/:learner');
  const page = studioPageForPath(location.pathname.replace(/^\/studio\/(commercial|apprenticeship)\/[^/]+/, '/studio')).label;
  const screens = Object.values(registrations).filter(item => item.routeKey === routeKey).sort((a, b) => (b.priority ?? 0) - (a.priority ?? 0));
  return <GuidanceContext.Provider value={{ inScope, externalAllowed, register, routeKey, route, page, screens, workflow, start, stop: () => start(null) }}>{children}</GuidanceContext.Provider>;
}

/** Optional in shared engines: ordinary Tab View does not register screen context. */
export function GuidanceScreenRegistration(props: GuidanceScreen) {
  const context = useContext(GuidanceContext);
  const id = useId();
  const serialized = JSON.stringify(props);
  const snapshot = useMemo(() => JSON.parse(serialized) as GuidanceScreen, [serialized]);
  const register = context?.register, routeKey = context?.routeKey;
  const inScope = context?.inScope;
  useLayoutEffect(() => {
    if (!inScope || !register || routeKey === undefined) return;
    register(id, { ...snapshot, routeKey });
    return () => register(id, null);
  }, [id, snapshot, register, routeKey, inScope]);
  return null;
}

