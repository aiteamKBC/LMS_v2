import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { StudioActivityNavigation, StudioAdjacentActivities } from './StudioActivityNavigation';

afterEach(cleanup);
const navigation = { weekHref: '/studio/week/M1/slot%3AM1%3A13', pointHref: '/studio/week/M1/slot%3AM1%3A13/point/P1', pointLabel: 'Actual topic', eyebrow: '', completionHref: null };

it('keeps all destinations in one row and in the exact selected module, week and Point', () => {
  render(<MemoryRouter><StudioActivityNavigation navigation={navigation} /></MemoryRouter>);
  const row = within(screen.getByRole('navigation', { name: 'Studio activity navigation' }));
  expect(row.getAllByRole('link')).toHaveLength(3);
  expect(row.getAllByRole('link').map(link => link.textContent)).toEqual(['Week Overview', 'Point Overview', 'All Point activities']);
  expect(row.getByRole('link', { name: 'Point Overview' }).querySelector('svg')).not.toBeNull();
  expect(row.getByRole('link', { name: 'All Point activities' })).toHaveAttribute('href', `${navigation.pointHref}?tab=activities`);
  expect(row.getByRole('link', { name: 'Week Overview' })).toHaveAttribute('href', navigation.weekHref);
  expect(row.getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', navigation.pointHref);
  expect(screen.queryByText('Actual topic')).toBeNull();
  expect(screen.queryByText('Return to Point Overview')).toBeNull();
});

it('offers only the selected week for a week-level resource', () => {
  render(<MemoryRouter><StudioActivityNavigation navigation={{ ...navigation, pointHref: navigation.weekHref }} /></MemoryRouter>);
  expect(screen.getAllByRole('link')).toHaveLength(1);
  expect(screen.getByRole('link', { name: 'Week Overview' })).toHaveAttribute('href', navigation.weekHref);
});

it('retains assigned adjacent activities without a redundant return or empty footer', () => {
  const view = render(<MemoryRouter><StudioAdjacentActivities navigation={navigation} /></MemoryRouter>);
  expect(screen.queryByRole('navigation')).toBeNull();
  view.rerender(<MemoryRouter><StudioAdjacentActivities navigation={{ ...navigation, previous: { href: '/previous', title: 'Previous reading' }, next: { href: '/next', title: 'Next quiz' } }} /></MemoryRouter>);
  expect(screen.getAllByRole('link')).toHaveLength(2);
  expect(screen.getByRole('link', { name: /Previous activity/ })).toHaveAttribute('href', '/previous');
  expect(screen.getByRole('link', { name: /Next activity/ })).toHaveAttribute('href', '/next');
  expect(screen.queryByText(/Return to/)).toBeNull();
});
