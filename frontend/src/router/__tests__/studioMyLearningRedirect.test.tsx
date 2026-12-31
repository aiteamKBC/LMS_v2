import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { isValidElement } from 'react';
import { matchRoutes, MemoryRouter, Navigate, Route, Routes, useLocation, useNavigate, type RouteObject } from 'react-router-dom';
import routes from '../config';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function Destination() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><h1>Unified Studio Home</h1><output>{location.pathname}{location.search}</output><button onClick={() => navigate(-1)}>Back</button></>;
}

describe('retired Studio My Learning routes', () => {
  it.each(['/studio', '/studio/commercial/125', '/studio/apprenticeship/126'])('replaces %s/my-learning with the same learner Home, without page requests', async base => {
    const fetch = vi.fn(() => { throw new Error('The retired page must not request data'); });
    vi.stubGlobal('fetch', fetch);
    const path = `${base}/my-learning?view=hours`;
    const matches = matchRoutes<RouteObject>(routes, path);
    const retired = matches?.at(-1)?.route;
    expect(retired?.path).toBe('my-learning');
    expect(matches?.at(-2)?.route.path).toBe(base === '/studio' ? '/studio' : '/studio/:kind/:learnerId');
    render(<MemoryRouter initialEntries={['/before', path]}><Routes>
      <Route path="/before" element={<h1>Previous location</h1>} />
      <Route path={base}>
        <Route index element={<Destination />} />
        <Route path="my-learning" element={retired?.element} />
      </Route>
    </Routes></MemoryRouter>);
    expect(await screen.findByRole('heading', { name: 'Unified Studio Home' })).toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent(base);
    expect(screen.getByRole('status')).not.toHaveTextContent('my-learning');
    expect(screen.getByRole('status')).not.toHaveTextContent('view=hours');
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('heading', { name: 'Previous location' })).toBeVisible();
  });

  it.each(['/learner/my-learning', '/learner/my-learning/commercial/125', '/learner/my-learning/apprenticeship/126'])('preserves the Tab View route %s', path => {
    const element = matchRoutes<RouteObject>(routes, path)?.at(-1)?.route.element;
    expect(isValidElement(element)).toBe(true);
    if (isValidElement(element)) expect(element.type).not.toBe(Navigate);
  });
});
