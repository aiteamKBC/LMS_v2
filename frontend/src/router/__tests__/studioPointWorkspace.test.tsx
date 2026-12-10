import { describe, expect, it } from 'vitest';
import { matchRoutes, type RouteObject } from 'react-router-dom';
import routes from '../config';

describe('Point workspace compatibility', () => {
  it.each(['/studio', '/studio/commercial/125', '/studio/apprenticeship/126'])('uses the same workspace for direct Point and activity URLs under %s', base => {
    const point = matchRoutes<RouteObject>(routes, `${base}/week/M1/slot%3AM1%3A1/point/P1`);
    const activity = matchRoutes<RouteObject>(routes, `${base}/week/M1/slot%3AM1%3A1/point/P1/activity/A1`);
    expect(point?.at(-1)?.route.element).toEqual(activity?.at(-1)?.route.element);
    expect(activity?.at(-1)?.params).toMatchObject({ moduleId: 'M1', weekId: 'slot:M1:1', pointId: 'P1', activityId: 'A1' });
    expect(point?.[0]?.route).toBe(activity?.[0]?.route);
  });
});
