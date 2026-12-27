import type { ComponentProps, ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useCurriculumEntities } from '@/hooks/useCurriculumEntities';
import type { CurriculumCohort, CurriculumGroup, CurriculumModule, CurriculumProgramme } from '@/lib/curriculumApi';
import { ModuleFormDrawer } from '../shared/entities/moduleForm';
import CohortWorkspacePage from './page';

vi.mock('@/hooks/useCurriculumEntities', () => ({ useCurriculumEntities: vi.fn() }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('../shared/entities/scopeAchievement', () => ({ ScopeAchievementPanel: () => null }));
vi.mock('../shared/entities/forms', () => ({
  CohortFormDrawer: () => null,
  GroupFormDrawer: ({ open, defaults, lockCohort }: { open: boolean; defaults: { cohortId: string }; lockCohort: boolean }) => open
    ? <section aria-label="Group form"><output>{defaults.cohortId}</output><span>{lockCohort ? 'Cohort fixed' : 'Cohort selectable'}</span></section>
    : null,
}));
vi.mock('../shared/entities/moduleForm', () => ({
  ModuleFormDrawer: vi.fn((props: ComponentProps<typeof ModuleFormDrawer>) => props.open ? (
    <section aria-label="Module form">
      <span>{props.module ? `Editing ${props.module.name}` : 'New module'}</span>
      <output aria-label="Placement">{JSON.stringify(props.defaults)}</output>
      <span>{props.lockGroup ? 'Group fixed' : 'Group selectable'}</span>
      <button onClick={props.onClose}>Close module form</button>
      <button onClick={() => props.onSavingChange?.(true)}>Start saving</button>
      <button onClick={() => void props.onSaved({ catalogueId: 'new-module', name: 'New module', created: true })}>Finish saving</button>
    </section>
  ) : null),
}));

const programme = { id: 'P', name: 'Synthetic programme' } as CurriculumProgramme;
const cohort = { id: 'C', name: 'Synthetic cohort', programmeId: 'P', startDate: '2027-02-01' } as CurriculumCohort;
const group = { id: 'G1', name: 'Group 1', cohortId: 'C', programmeId: 'P', coach: 'Synthetic coach' } as CurriculumGroup;
const otherGroup = { ...group, id: 'G2', name: 'Group 2' };
const foreignGroup = { ...group, id: 'foreign', name: 'Other cohort group', cohortId: 'other-cohort' };
const existingModule = { id: 'M', name: 'Existing module', groupId: 'G1', programmeId: 'P', cohortId: 'C', weeks: 2 } as CurriculumModule;
let entities: ReturnType<typeof useCurriculumEntities>;

function Page() {
  return <MemoryRouter initialEntries={['/curriculum/cohorts/C']}>
    <Routes><Route path="/curriculum/cohorts/:id" element={<CohortWorkspacePage />} /></Routes>
  </MemoryRouter>;
}

function openModules() {
  fireEvent.click(screen.getByRole('button', { name: /^Modules/ }));
}

function placement() {
  return JSON.parse(screen.getByLabelText('Placement').textContent || '{}');
}

describe('adding modules from a cohort', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    const fixture = {
      programmes: [programme], cohorts: [cohort], groups: [foreignGroup, group], modules: [existingModule],
      holidays: [], coaches: [], tutors: [], teamsMeetings: [],
      entities: { programmes: [programme], cohorts: [cohort], groups: [foreignGroup, group], modules: [existingModule],
        holidays: [], coaches: [], tutors: [], teamsMeetings: [] },
      loading: false, loaded: true, refreshing: false, error: null, staffError: null,
      reload: vi.fn(async () => entities.entities), applyLocal: vi.fn(),
    };
    entities = fixture;
    vi.mocked(useCurriculumEntities).mockImplementation(() => entities);
  });
  afterEach(cleanup);

  it('opens the existing creation form directly for the only group in this cohort', () => {
    render(<Page />);
    expect(screen.queryByRole('button', { name: 'Add module' })).not.toBeInTheDocument();
    openModules();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    expect(screen.getByText('New module')).toBeVisible();
    expect(placement()).toEqual({ programmeId: 'P', cohortId: 'C', groupId: 'G1' });
    expect(screen.getByText('Group fixed')).toBeVisible();
    expect(screen.queryByRole('combobox', { name: /Group/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add group' })).toBeVisible();
  });

  it('requires a group choice and excludes groups from other cohorts', async () => {
    const user = userEvent.setup();
    entities.groups = [foreignGroup, group, otherGroup];
    render(<Page />);
    openModules();
    await user.click(screen.getByRole('button', { name: 'Add module' }));
    expect(screen.getByRole('button', { name: 'Continue to module' })).toBeDisabled();
    await user.click(screen.getByRole('combobox', { name: /Group/ }));
    expect(screen.queryByRole('option', { name: 'Other cohort group' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('option', { name: 'Group 2' }));
    await user.click(screen.getByRole('button', { name: 'Continue to module' }));
    expect(placement()).toEqual({ programmeId: 'P', cohortId: 'C', groupId: 'G2' });
    expect(screen.getByText('Group fixed')).toBeVisible();
  });

  it('cancels the group chooser without opening a module or saving anything', async () => {
    entities.groups = [group, otherGroup];
    render(<Page />);
    openModules();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('region', { name: 'Module form' })).not.toBeInTheDocument();
    expect(entities.reload).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    expect(screen.getByRole('button', { name: 'Continue to module' })).toBeDisabled();
  });

  it('opens Add group with the cohort fixed when no group belongs to this cohort', () => {
    entities.groups = [foreignGroup];
    entities.modules = [];
    render(<Page />);
    openModules();
    expect(screen.getByText('Add a group to this cohort first, then use Add module.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    expect(screen.getByRole('region', { name: 'Group form' })).toHaveTextContent('C');
    expect(screen.getByText('Cohort fixed')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Module form' })).not.toBeInTheDocument();
  });

  it('retains the existing module edit contract after closing a new module', () => {
    render(<Page />);
    openModules();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close module form' }));
    fireEvent.click(screen.getByRole('button', { name: 'Edit module' }));
    expect(screen.getByText('Editing Existing module')).toBeVisible();
    expect(screen.getByText('Group selectable')).toBeVisible();
    expect(placement().groupId).toBe('G1');
  });

  it('refreshes the cohort after the existing module form completes its save', async () => {
    render(<Page />);
    openModules();
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish saving' }));
    await waitFor(() => expect(entities.reload).toHaveBeenCalledExactlyOnceWith({ silent: true }));
  });

  it('disables another creation while saving or refreshing', () => {
    const view = render(<Page />);
    openModules();
    entities.refreshing = true;
    view.rerender(<Page />);
    expect(screen.getByRole('button', { name: 'Add module' })).toBeDisabled();
    entities.refreshing = false;
    view.rerender(<Page />);
    fireEvent.click(screen.getByRole('button', { name: 'Add module' }));
    fireEvent.click(screen.getByRole('button', { name: 'Start saving' }));
    expect(screen.getByRole('button', { name: 'Creating module...' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Edit module' })).toBeDisabled();
  });

  it('does not continue with a selected group removed by a refresh', async () => {
    const user = userEvent.setup();
    entities.groups = [group, otherGroup];
    const view = render(<Page />);
    openModules();
    await user.click(screen.getByRole('button', { name: 'Add module' }));
    await user.click(screen.getByRole('combobox', { name: /Group/ }));
    await user.click(screen.getByRole('option', { name: 'Group 2' }));
    entities.groups = [group];
    view.rerender(<Page />);
    expect(screen.getByRole('button', { name: 'Continue to module' })).toBeDisabled();
    expect(screen.queryByRole('region', { name: 'Module form' })).not.toBeInTheDocument();
  });
});
