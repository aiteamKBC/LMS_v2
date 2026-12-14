import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { AuthContext, type RbacContextValue } from '@/hooks/useAuth.helpers';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { AccessibleReadingMaterial } from './page';
import { accountReadingStorageKey } from './useReadingPreferences';
import { useStudioReadingPreferences } from '@/features/studio/reading/useStudioReadingPreferences';

const content = '<p>Private learning passage.</p>';
const component = { componentId: 'ISOLATED', type: 'reading', contentHtml: content } as JourneyComponent;
const key = (id: number, suffix: string) => accountReadingStorageKey(id, 'ISOLATED', suffix);
function StudioPreferences() {
  const prefs = useStudioReadingPreferences('ISOLATED', true);
  return <><button onClick={() => prefs.update({ ...prefs.preferences, fontSize: 24 })}>Set Studio size</button>
    <AccessibleReadingMaterial component={component} title="Reading" preferences={prefs.preferences} /></>;
}
function view(accountId: number, role = 'learner', studio = false) {
  const value = { auth: { account: { id: accountId, role, subjectType: role === 'learner' ? 'learner' : 'staff', subjectId: accountId } } } as RbacContextValue;
  return <AuthContext.Provider value={value}>{studio ? <StudioPreferences /> : <AccessibleReadingMaterial component={component} title="Reading" />}</AuthContext.Provider>;
}
beforeEach(() => localStorage.clear());
afterEach(cleanup);

it('does not attribute legacy preferences or highlights to either account', () => {
  localStorage.setItem('kbc-reading:ISOLATED:preferences', JSON.stringify({ fontSize: 30 }));
  localStorage.setItem('kbc-reading:ISOLATED:document', JSON.stringify({ sourceHtml: content, html: '<p>Unknown owner highlight</p>' }));
  const page = render(view(501));
  expect(screen.queryByText('Unknown owner highlight')).toBeNull();
  expect(screen.getByText('Private learning passage.')).toBeVisible();
  page.rerender(view(502));
  expect(screen.queryByText('Unknown owner highlight')).toBeNull();
  expect(localStorage.getItem(key(502, 'preferences'))).toBeNull();
  expect(localStorage.getItem('kbc-reading:ISOLATED:document')).toContain('Unknown owner');
});

it('resets mounted content and preferences when the account changes, preserving each owner copy', () => {
  localStorage.setItem(key(501, 'document'), JSON.stringify({ sourceHtml: content, html: '<p><mark data-learner-highlight="true">Account one highlight</mark></p>' }));
  localStorage.setItem(key(501, 'preferences'), JSON.stringify({ fontSize: 24 }));
  const page = render(view(501));
  expect(screen.getByText('Account one highlight')).toBeVisible();
  page.rerender(view(502));
  expect(screen.queryByText('Account one highlight')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Increase text size' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  expect(JSON.parse(localStorage.getItem(key(502, 'preferences'))!).fontSize).toBe(18);
  expect(JSON.parse(localStorage.getItem(key(501, 'preferences'))!).fontSize).toBe(24);
  page.rerender(view(501));
  expect(screen.getByText('Account one highlight')).toBeVisible();
});

it('shares supported display values between Studio and Tab View', () => {
  const page = render(view(501, 'learner', true));
  fireEvent.click(screen.getByRole('button', { name: 'Set Studio size' }));
  page.rerender(view(501));
  fireEvent.click(screen.getByRole('button', { name: 'Increase text size' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  expect(JSON.parse(localStorage.getItem(key(501, 'preferences'))!).fontSize).toBe(26);
});

it.each(['staff', 'admin'])('never reads or saves learner storage in %s preview', role => {
  localStorage.setItem(key(501, 'document'), JSON.stringify({ sourceHtml: content, html: '<p>Owner secret</p>' }));
  const before = { ...localStorage };
  render(view(501, role));
  expect(screen.queryByText('Owner secret')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Increase text size' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  expect({ ...localStorage }).toEqual(before);
});
