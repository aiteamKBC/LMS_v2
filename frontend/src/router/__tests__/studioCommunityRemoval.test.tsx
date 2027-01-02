import { describe, expect, it } from 'vitest';
import { matchRoutes, type RouteObject } from 'react-router-dom';
import routes from '../config';
import { STUDIO_NAVIGATION } from '@/features/studio/shared/navigation';

describe('Studio preserves dev Community access', () => {
  it.each(['/studio', '/studio/commercial/125', '/studio/apprenticeship/126'])(
    'keeps Community available under %s', base => {
      const matches = matchRoutes<RouteObject>(routes, `${base}/community`);
      expect(matches?.some(match => match.route.path === 'community') ?? false).toBe(true);
      expect(STUDIO_NAVIGATION.some(item => item.id === 'community')).toBe(true);
      expect(matchRoutes<RouteObject>(routes, `${base}/assignments`)?.at(-1)?.route.path).toBe('assignments');
      expect(matchRoutes<RouteObject>(routes, `${base}/calendar`)?.at(-1)?.route.path).toBe('calendar');
    },
  );

  it('preserves the unrelated employer Community route and learner Tab route', () => {
    expect(matchRoutes<RouteObject>(routes, '/employer/community-activity')?.at(-1)?.route.path)
      .toBe('/employer/community-activity');
    expect(matchRoutes<RouteObject>(routes, '/learner/home')?.at(-1)?.route.element).toBeTruthy();
  });
});
