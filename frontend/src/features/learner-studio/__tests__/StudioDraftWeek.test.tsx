import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StudioDraftWeek } from '../StudioDraftWeek';
import type { ModuleCatalogueItem } from '@/pages/curriculum/module-builder/moduleAuthoringData';
import type { WeekPointDrafts } from '@/pages/curriculum/module-builder/useWeekPointDrafts';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
describe('author draft Studio projection', () => {
  it('shows unsaved Point membership and current activity titles without saving or mutating another week', () => {
    vi.stubGlobal('fetch', vi.fn(() => { throw new Error('An existing author draft needs no API call'); }));
    const module = { id: 'M1', title: 'Synthetic draft', weekStructure: [
      { id: 'W1', weekNumber: 1, title: 'Current unsaved title', components: [
        { id: 'A1', title: 'Reading draft', type: 'reading', settings: {}, expectedOtjh: .5 },
        { id: 'A2', title: 'Assignment draft', type: 'assignment', settings: {}, expectedOtjh: 1 },
      ] }, { id: 'W2', weekNumber: 2, title: 'Another week', components: [] },
    ] } as ModuleCatalogueItem;
    const before = structuredClone(module);
    const points = [{ id: 'p1', title: 'An unsaved idea', componentIds: ['A1', 'removed'] }];
    const drafts = { get: vi.fn(() => ({ points })) } as unknown as WeekPointDrafts;
    const inspect = vi.fn();
    render(<StudioDraftWeek module={module} weekId="W1" pointDrafts={drafts} onInspect={inspect} onReturn={vi.fn()} />);
    expect(screen.getByRole('heading', { name: 'An unsaved idea' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Other activities' })).toBeVisible();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Current unsaved title');
    fireEvent.click(screen.getAllByRole('button', { name: 'Preview activity' })[0]);
    expect(inspect).toHaveBeenCalledWith('A1');
    expect(drafts.get).toHaveBeenCalledWith('M1', 'W1');
    expect(module).toEqual(before);
    expect(fetch).not.toHaveBeenCalled();
  });
});
