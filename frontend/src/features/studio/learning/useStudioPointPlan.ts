import { useEffect } from 'react';
import { readStudioPointPlan } from '@/api/studioWeekPoints';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';

const peek = () => undefined;
export function useStudioPointPlan(kind?: string, id?: string, hasNativeWeeks = true) {
  const learnerKind = kind === 'commercial' || kind === 'apprenticeship' ? kind : null;
  const enabled = !!learnerKind && !!id && /^\d+$/.test(id) && hasNativeWeeks;
  const result = useLiveLearnerRead<WebPointPlan>(learnerKind, id, enabled, readStudioPointPlan, peek);
  useEffect(() => {
    if (!enabled) return;
    const events = ['focus', 'studio-points-updated', 'web-points-updated'];
    events.forEach(event => window.addEventListener(event, result.refresh));
    return () => events.forEach(event => window.removeEventListener(event, result.refresh));
  }, [enabled, result.refresh]);
  return result;
}
