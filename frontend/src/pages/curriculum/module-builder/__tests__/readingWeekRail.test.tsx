import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WeekComponentRail } from '../../week-builder/page';
import { createEmptyComponent, type ModuleComponent } from '../moduleAuthoringData';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('adds a live and its recording together only after confirmation, then protects a booked session', async () => {
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected request'); }));
  const reading = createEmptyComponent('WEEK-13', 'reading', 1);
  const onChange = vi.fn();
  const prepareLive = vi.fn(async (component: ModuleComponent) => {
    Object.assign(component.settings, { sessionDate: '2027-03-31', readingWeekRequest: component.id });
    return true;
  }).mockResolvedValueOnce(false);
  const props = { weekId: reading.weekId, prepareLive, selectedId: null, onSelectId: vi.fn(), onChange, pointsByType: {} };
  const rail = (components: ModuleComponent[]) => <WeekComponentRail {...props} variant="nested" components={components} />;
  const view = render(rail([reading]));
  fireEvent.click(screen.getByRole('button', { name: 'Add component' }));
  const add = screen.getByRole('button', { name: /^Live (Teams )?Session/i });
  await act(async () => { fireEvent.click(add); });
  expect(prepareLive).toHaveBeenCalledOnce();
  expect(onChange).not.toHaveBeenCalled();
  await act(async () => { fireEvent.click(add); });
  expect(onChange).toHaveBeenCalledOnce();
  const next = onChange.mock.calls[0][0] as ModuleComponent[];
  expect(next.map(item => item.type)).toEqual(['reading', 'live-session', 'recording-placeholder']);
  const [, live, recording] = next;
  expect(recording.settings.linkedLiveSessionComponentId).toBe(live.id);
  view.rerender(rail(next));
  expect(screen.getByText('Exception pending save')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Withdraw' })).toBeTruthy();
  const booked = { ...live, settings: { ...live.settings, readingWeekRequest: '',
    readingWeekApproval: JSON.stringify({ scope: ['MOD-A', '', '', live.weekId, live.id, '2027-03-31'] }) + ':signed',
    teamsOccurrenceId: 'confirmed' } };
  view.rerender(rail([reading, booked, recording]));
  expect(screen.getByText('Exceptional session')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Withdraw' })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});
