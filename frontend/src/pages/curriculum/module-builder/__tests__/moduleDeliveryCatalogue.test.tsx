import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, MemoryRouter, RouterProvider, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import type { CurriculumCohort, CurriculumGroup, CurriculumModule, CurriculumProgramme, FreeCourseAuthoringDocument } from '@/lib/curriculumApi';
import { fetchCurriculumDeliveryScope, fetchCurriculumOverview, fetchCurriculumTeamsMeetingSummaries, fetchFreeCourseAuthoringCourse } from '@/lib/curriculumApi';
import { fetchAssignedLearners } from '@/api/assignedLearners';
import { fetchModuleCatalogueActivity } from '@/api/moduleCatalogueActivity';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { showCurriculumAlert, showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import Swal from 'sweetalert2';
import catalogueStyles from '../ModuleCatalogue.module.css';
vi.mock('@/api/moduleCatalogueActivity', () => ({ fetchModuleCatalogueActivity: vi.fn() }));
vi.mock('@/api/assignedLearners', () => ({
  fetchLearnerStatusCounts: vi.fn(async (_scope: string, ids: string[]) => Object.fromEntries(ids.map(id => {
    const count = modules.find(module => module.moduleCatalogueId === id)?.assignments || 0;
    return [id, { total: count, statuses: count ? { active: count - 1, withdrawn: 1 } : {} }];
  }))),
  fetchAssignedLearners: vi.fn(async () => ({ scope: 'module', id: 'MOD-1', status: 'active', total: 0, filteredTotal: 0, page: 1, pageSize: 25, learners: [] })),
}));

/**
 * The delivery side of the catalogue, which arrived here when the separate
 * Curriculum -> Modules page was removed. Module Builder is now the single list
 * of modules, so the three things that list existed for have to hold here:
 *
 *   catalogue -> read which cohort and group run a module, and when
 *   catalogue -> narrow to one group through the Programme/Cohort/Group cascade
 *   catalogue -> get into a delivery, which is where it is edited
 *
 * The card carries only what is read at a glance. Staffing and the rest of the
 * delivery are edited one click away, in the workspace each row opens, so the
 * tutor is deliberately not on the card and cannot be changed from it.
 */

const reload = vi.fn(async () => null);
const fetchLearnerAssignments = vi.fn();
const fetchCurriculumScopeLearnerKsbImpact = vi.fn();

vi.mock('@/api/curriculumLearnerAssignments', async importOriginal => ({
  ...(await importOriginal<typeof import('@/api/curriculumLearnerAssignments')>()),
  fetchLearnerAssignments: (...args: unknown[]) => fetchLearnerAssignments(...args),
}));

vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ auth: null }),
}));

vi.mock('@/components/feature/CurriculumSweetAlert', () => ({
  showCurriculumAlert: vi.fn(async () => undefined),
  showCurriculumConfirm: vi.fn(async () => undefined),
  showCurriculumLoading: vi.fn(),
  closeCurriculumLoading: vi.fn(),
}));

vi.mock('@/pages/curriculum/shared/entities/moduleForm', () => ({
  ModuleFormDrawer: ({ open, defaults, freeCourse, module }: {
    open: boolean;
    freeCourse?: boolean;
    module?: { id: string; isFreeCourse?: boolean; price?: string | null } | null;
    defaults?: { programmeId?: string; cohortId?: string; groupId?: string };
  }) => open ? (
    <div data-testid="module-form-defaults" data-free-course={Boolean(freeCourse || module?.isFreeCourse)} data-editing-id={module?.id} data-price={module?.price}>
      {defaults?.programmeId}|{defaults?.cohortId}|{defaults?.groupId}
    </div>
  ) : null,
}));

vi.mock('@/pages/curriculum/shared/components/weekAuthoringLazy', () => ({
  ComponentEditor: ({ component, onBack }: { component: { title: string }; onBack: () => void }) => (
    <div>
      <button type="button" title="Back to week overview" onClick={onBack}>Back</button>
      <span>{component.title}</span>
    </div>
  ),
  WeekComponentRail: ({ weekId, components, onChange, onSelectId }: {
    weekId: string;
    components: Array<{ id: string }>;
    onChange: (components: unknown[]) => void;
    onSelectId: (id: string) => void;
  }) => (
    <div data-testid="week-component-rail">
      <button type="button" onClick={() => {
        const component = {
          id: 'COMP-FROM-RAIL',
          weekId,
          type: 'powerpoint',
          title: 'Rail PowerPoint',
          description: '',
          expectedOtjh: 2,
          points: 5,
          reflectionRequired: false,
          reflectionQuestion: '',
          workplaceEvidenceRequired: false,
          tutorValidationRequired: false,
          ksbMappings: [],
          settings: {},
        };
        onChange([...components, component]);
        onSelectId(component.id);
      }}>Add from rail</button>
    </div>
  ),
  WeekOverviewPanel: () => <p>Select a part on the rail to edit it.</p>,
}));

vi.mock('@/pages/curriculum/week-builder/weekTemplateData', () => ({
  fetchComponentPointsDefaults: vi.fn(async () => ({})),
  loadCurriculumScope: vi.fn(async () => ({ programmes: [], cohorts: [], groups: [] })),
  fetchWeekTemplates: vi.fn(async () => []),
  fetchWeekTemplateDetail: vi.fn(async () => null),
  filterWeekTemplatesForScope: () => [],
}));

const programmes = [
  // The programme's standard, spelt as the programmes API sends it (`standard:<ref>-v<1-1>`).
  { id: 'program-data', sourceId: 'PROG-DATA', name: 'Data Analyst', ksbProfileSourceId: 'standard:st0118-v1-1' },
  { id: 'program-net', sourceId: 'PROG-NET', name: 'Network Engineer' },
] as CurriculumProgramme[];

const cohorts = [{ id: 'COHORT-1', name: 'Sept 2026', programmeId: 'PROG-DATA', programme: 'Data Analyst' }] as CurriculumCohort[];
const groups = [{ id: 'GROUP-1', name: 'Group A', cohortId: 'COHORT-1', cohort: 'Sept 2026', programmeId: 'PROG-DATA', programme: 'Data Analyst' }] as CurriculumGroup[];

const initialModules = [
  {
    id: 'MOD-1',
    moduleCatalogueId: 'MOD-1',
    name: 'Data Foundations',
    programme: 'Data Analyst',
    programmeId: 'PROG-DATA',
    cohortId: 'COHORT-1',
    cohort: 'Sept 2026',
    groupId: 'GROUP-1',
    group: 'Group A',
    tutor: 'Tutor One',
    tutorId: 'TUTOR-1',
    weeks: 6,
    sessionsNumber: 6,
    lessons: 3,
    totalOtjh: 7.5,
    ksbCount: 5,
    startDate: '2026-09-02',
    endDate: '2026-10-07',
    status: 'published',
  },
  {
    id: 'MOD-2',
    moduleCatalogueId: 'MOD-2',
    name: 'Network Basics',
    programme: 'Network Engineer',
    programmeId: 'PROG-NET',
    cohortId: 'COHORT-2',
    cohort: 'Jan 2027',
    groupId: 'GROUP-2',
    group: 'Group B',
    tutor: '',
    weeks: 4,
    sessionsNumber: 4,
    status: 'draft',
  },
] as CurriculumModule[];
let modules = initialModules;

