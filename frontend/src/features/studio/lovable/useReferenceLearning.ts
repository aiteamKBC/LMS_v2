import { useMemo, useRef, useState } from 'react';
import { useLocation, useMatch } from 'react-router-dom';
import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import { useWebPointPlan } from '@/hooks/useWebPointPlan';
import { useStudioIdentity } from '../learning/useStudioLearning';
import { studioHomeResource, studioWeekResource } from '../home/studioHomeRead';

export function useReferenceLearning() {
  const identity = useStudioIdentity();
  const location = useLocation();
  const direct = useMatch('/studio/week/:moduleId/:weekId/*');
  const preview = useMatch('/studio/:kind/:learnerId/week/:moduleId/:weekId/*');
  const match = direct ?? preview;
  const learningRoute = !!match || /^\/studio(?:\/(?:commercial|apprenticeship)\/\d+)?\/?$/.test(location.pathname);
  const lastRoute = useRef<{ moduleId?: string; weekId?: string }>({});
  if (learningRoute) lastRoute.current = { moduleId: match?.params.moduleId, weekId: match?.params.weekId };
  const { moduleId, weekId } = lastRoute.current;
  const [menuRequested, setMenuRequested] = useState(false);
  const scrollPositions = useRef<Record<string, number>>({});
  // UI-only page clocks survive route changes inside this account's Studio shell.
  const pageTimes = useRef(new Map<string, number>());
  const enabled = !!identity && (learningRoute || menuRequested);
  const resource = useMemo(() => weekId ? studioWeekResource(weekId) : studioHomeResource, [weekId]);
  const weekly = useWeeklyLearning(identity?.kind ?? null, identity?.id, !!identity,
    moduleId ?? null, enabled, true, !weekId, resource, weekId);
  // Warm only the canonical current-module menu after primary content arrives.
  // Keeping this reader in the shell also preserves its state when the drawer closes.
  const navigation = useWeeklyLearning(identity?.kind ?? null, identity?.id, !!identity,
    null, enabled && (!!weekly.real || menuRequested), true, true, studioHomeResource);
  const points = useWebPointPlan(identity?.kind, identity?.id, enabled);
  return { identity, weekly, navigation, points, moduleId, weekId, learningRoute, scrollPositions, pageTimes, requestMenu: () => setMenuRequested(true) };
}

