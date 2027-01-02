import { useCallback, useMemo, useRef, useState } from 'react';
import { useLocation, useMatch } from 'react-router-dom';
import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import { useWebPointPlan } from '@/hooks/useWebPointPlan';
import { useStudioIdentity } from '../learning/useStudioLearning';
import { weeklyPresentationHome, weeklyPresentationResource } from '../home/weeklyPresentationRead';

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
  const requestMenu = useCallback((open = true) => setMenuRequested(open), []);
  const scrollPositions = useRef<Record<string, number>>({});
  // UI-only page clocks survive route changes inside this account's Studio shell.
  const pageTimes = useRef(new Map<string, number>());
  const enabled = !!identity && (learningRoute || menuRequested);
  const presentationScope = JSON.stringify([moduleId, identity?.kind, identity?.id, learningRoute]);
  const resource = useMemo(() => weeklyPresentationResource(weekId, presentationScope), [weekId, presentationScope]);
  const weekly = useWeeklyLearning(identity?.kind ?? null, identity?.id, !!identity,
    moduleId ?? null, enabled, true, !weekId, resource, weekId);
  // The current-module rail is only needed while the drawer is open. Its
  // existing cache is reused on reopening without warming it behind a reading.
  const navigation = useWeeklyLearning(identity?.kind ?? null, identity?.id, !!identity,
    null, !!identity && menuRequested, true, true, weeklyPresentationHome);
  const points = useWebPointPlan(identity?.kind, identity?.id, enabled);
  return { identity, weekly, navigation, points, moduleId, weekId, learningRoute, scrollPositions, pageTimes, requestMenu };
}