vi.mock('@/hooks/useCurriculumModules', () => ({
  useCurriculumModules: () => ({ modules, loading: false, error: null, reload }),
}));

vi.mock('@/hooks/useCurriculumProgrammes', () => ({
  useCurriculumProgrammes: () => ({ programmes, loading: false, error: null, reload: vi.fn() }),
}));


function freeCourseDocuments(): FreeCourseAuthoringDocument[] {
  return modules.filter(module => module.isFreeCourse).map(module => ({
    schemaVersion: '1', scope: 'course', revision: 'synthetic-revision',
    course: { courseId: `FREE-${module.moduleCatalogueId}`, courseName: module.name,
      description: '', coverImageUrl: '', displayOrder: 0, courseType: 'free',
      isForSale: module.isForSale === true, price: module.price ?? null, currency: 'GBP' },
    weeks: Array.from({ length: module.weeks || 0 }, (_, index) => ({
      freeCourseWeekId: `FREE-WEEK-${index}`, legacyCopiedFromWeekId: null, weekNumber: index + 1,
      title: `Week ${index + 1}`, summary: '', learningOutcomes: [], status: 'active',
      holidayNoteEnabled: false, holidayNote: '', displayOrder: index, components: [],
    })),
    integrity: { status: 'ok', issues: [], legacyQuizReferenceCount: 0 },
  }));
}

function freeCourseCatalogue() {
  const documents = freeCourseDocuments();
  return { schemaVersion: '1', scope: 'catalogue', revision: 'synthetic-catalogue', documents,
    courses: documents.map(document => ({ ...document.course, weekCount: document.weeks.length,
      componentCount: 0, totalOtjh: 0, authoringHref: '' })) };
}

vi.mock('@/lib/curriculumApi', async importOriginal => ({
  ...(await importOriginal<typeof import('@/lib/curriculumApi')>()),
  // The standards list spells the same version `st0118-v11`.
  fetchCurriculumStandards: vi.fn(async () => [{ id: 'st0118-v11', code: 'ST0118', standardRef: 'ST0118', version: '1.1', name: 'Data analyst', total: 0, ksbs: [] }]),
  fetchFreeCourseCatalogueSummary: vi.fn(async () => ({ learnerCounts: {}, archivedCourseIds: [], archiveAvailable: true })),
  fetchCurriculumLiveSessionOccurrences: vi.fn(async () => ({ occurrences: [] })),
  fetchCurriculumTutors: vi.fn(async () => [{ id: 1, name: 'Tutor One' }, { id: 2, name: 'Tutor Two' }]),
  fetchCurriculumTeamsMeetingSummaries: vi.fn(async () => []),
  fetchCurriculumOverview: vi.fn(async () => ({ programmes, cohorts, groups, modules })),
  fetchCurriculumDeliveryScope: vi.fn(async () => ({ cohorts, groups })),
  fetchCurriculumHolidays: vi.fn(async () => []),
  // Free courses now use their native catalogue/document API and distinct IDs.
  fetchFreeCourseAuthoringCatalogue: vi.fn(async () => freeCourseCatalogue()),
  fetchFreeCourseAuthoringCatalogueWithDocuments: vi.fn(async () => freeCourseCatalogue()),
  fetchFreeCourseAuthoringCourse: vi.fn(async (id: string) => {
    const document = freeCourseDocuments().find(item => item.course.courseId === id);
    if (!document) throw new Error(`Unknown synthetic free course: ${id}`);
    return document;
  }),
  fetchCurriculumScopeLearnerKsbImpact: (...args: unknown[]) => fetchCurriculumScopeLearnerKsbImpact(...args),
}));

// The independent Free Course workspace reads its canonical documents, not
// module-authoring payloads. Keep real catalogue/editor behavior in these tests.
function freeDocuments() {
  return modules.filter(module => module.isFreeCourse).map(module => ({
    schemaVersion: '1', scope: 'course', revision: 'free-revision-1',
    course: { courseId: module.moduleCatalogueId, courseName: module.name, description: '', coverImageUrl: '',
      displayOrder: 0, courseType: 'free', isForSale: Boolean(module.isForSale), price: module.price ?? null, currency: 'GBP' },
    weeks: Array.from({ length: module.weeks || 0 }, (_, index) => ({ freeCourseWeekId: `W-${module.id}-${index}`,
      weekNumber: index + 1, title: `Week ${index + 1}`, summary: '', learningOutcomes: [], status: 'active',
      holidayNoteEnabled: false, holidayNote: '', displayOrder: index, components: [] })),
    integrity: { status: 'ok', issues: [], legacyQuizReferenceCount: 0 },
  }));
}

async function renderCatalogue(search = '', expectedTitle = 'Data Foundations') {
  window.history.replaceState({}, '', `/curriculum/module-builder${search}`);
  const { default: ModuleBuilder } = await import('../page');
  const result = render(
    <MemoryRouter initialEntries={[`/curriculum/module-builder${search}`]}>
      <ModuleBuilder />
    </MemoryRouter>,
  );
  if (expectedTitle) await screen.findByText(expectedTitle);
  return result;
}

async function assertFreshDuplicateDialog() {
  const fire = vi.spyOn(Swal, 'fire')
    .mockResolvedValueOnce({ isConfirmed: true, value: { programme: programmes[0], cohort: cohorts[0], group: groups[0] } } as never)
    .mockResolvedValueOnce({ isConfirmed: false } as never);
  await renderCatalogue('?all=1');
  await userEvent.click(cardFor('Data Foundations').getByRole('button', { name: 'Duplicate module' }));
  await waitFor(() => expect(fire).toHaveBeenCalledTimes(2));
  const options = fire.mock.calls[1][0] as unknown as { title: string; html: string; preConfirm: () => unknown };
  expect(options.title).toBe('New module start date');
  expect(options.html).toContain('without learners, meeting participants or Teams meeting links');
  expect(options.html).not.toContain('duplicate-teams-shared');
  const popup = document.createElement('div'); popup.innerHTML = options.html;
  vi.spyOn(Swal, 'getPopup').mockReturnValue(popup);
  const validation = vi.spyOn(Swal, 'showValidationMessage').mockImplementation(() => {});
  expect(options.preConfirm()).toBe(false);
  expect(validation).toHaveBeenCalledWith('Choose the Start Date for the new module.');
  popup.querySelector<HTMLInputElement>('#duplicate-start-date')!.value = '2026-11-20';
  expect(options.preConfirm()).toEqual({ startDate: '2026-11-20' });
  expect(vi.mocked(fetch).mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
}

/** Opens the app's SelectMenu combobox and picks the option with this label. */
async function chooseOption(user: ReturnType<typeof userEvent.setup>, comboboxLabel: string, optionLabel: string) {
  await user.click(screen.getByLabelText(comboboxLabel));
  await user.click(await screen.findByRole('option', { name: optionLabel }));
}

/** The catalogue card a module's title sits in. */
function cardFor(title: string) {
  const heading = screen.getByRole('heading', { name: title, level: 3 });
  const card = heading.closest('article');
  if (!card) throw new Error(`No catalogue card rendered for ${title}`);
  return within(card);
}

/**
 * One delivery line inside a card, identified by its cohort / group label. The
 * row is a link when the delivery has an id to open, so match either element.
 *
 * The label is read from the chip's title rather than its own text: the cohort
 * and group names inside it are each a link to that record's workspace now, so
 * the visible label is split across elements.
 */
function deliveryRowFor(title: string, deliveryLabel: string) {
  const row = cardFor(title).getByTitle(`Cohort / group: ${deliveryLabel}`).closest('a, div') as HTMLElement | null;
  if (!row) throw new Error(`No delivery row rendered for ${deliveryLabel}`);
  return within(row);
}

function HistoryProbe() {
  const location = useLocation();
  return <output data-testid="history-location">{location.pathname}{location.search}</output>;
}

describe('Module Builder delivery catalogue', { timeout: 15000 }, () => {
  beforeEach(() => {
    clearAllCachedResources();
    modules = initialModules.map(module => ({ ...module, assignments: module.id === 'MOD-1' ? 3 : 0 }));
    vi.mocked(fetchModuleCatalogueActivity).mockReset().mockImplementation(async () => Object.fromEntries(modules.map(module => [module.moduleCatalogueId!, { source: 'new_lms' as const, startDate: '2000-01-01', lastLiveDate: '2099-12-31' }])));
    reload.mockClear();
    vi.mocked(fetchAssignedLearners).mockClear();
    vi.mocked(fetchCurriculumDeliveryScope).mockClear();
    vi.mocked(fetchCurriculumOverview).mockClear();
    vi.mocked(fetchCurriculumTeamsMeetingSummaries).mockReset().mockResolvedValue([]);
    vi.mocked(showCurriculumAlert).mockClear();
    vi.mocked(showCurriculumConfirm).mockClear();
    fetchLearnerAssignments.mockReset().mockResolvedValue({
      target: { scope: 'module', id: 'MOD-1', name: 'Data Foundations', moduleCount: 1, programmeName: 'Data Analyst' },
      learners: [],
      totals: { learnerCount: 0, assignedCount: 0 },
    });
    fetchCurriculumScopeLearnerKsbImpact.mockReset().mockResolvedValue({
      assignedLearnerCount: 1,
      assignedLearners: [{ id: 'learner-1', name: 'A Learner', email: 'learner@example.com', programme: 'Data Analyst', programmeStatus: 'active', cohort: 'Sept 2026', group: 'Group A', lifecycleStatus: 'active' }],
      otjhAchievement: { achievedTotal: 2, plannedTotal: 4, progressPercentage: 50, learners: [{ learnerId: 'learner-1', learnerName: 'A Learner', email: 'learner@example.com', cohort: 'Sept 2026', group: 'Group A', plannedOtjh: 4, achievedOtjh: 2, declaredOtjh: 0, completedActivityCount: 1, reflectionCount: 0, progressPercentage: 50 }] },
      ksbAchievement: { achievedWeightTotal: 1.5, expectedWeightTotal: 3, progressPercentage: 50 },
      learnerKsbConsumption: [{ learnerId: 'learner-1', learnerName: 'A Learner', email: 'learner@example.com', cohort: 'Sept 2026', group: 'Group A', consumedWeightTotal: 1.5, expectedWeightTotal: 3, progressPercentage: 50 }],
    });
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
      id: 'module-MOD-1',
      catalogueId: 'MOD-1',
      programmeId: '',
      programmeName: '',
      title: 'Data Foundations',
      description: '',
      status: 'published',
      ksbProfileSourceId: '',
      sessionsNumber: 0,
      weeks: 0,
      totalOtjh: 0,
      ksbCount: 0,
      lessonCount: 0,
      quizCount: 0,
      qualityScore: 0,
      moduleKsbMappings: [],
      completionCriteria: {},
      advancedDetails: {},
      background: '',
      epaRequirements: [],
      qualificationOutcomes: [],
      weekStructure: [],
    }), { status: 200, headers: { 'Content-Type': 'application/json' } })));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState({}, '', '/');
  });

  describe('standalone module duplicate', () => {
    afterEach(() => vi.restoreAllMocks());
    it('requires a new start date and offers no original meeting links', assertFreshDuplicateDialog);
  });

  it('loads filter scope without the complete overview on catalogue mount', async () => {
    await renderCatalogue();
    await waitFor(() => expect(fetchCurriculumDeliveryScope).toHaveBeenCalledTimes(1));
    expect(fetchCurriculumOverview).not.toHaveBeenCalled();
    expect(screen.getByText('Data Foundations')).toBeInTheDocument();
  });

  it('reveals and collapses a long description without changing its text or another module', async () => {
    const description = 'Synthetic module description. '.repeat(35);
    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, notes: description } : module);
    await renderCatalogue();
    const card = cardFor('Data Foundations');
    const toggle = card.getByRole('button', { name: 'Show full description' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    const fullText = document.getElementById(toggle.getAttribute('aria-controls')!);
    expect(fullText?.textContent).toBe(description.trim());
    await userEvent.click(toggle);
    expect(card.getByRole('button', { name: 'Show less' })).toHaveAttribute('aria-expanded', 'true');
    expect(cardFor('Network Basics').queryByRole('button', { name: 'Show less' })).not.toBeInTheDocument();
    await userEvent.click(card.getByRole('button', { name: 'Show less' }));
    expect(card.getByRole('button', { name: 'Show full description' })).toHaveAttribute('aria-expanded', 'false');
    expect(fullText?.textContent).toBe(description.trim());
  });

  it('keeps the full-description control available even when the preview text fits', async () => {
    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, notes: 'Short synthetic description.' } : module);
    await renderCatalogue();
    expect(cardFor('Data Foundations').getByRole('button', { name: 'Show full description' })).toHaveAttribute('aria-expanded', 'false');
    expect(cardFor('Network Basics').queryByRole('button', { name: 'Show full description' })).not.toBeInTheDocument();
  });

  it('shows the saved cover and opens the existing editor for the matching module image', async () => {
    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, coverImage: '/synthetic-module-cover.png' } : module);
    await renderCatalogue();
    expect(cardFor('Data Foundations').getByRole('img', { name: 'Cover for Data Foundations' })).toHaveAttribute('src', '/synthetic-module-cover.png');
    expect(cardFor('Data Foundations').getByRole('img').closest('header')).toContainElement(cardFor('Data Foundations').getByRole('heading', { level: 3 }));
    expect(cardFor('Network Basics').queryByRole('img')).not.toBeInTheDocument();
    expect(cardFor('Network Basics').getByRole('button', { name: 'Upload image' })).toBeInTheDocument();
    await userEvent.click(cardFor('Data Foundations').getByRole('button', { name: 'Change image' }));
    expect(screen.getByTestId('module-form-defaults')).toHaveAttribute('data-editing-id', 'MOD-1');
    expect(vi.mocked(fetch).mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
  });

  it('replaces a failed cover locally and recovers when that module gets a new image URL', async () => {
    modules = modules.map(module => ({ ...module, coverImage: module.id === 'MOD-1' ? '/missing-cover.png' : '/other-cover.png' }));
    const view = await renderCatalogue();
    await cardFor('Data Foundations').findByRole('button', { name: 'Data Foundations: 3 learners' });
    const reads = vi.mocked(fetch).mock.calls.length;
    fireEvent.error(cardFor('Data Foundations').getByRole('img', { name: 'Cover for Data Foundations' }));
    expect(cardFor('Data Foundations').getByRole('img', { name: 'Cover unavailable for Data Foundations' })).toHaveTextContent('Image unavailable');
    expect(cardFor('Data Foundations').queryByRole('img', { name: 'Cover for Data Foundations' })).not.toBeInTheDocument();
    expect(cardFor('Network Basics').getByRole('img', { name: 'Cover for Network Basics' })).toHaveAttribute('src', '/other-cover.png');
    expect(cardFor('Data Foundations').getByRole('button', { name: 'Change image' })).toBeEnabled();
    expect(vi.mocked(fetch).mock.calls).toHaveLength(reads);

    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, coverImage: '/replacement-cover.png' } : module);
    const { default: ModuleBuilder } = await import('../page');
    view.rerender(<MemoryRouter initialEntries={['/curriculum/module-builder']}><ModuleBuilder /></MemoryRouter>);
    expect(cardFor('Data Foundations').getByRole('img', { name: 'Cover for Data Foundations' })).toHaveAttribute('src', '/replacement-cover.png');
    expect(cardFor('Data Foundations').queryByRole('img', { name: 'Cover unavailable for Data Foundations' })).not.toBeInTheDocument();
    await userEvent.click(cardFor('Data Foundations').getByRole('button', { name: 'Change image' }));
    expect(screen.getByTestId('module-form-defaults')).toHaveAttribute('data-editing-id', 'MOD-1');
  });

  it('retains all delivery scopes and dates when one catalogue module runs in multiple groups', async () => {
    modules = [...modules, { ...modules[0], id: 'MOD-1-SECOND', cohortId: 'COHORT-SECOND', cohort: 'Second cohort', groupId: 'GROUP-SECOND', group: 'Second group', startDate: '2027-02-01', endDate: '2027-03-08' }];
    await renderCatalogue();
    expect(screen.getAllByRole('heading', { name: 'Data Foundations', level: 3 })).toHaveLength(1);
    expect(deliveryRowFor('Data Foundations', 'Sept 2026 / Group A').getByText('02 Sept 2026 – 07 Oct 2026')).toBeInTheDocument();
    expect(deliveryRowFor('Data Foundations', 'Second cohort / Second group').getByText('01 Feb 2027 – 08 Mar 2027')).toBeInTheDocument();
  });

  it('keeps upcoming meeting totals on the correct module in the status badge', async () => {
    vi.mocked(fetchCurriculumTeamsMeetingSummaries).mockResolvedValueOnce([{
      moduleCatalogueId: 'MOD-1', liveSessionId: 'SYNTHETIC-SERIES', status: 'scheduled',
      joinUrl: '', webLink: '', organizerEmail: 'organizer@example.com', repeatPattern: 'weekly',
      startDateTime: '2027-01-01T09:00:00Z', durationMinutes: 60, occurrenceCount: 20,
      upcomingCount: 12, syncedCount: 20, nextOccurrence: '2027-01-01T09:00:00Z', updatedAt: '',
    }]);
    await renderCatalogue();
    expect(await cardFor('Data Foundations').findByText('12 upcoming')).toBeInTheDocument();
    expect(cardFor('Data Foundations').getByTitle('Teams: 12 upcoming')).toBeInTheDocument();
    expect(cardFor('Network Basics').queryByText('12 upcoming')).not.toBeInTheDocument();
    expect(cardFor('Network Basics').getByText('Not created')).toBeInTheDocument();
  });

  it('shows the timed Teams archive error before opening the confirmation', async () => {
    vi.mocked(fetchCurriculumTeamsMeetingSummaries).mockResolvedValueOnce([{
      moduleCatalogueId: 'MOD-1', liveSessionId: 'SYNTHETIC-SERIES', status: 'scheduled',
      joinUrl: '', webLink: '', organizerEmail: 'organizer@example.com', repeatPattern: 'weekly',
      startDateTime: '2027-01-01T09:00:00Z', durationMinutes: 60, occurrenceCount: 20,
      upcomingCount: 12, syncedCount: 20, nextOccurrence: '2027-01-01T09:00:00Z', updatedAt: '',
    }]);
    await renderCatalogue();
    await screen.findByText('12 upcoming');

    await userEvent.click(cardFor('Data Foundations').getByRole('button', { name: 'Archive module' }));

    expect(showCurriculumAlert).toHaveBeenCalledWith(expect.objectContaining({
      title: 'Module could not be archived',
      text: 'This module has an active Teams calendar with future sessions. Cancel the Teams calendar before archiving the module.',
      icon: 'error',
      timer: 6000,
    }));
    expect(showCurriculumConfirm).not.toHaveBeenCalled();
  });

  it('opens the free course form from the button next to New module', async () => {
    await renderCatalogue();
    expect(screen.getByRole('button', { name: 'New module' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Free course' }));
    expect(await screen.findByPlaceholderText('e.g. Data Modelling')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Continue to components' })).toBeVisible();
  });

  it('filters deliveries by the tutor id they carry, labelled with the name', async () => {
    const user = userEvent.setup();
    await renderCatalogue('?catalogue=all');
    expect(cardFor('Network Basics')).toBeTruthy();
    await user.click(screen.getByLabelText('Tutor'));
    // Only tutors a delivery is assigned, by id; the directory's Tutor Two holds none.
    expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['All tutors', 'Tutor One']);
    await user.click(screen.getByRole('option', { name: 'Tutor One' }));
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Network Basics', level: 3 })).not.toBeInTheDocument());
    expect(cardFor('Data Foundations')).toBeTruthy();
    expect(screen.getByLabelText('Tutor')).toHaveTextContent('Tutor One');
  });

  it('drops a tutor name left in the address instead of matching it', async () => {
    await renderCatalogue('?catalogue=all&tutor=Tutor+One');
    await waitFor(() => expect(screen.getByLabelText('Tutor')).toHaveTextContent('All tutors'));
    expect(cardFor('Network Basics')).toBeTruthy();
  });

  it('keeps standalone free courses visible in All modules without a programme', async () => {
    modules.push({ id: 'MOD-FREE', moduleCatalogueId: 'MOD-FREE', name: 'Independent study',
      isFreeCourse: true, programme: '', programmeId: '', weeks: 2, lessons: 1, totalOtjh: 1.5, assignments: 0 } as CurriculumModule);
    await renderCatalogue('?catalogue=all');
    const card = cardFor('Independent study');
    expect(card.getByText('Free course')).toBeInTheDocument();
    expect(card.getByText('Independent')).toBeInTheDocument();
    expect(card.queryByRole('button', { name: 'Open delivery' })).not.toBeInTheDocument();
    expect(card.getByRole('button', { name: 'Duplicate free course' })).toBeInTheDocument();
    expect(card.getByRole('button', { name: 'Move to module' })).toBeInTheDocument();
    expect(cardFor('Data Foundations').queryByRole('button', { name: 'Move to module' })).not.toBeInTheDocument();
  });

  it('shows the GBP sale price on a standalone course and passes it to the editor', async () => {
    modules.push({ id: 'MOD-PRICED', moduleCatalogueId: 'MOD-PRICED', name: 'Paid independent study',
      isFreeCourse: true, isForSale: true, price: '49.99', currency: 'GBP',
      programme: '', programmeId: '', weeks: 2, lessons: 1, assignments: 0 } as CurriculumModule);
    await renderCatalogue('?catalogue=free', 'Paid independent study');
    const card = cardFor('Paid independent study');
    expect(card.getByText(/£49\.99/)).toBeInTheDocument();
    await userEvent.click(card.getByRole('button', { name: 'Edit components' }));
    expect(await screen.findByLabelText('Price (GBP)')).toHaveValue('49.99');
    expect(fetchFreeCourseAuthoringCourse).toHaveBeenCalledWith('FREE-MOD-PRICED', expect.any(AbortSignal));
  });

  it('filters independent free courses without delivery restrictions and restores the module filters', async () => {
    const user = userEvent.setup();
    modules.push({ id: 'MOD-FREE', moduleCatalogueId: 'MOD-FREE', name: 'Independent study',
      isFreeCourse: true, programme: '', programmeId: '', weeks: 2, lessons: 1, assignments: 0 } as CurriculumModule);
    await renderCatalogue('?programme=PROG-DATA&cohort=COHORT-1&group=GROUP-1&tutor=TUTOR-1');
    await waitFor(() => expect(screen.getByLabelText('Group')).toHaveTextContent('Group A'));
    expect(screen.queryByText('Independent study')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Free courses' })).toHaveTextContent('1'));

    await user.click(screen.getByRole('button', { name: 'Free courses' }));
    await screen.findByRole('heading', { name: 'Independent study', level: 3 });
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(cardFor('Independent study').getByRole('button', { name: 'Edit components' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Programme')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Free courses' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Active' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'All modules' })).toHaveAttribute('aria-pressed', 'false');

    await user.type(screen.getByPlaceholderText('Search modules, tutors, cohorts...'), 'missing');
    expect(screen.getByText('No free courses match this search')).toBeInTheDocument();
    expect(screen.getByText('0 shown')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Free courses' })).toHaveTextContent('1');
    await user.clear(screen.getByPlaceholderText('Search modules, tutors, cohorts...'));
    await user.click(screen.getByRole('button', { name: 'All modules' }));
    expect(screen.getByLabelText('Programme')).toHaveTextContent('Data Analyst');
    expect(screen.getByLabelText('Cohort')).toHaveTextContent('Sept 2026');
    expect(screen.getByLabelText('Group')).toHaveTextContent('Group A');
    expect(screen.getByLabelText('Tutor')).toHaveTextContent('Tutor One');
    expect(screen.queryByText('Independent study')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Free courses' }));
    await user.click(screen.getByRole('button', { name: 'Reset' }));
    expect(screen.getByRole('button', { name: 'Active' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Programme')).toHaveTextContent('All programmes');
    expect(screen.getByLabelText('Tutor')).toHaveTextContent('All tutors');
  });

  it('opens a free-course deep link and its native editor without waiting for live-teaching activity', async () => {
    const user = userEvent.setup();
    modules.push({ id: 'MOD-FREE', moduleCatalogueId: 'MOD-FREE', name: 'Independent study',
      isFreeCourse: true, programme: '', programmeId: '', weeks: 2, lessons: 1, assignments: 0 } as CurriculumModule);
    vi.mocked(fetchModuleCatalogueActivity).mockImplementation(() => new Promise(() => {}));
    await renderCatalogue('?catalogue=free', 'Independent study');
    expect(screen.getAllByRole('article')).toHaveLength(1);
    await user.click(cardFor('Independent study').getByRole('button', { name: 'Edit components' }));
    expect(await screen.findByLabelText('Course name')).toHaveValue('Independent study');
    expect(fetchFreeCourseAuthoringCourse).toHaveBeenCalledWith('FREE-MOD-FREE', expect.any(AbortSignal));
  });

  it('keeps the free-course filter in the address when opening content and returning', async () => {
    const user = userEvent.setup();
    modules.push({ id: 'MOD-FREE', moduleCatalogueId: 'MOD-FREE', name: 'Independent study',
      isFreeCourse: true, programme: '', programmeId: '', weeks: 0, lessons: 0, assignments: 0 } as CurriculumModule);
    window.history.replaceState({}, '', '/curriculum/module-builder');
    const { default: ModuleBuilder } = await import('../page');
    const router = createMemoryRouter([{ path: '*', element: <><ModuleBuilder /><HistoryProbe /></> }], {
      initialEntries: ['/curriculum/module-builder'],
    });
    render(<RouterProvider router={router} />);
    await screen.findByText('Data Foundations');
    await user.click(screen.getByRole('button', { name: 'Free courses' }));
    await waitFor(() => expect(screen.getByTestId('history-location')).toHaveTextContent('catalogue=free'));
    await screen.findByRole('heading', { name: 'Independent study', level: 3 });
    await user.click(cardFor('Independent study').getByRole('button', { name: 'Edit components' }));
    await screen.findByText('Course structure');
    await waitFor(() => expect(screen.getByTestId('history-location')).toHaveTextContent('freeCourse=FREE-MOD-FREE'));
    expect(new URLSearchParams(router.state.location.search).get('returnTo')).toContain('catalogue=free');
    await act(async () => { await router.navigate(-1); });
    await waitFor(() => expect(router.state.location.search).not.toContain('freeCourse='));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Free courses' })).toHaveAttribute('aria-pressed', 'true'));
    await screen.findByRole('heading', { name: 'Independent study', level: 3 });
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(cardFor('Independent study').getByRole('button', { name: 'Edit components' })).toBeInTheDocument();
  });

  it('defaults to dated live teaching from both LMS sources and reveals the rest only with All modules', async () => {
    const user = userEvent.setup();
    modules = [...modules, ...['Future teaching', 'Finished teaching', 'Missing start', 'Resources only'].map((name, index) => ({ ...initialModules[0], id: `MOD-${index + 3}`, moduleCatalogueId: `MOD-${index + 3}`, name }))];
    vi.mocked(fetchModuleCatalogueActivity).mockResolvedValue({
      'MOD-1': { source: 'new_lms', startDate: '2000-01-01', lastLiveDate: '2099-12-31' },
      'MOD-2': { source: 'old_lms', startDate: '2000-01-01', lastLiveDate: '2099-12-31' },
      'MOD-3': { source: 'new_lms', startDate: '2099-01-01', lastLiveDate: '2099-12-31' },
      'MOD-4': { source: 'old_lms', startDate: '2000-01-01', lastLiveDate: '2000-12-31' },
      'MOD-5': { source: 'new_lms', startDate: '', lastLiveDate: '2099-12-31' },
      'MOD-6': { source: 'new_lms', startDate: '2000-01-01', lastLiveDate: '' },
    });
    await renderCatalogue();
    expect(screen.getByRole('button', { name: 'Active' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'All modules' })).toHaveAttribute('aria-pressed', 'false');
    // The requested visual refresh replaces the purple source badge with blue neon.
    expect(cardFor('Data Foundations').getByText('New LMS')).toHaveClass(catalogueStyles.newLms);
    expect(cardFor('Network Basics').getByText('Old LMS')).toHaveClass('bg-blue-50', 'text-blue-800');
    expect(cardFor('Data Foundations').getByText('Active', { exact: true })).toHaveClass(catalogueStyles.active);
    expect(screen.getByRole('button', { name: 'Active' })).toHaveTextContent('2');
    expect(screen.getByRole('button', { name: 'All modules' })).toHaveTextContent('6');
    for (const name of ['Future teaching', 'Finished teaching', 'Missing start', 'Resources only']) expect(screen.queryByRole('heading', { name })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'All modules' }));
    expect(screen.getByRole('button', { name: 'Active' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'All modules' })).toHaveAttribute('aria-pressed', 'true');
    for (const name of ['Future teaching', 'Finished teaching', 'Missing start', 'Resources only']) expect(screen.getByRole('heading', { name })).toBeInTheDocument();
    expect(cardFor('Resources only').queryByText('Active', { exact: true })).not.toBeInTheDocument();
    // Selecting the same view again does not toggle back or request data.
    await user.click(screen.getByRole('button', { name: 'All modules' }));
    expect(screen.getByRole('heading', { name: 'Resources only' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Active' }));
    expect(screen.queryByRole('heading', { name: 'Resources only' })).not.toBeInTheDocument();
    expect(cardFor('Network Basics').getByText('Old LMS')).toBeInTheDocument();
    expect(fetchModuleCatalogueActivity).toHaveBeenCalledTimes(1);
    await chooseOption(user, 'Programme', 'Data Analyst');
    expect(screen.getByRole('button', { name: 'Active' })).toHaveTextContent('1');
    expect(screen.getByRole('button', { name: 'All modules' })).toHaveTextContent('5');
    expect(fetchModuleCatalogueActivity).toHaveBeenCalledTimes(1);
  });

  it('reports an unavailable activity check and keeps All modules and retry usable', async () => {
    const user = userEvent.setup();
    vi.mocked(fetchModuleCatalogueActivity).mockRejectedValue(new Error('Synthetic unavailable'));
    await renderCatalogue('', '');
    await screen.findByText('Module activity could not be verified. Try again or view all modules.');
    expect(screen.queryByRole('heading', { name: 'Data Foundations' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'All modules' }));
    expect(screen.getByRole('heading', { name: 'Data Foundations' })).toBeInTheDocument();
    vi.mocked(fetchModuleCatalogueActivity).mockResolvedValue({ 'MOD-1': { source: 'new_lms', startDate: '2000-01-01', lastLiveDate: '2099-12-31' } });
    await user.click(screen.getByRole('button', { name: 'Retry activity check' }));
    await waitFor(() => expect(screen.queryByText('Module activity could not be verified. Try again or view all modules.')).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Active' }));
    expect(screen.getByRole('heading', { name: 'Data Foundations' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Network Basics' })).not.toBeInTheDocument();
  });

  it('shows every module count, including zero, before opening any learner list and keeps it across filters', async () => {
    const user = userEvent.setup();
    await renderCatalogue();
    expect(await cardFor('Data Foundations').findByRole('button', { name: 'Data Foundations: 3 learners' })).toHaveTextContent('3');
    expect(cardFor('Data Foundations').queryByRole('button', { name: /active learners|withdrawn learners|on break learners/ })).not.toBeInTheDocument();
    expect(await cardFor('Network Basics').findByRole('button', { name: 'Network Basics: 0 learners' })).toHaveTextContent('0');
    await chooseOption(user, 'Programme', 'Data Analyst');
    expect(screen.queryByText('Network Basics')).not.toBeInTheDocument();
    await chooseOption(user, 'Programme', 'All programmes');
    expect(cardFor('Data Foundations').getByRole('button', { name: 'Data Foundations: 3 learners' })).toBeInTheDocument();
    expect(cardFor('Network Basics').getByRole('button', { name: 'Network Basics: 0 learners' })).toBeInTheDocument();
    expect(fetchLearnerAssignments).not.toHaveBeenCalled();
    expect(fetchCurriculumScopeLearnerKsbImpact).not.toHaveBeenCalled();
    expect(fetchAssignedLearners).not.toHaveBeenCalled();
  });

  it('updates a mounted card from a fresh module summary without loading learner details', async () => {
    const view = await renderCatalogue();
    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, assignments: 7 } : module);
    const { default: ModuleBuilder } = await import('../page');
    view.rerender(<MemoryRouter initialEntries={['/curriculum/module-builder']}><ModuleBuilder /></MemoryRouter>);
    await waitFor(() => expect(cardFor('Data Foundations').getByRole('button', { name: 'Data Foundations: 7 learners' })).toHaveTextContent('7'));
    expect(cardFor('Network Basics').getByRole('button', { name: 'Network Basics: 0 learners' })).toBeInTheDocument();
    expect(fetchLearnerAssignments).not.toHaveBeenCalled();
    expect(fetchAssignedLearners).not.toHaveBeenCalled();
  });

  it('keeps counts visible while management details load or fail and prevents duplicate management requests', async () => {
    let reject!: (reason: Error) => void;
    fetchLearnerAssignments.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail; }));
    const user = userEvent.setup();
    await renderCatalogue();
    const count = await cardFor('Data Foundations').findByRole('button', { name: 'Data Foundations: 3 learners' });
    await user.click(count);
    const button = count;
    await user.click(button);
    expect(button).toBeDisabled();
    expect(count).toHaveTextContent('3');
    await user.click(button);
    expect(fetchLearnerAssignments).toHaveBeenCalledTimes(1);
    await act(async () => reject(new Error('Learner details unavailable')));
    expect(await screen.findByText('Learner details unavailable')).toBeVisible();
    expect(count).toHaveTextContent('3');
    expect(cardFor('Network Basics').getByRole('button', { name: 'Network Basics: 0 learners' })).toBeInTheDocument();
  });

  it('opens the assignment drawer when the module has no assigned learners', async () => {
    modules[0].assignments = 0;
    await renderCatalogue();
    await userEvent.click(await cardFor('Data Foundations').findByRole('button', { name: /Data Foundations: \d+ learners/ }));

    expect(await screen.findByRole('note')).toHaveTextContent('this module only');
    expect(screen.getByRole('note')).toHaveTextContent('Their programme, cohort and other module assignments stay as they are.');
    expect(fetchLearnerAssignments).toHaveBeenCalledWith(expect.objectContaining({ scope: 'module', id: 'MOD-1' }), expect.any(AbortSignal));
    expect(fetchCurriculumScopeLearnerKsbImpact).not.toHaveBeenCalled();
  });

  it('opens assigned learner progress when the module already has learners', async () => {
    modules[0].assignments = 1;
    vi.mocked(fetchAssignedLearners).mockResolvedValueOnce({ scope: 'module', id: 'MOD-1', status: 'all', total: 1, filteredTotal: 1, page: 1, pageSize: 25,
      learners: [{ id: 'learner-1', name: 'A Learner', email: 'learner@example.com', status: 'active' }] });
    fetchLearnerAssignments.mockResolvedValueOnce({
      target: { scope: 'module', id: 'MOD-1', name: 'Data Foundations', moduleCount: 1, programmeName: 'Data Analyst' },
      learners: [{ id: 'learner-1', name: 'A Learner', email: 'learner@example.com', programme: 'Data Analyst', company: '', cohort: 'Sept 2026', group: 'Group A', programmeStatus: 'active', learnerType: 'apprentice', assigned: true, moduleCount: 1 }],
      totals: { learnerCount: 1, assignedCount: 1 },
    });
    await renderCatalogue();
    await userEvent.click(await cardFor('Data Foundations').findByRole('button', { name: 'Data Foundations: 1 learners' }));

    expect(await screen.findByRole('dialog', { name: 'Data Foundations learner progress' })).toBeInTheDocument();
    expect(screen.queryByText('Plan to date')).not.toBeInTheDocument();
    expect(fetchAssignedLearners).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Learner status')).toHaveValue('all');
    expect(cardFor('Data Foundations').getByRole('button', { name: 'Data Foundations: 1 learners' })).toBeInTheDocument();
    expect(screen.getByText('A Learner')).toBeInTheDocument();
    expect(screen.getByText('KSB weights achieved')).toBeInTheDocument();
    expect(fetchCurriculumScopeLearnerKsbImpact).toHaveBeenCalledWith('module', 'MOD-1', { learnerStatus: 'all', moduleProgress: true, view: 'summary' });

    await userEvent.click(screen.getByRole('button', { name: 'Assign more learners' }));
    expect(await screen.findByRole('note')).toHaveTextContent('this module only');
  });

  it('keeps the last selected module when an earlier assignment read arrives late', async () => {
    let finishFirst!: (directory: unknown) => void;
    const assigned = [{ id: 'learner-2', name: 'Network learner', email: 'network@example.invalid',
      programme: 'Network Engineer', company: '', cohort: '', group: '', programmeStatus: 'active',
      learnerType: 'apprentice', assigned: true, moduleCount: 1 }];
    fetchLearnerAssignments.mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve; }))
      .mockResolvedValueOnce({ learners: assigned });
    await renderCatalogue();
    await userEvent.click(await cardFor('Data Foundations').findByRole('button', { name: 'Data Foundations: 3 learners' }));
    await userEvent.click(await cardFor('Network Basics').findByRole('button', { name: 'Network Basics: 0 learners' }));
    expect(await screen.findByRole('dialog', { name: 'Network Basics learner progress' })).toHaveTextContent('Network learner');
    await act(async () => finishFirst({ learners: assigned }));
    expect(screen.getByRole('dialog', { name: 'Network Basics learner progress' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Data Foundations learner progress' })).not.toBeInTheDocument();
    // Both cards can start their compact progress request, but only the last
    // click is allowed to render a dialog.
    expect(fetchCurriculumScopeLearnerKsbImpact).toHaveBeenCalledTimes(2);
    expect(fetchCurriculumScopeLearnerKsbImpact).toHaveBeenCalledWith('module', 'MOD-2', { learnerStatus: 'all', moduleProgress: true, view: 'summary' });
  });

  it('shows each module with the delivery it runs in', async () => {
    await renderCatalogue();

    const delivery = deliveryRowFor('Data Foundations', 'Sept 2026 / Group A');
    expect(delivery.getByText('02 Sept 2026 – 07 Oct 2026')).toBeInTheDocument();
    expect(delivery.getByText('Teams')).toBeInTheDocument();
    expect(delivery.getByText('Not created')).toBeInTheDocument();
    // The card states the authored weeks; the delivery states its session count
    // only when it disagrees with the module's. Here they agree, so the delivery
    // stays quiet rather than repeating the same fact.
    expect(delivery.queryByText('6 sessions')).not.toBeInTheDocument();
    // The compact tiles separate values from units while retaining their full accessible labels.
    expect(cardFor('Data Foundations').getByRole('group', { name: '6 weeks' })).toBeInTheDocument();
    expect(cardFor('Data Foundations').getByRole('group', { name: '3 components' })).toBeInTheDocument();
    expect(cardFor('Data Foundations').getByRole('group', { name: '7h 30m OTJH' })).toBeInTheDocument();
    expect(cardFor('Data Foundations').getByRole('button', { name: 'Review module KSBs' })).toBeInTheDocument();
  });

  it('opens module KSB review as a body-level dialog', async () => {
    await renderCatalogue();
    await userEvent.click(cardFor('Data Foundations').getByRole('button', { name: 'Review module KSBs' }));

    const dialog = await screen.findByRole('dialog', { name: 'Data Foundations' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog.parentElement).toBe(document.body);
    expect(within(dialog).getByText('KSB Coverage')).toBeInTheDocument();
  });

  // A reader who spots the wrong cohort or group here wants to correct it, and
  // both are edited on their own page. The name is the way there, with the
  // drawer that page already owns opened on arrival.
  it('links the delivery cohort and group to their own workspaces, ready to edit', async () => {
    await renderCatalogue();
    const delivery = deliveryRowFor('Data Foundations', 'Sept 2026 / Group A');

    expect(delivery.getByRole('link', { name: 'Sept 2026' }))
      .toHaveAttribute('href', '/curriculum/cohorts/COHORT-1?edit=1');
    expect(delivery.getByRole('link', { name: 'Group A' }))
      .toHaveAttribute('href', '/curriculum/groups/GROUP-1?groupName=Group+A&edit=1');
  });

  it('shows the corrected group and follows its id after a rename or reassignment', async () => {
    modules = modules.map(module => module.id === 'MOD-1' ? { ...module, groupId: 'GROUP-1', group: '' } : module);
    const view = await renderCatalogue();
    const { default: ModuleBuilder } = await import('../page');
    for (const [groupId, group] of [['GROUP-1', 'G1-W'], ['GROUP-1', 'Renamed'], ['GROUP-NEW', 'G2']]) {
      modules = modules.map(module => module.id === 'MOD-1' ? { ...module, groupId, group } : module);
      view.rerender(<MemoryRouter initialEntries={['/curriculum/module-builder']}><ModuleBuilder /></MemoryRouter>);
      await waitFor(() => expect(cardFor('Data Foundations').getByRole('link', { name: group }))
        .toHaveAttribute('href', `/curriculum/groups/${groupId}?groupName=${group}&edit=1`));
    }
  });

  it('puts the delivery workspace in the named action bar', async () => {
    await renderCatalogue();
    const card = cardFor('Data Foundations');

    expect(card.getByRole('link', { name: /Open delivery/ }))
      .toHaveAttribute('href', '/curriculum/modules/MOD-1');
    expect(card.getByRole('button', { name: /Review module KSBs/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Edit components/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Edit module/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Duplicate module/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Archive module/ })).toBeInTheDocument();
  });

  it('opens a newly added component in its editor immediately', async () => {
    const user = userEvent.setup();
    await renderCatalogue();

    await user.click(cardFor('Data Foundations').getByRole('button', { name: /Edit components/ }));
    await screen.findByText('Course structure');
    await user.click(screen.getByRole('button', { name: 'Add component' }));
    await user.click(screen.getByText('PowerPoint', { selector: 'span' }));
    await user.click(screen.getByRole('button', { name: /Add 1 component/ }));

    expect(await screen.findByTitle('Back to week overview')).toBeInTheDocument();
    expect(screen.queryByText('Select a part on the rail to edit it.')).not.toBeInTheDocument();
  });

  it('returns to the module catalogue when the browser goes back from the builder', async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, '', '/curriculum/module-builder');
    const { default: ModuleBuilder } = await import('../page');
    const router = createMemoryRouter([{
      path: '*',
      element: <><ModuleBuilder /><HistoryProbe /></>,
    }], {
      initialEntries: ['/curriculum/delivery', '/curriculum/module-builder'],
      initialIndex: 1,
    });
    render(<RouterProvider router={router} />);

    await screen.findByText('Data Foundations');
    await user.click(cardFor('Data Foundations').getByRole('button', { name: /Edit components/ }));
    await screen.findByText('Course structure');
    expect(screen.getByTestId('history-location')).toHaveTextContent('/curriculum/module-builder');

    await act(async () => { await router.navigate(-1); });
    await waitFor(() => expect(screen.getByTestId('history-location')).toHaveTextContent('/curriculum/module-builder'));
    expect(screen.getByTestId('history-location')).not.toHaveTextContent('/curriculum/delivery');
  });

  it('waits for a component added by the week rail before opening its settings', async () => {
    const user = userEvent.setup();
    await renderCatalogue();

    await user.click(cardFor('Data Foundations').getByRole('button', { name: /Edit components/ }));
    await screen.findByText('Course structure');
    await user.click(screen.getByRole('button', { name: 'Add from rail' }));

    expect(await screen.findByTitle('Back to week overview')).toBeInTheDocument();
    expect(screen.getAllByText('Rail PowerPoint')).not.toHaveLength(0);
  });

  it('shows the programme name from the route while the programme collection is still resolving', async () => {
    window.history.replaceState({}, '', '/curriculum/module-builder?programme=PROG-PENDING&programmeName=Rewan+2');
    const { default: ModuleBuilder } = await import('../page');
    render(
      <MemoryRouter initialEntries={['/curriculum/module-builder?programme=PROG-PENDING&programmeName=Rewan+2']}>
        <ModuleBuilder />
      </MemoryRouter>,
    );

    const programme = await screen.findByRole('combobox', { name: 'Programme' });
    expect(programme).toHaveTextContent('Rewan 2');
    expect(programme).not.toHaveTextContent('PROG-PENDING');
  });

  it('leaves off what the reader cannot act on from the card', async () => {
    await renderCatalogue();

    const card = cardFor('Data Foundations');
    // Status lives in filters and archive flows, not as a repeated catalogue badge.
    expect(card.queryByText('published')).not.toBeInTheDocument();
    expect(cardFor('Network Basics').queryByText('draft')).not.toBeInTheDocument();
    // Staffing is edited in the delivery, and the tutor filter still finds it.
    expect(card.queryByText('Tutor One')).not.toBeInTheDocument();
    expect(card.queryByRole('button', { name: /Change tutor/ })).not.toBeInTheDocument();
    // The delivery rows below say which deliveries there are; this restated it.
    expect(card.queryByText(/Scoped module - used in/)).not.toBeInTheDocument();
  });

  it('requires programme then cohort before a group can narrow the catalogue', async () => {
    const user = userEvent.setup();
    await renderCatalogue();
    expect(screen.getByText('Network Basics')).toBeInTheDocument();

    expect(screen.getByLabelText('Cohort')).toBeDisabled();
    expect(screen.getByLabelText('Group')).toBeDisabled();
    expect(within(screen.getByLabelText('Cohort')).getByText('Choose programme first')).toBeInTheDocument();
    expect(within(screen.getByLabelText('Group')).getByText('Choose cohort first')).toBeInTheDocument();

    await chooseOption(user, 'Programme', 'Data Analyst');
    expect(screen.getByLabelText('Cohort')).toBeEnabled();
    expect(screen.getByLabelText('Group')).toBeDisabled();

    await chooseOption(user, 'Cohort', 'Sept 2026');
    expect(screen.getByLabelText('Group')).toBeEnabled();
    await chooseOption(user, 'Group', 'Group A');

    expect(screen.getByText('Data Foundations')).toBeInTheDocument();
    expect(screen.queryByText('Network Basics')).not.toBeInTheDocument();
  });

  it('offers only the cohorts and groups the selected programme actually delivers', async () => {
    const user = userEvent.setup();
    await renderCatalogue();

    await chooseOption(user, 'Programme', 'Data Analyst');
    await chooseOption(user, 'Cohort', 'Sept 2026');

    await user.click(screen.getByLabelText('Group'));
    const groupOptions = await screen.findAllByRole('option');
    expect(groupOptions.map(option => option.textContent)).toEqual(['All groups', 'Group A']);
  });

  it('keeps programme, cohort and group context when the group starts its first module', async () => {
    await renderCatalogue('?programme=PROG-DATA&cohort=COHORT-1&group=GROUP-1&create=1');

    expect(await screen.findByTestId('module-form-defaults')).toHaveTextContent('PROG-DATA|COHORT-1|GROUP-1');
    expect(screen.getByRole('combobox', { name: 'Programme' })).toHaveTextContent('Data Analyst');
    expect(screen.getByRole('combobox', { name: 'Cohort' })).toHaveTextContent('Sept 2026');
    expect(screen.getByRole('combobox', { name: 'Group' })).toHaveTextContent('Group A');
  });

  it('opens components with the programme name, programme KSB source and one week per session', async () => {
    const user = userEvent.setup();
    await renderCatalogue();

    await user.click(cardFor('Data Foundations').getByRole('button', { name: /Edit components/i }));

    expect(await screen.findByRole('button', { name: /Back to modules/i })).toBeInTheDocument();
    const [programmeSelect] = screen.getAllByRole('combobox');
    expect(within(programmeSelect).getByText('Data Analyst')).toBeInTheDocument();
    // The KSB source is the programme's, shown and not chosen per module.
    expect(screen.queryByRole('combobox', { name: 'KSB source' })).not.toBeInTheDocument();
    expect(await screen.findByTitle('Skills standard: ST0118 - Data analyst')).toBeInTheDocument();
    expect(screen.getByText('Week 6')).toBeInTheDocument();
  });

});
