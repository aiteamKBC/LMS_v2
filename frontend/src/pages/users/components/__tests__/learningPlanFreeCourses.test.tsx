import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPlanModal } from '../LearningPlanModal';
import { fetchLearningPlan, saveFreeCourseAssignments, saveLearningPlan, type LearningPlanResponse } from '@/api/learningPlan';
import { fetchFreeProgrammeModules } from '@/lib/curriculumApi';

vi.mock('@/api/learningPlan', async () => ({
  ...await vi.importActual<typeof import('@/api/learningPlan')>('@/api/learningPlan'),
  fetchLearningPlan: vi.fn(), saveLearningPlan: vi.fn(), saveFreeCourseAssignments: vi.fn(),
}));
vi.mock('@/lib/curriculumApi', () => ({ fetchFreeProgrammeModules: vi.fn(async () => []) }));
vi.mock('@/hooks/useToast', () => ({
  useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));

const ordinary = { moduleId: 'M1', moduleTitle: 'Programme module', hours: 10, groupName: 'Group', programmeId: 'P1', programmeName: 'Programme' };
const standalone = { ...ordinary, moduleId: 'M2', moduleTitle: 'Standalone skills', hours: 6, groupName: '', programmeId: '', programmeName: '', isFreeCourse: true };
function fixture(assigned = true, learnerType: 'commercial' | 'apprenticeship' = 'commercial'): LearningPlanResponse {
  return {
    learner: { id: '7', name: 'Synthetic learner', learnerType, programme: 'Programme', programmeId: 'P1', cohortId: 'Cohort', groupId: 'Group', cohort: 'Cohort', group: 'Group', programmeStatus: 'Delivery' },
    plan: assigned ? [ordinary, standalone] : [ordinary], preset: [ordinary], available: assigned ? [] : [standalone],
    standaloneCourses: [{ freeCourseId: 'FC-1', moduleId: 'M2', courseName: 'Standalone skills' }],
    planVersion: 'plan-v1', freeCourses: [], freeCourseAssignmentVersion: '', saved: true, programmes: [], totals: {
      moduleCount: 1, moduleHours: 10, freeCourseCount: assigned ? 1 : 0,
      freeCourseHours: assigned ? 6 : 0, plannedFreeCourseHours: assigned ? 6 : 0,
      meetingCount: 0, meetingHours: 0, totalHours: 10,
    },
  };
}
const renderPlan = (props = {}) => render(<LearningPlanModal learnerId="7" learnerName="Synthetic learner" onClose={vi.fn()} {...props} />);
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchLearningPlan).mockResolvedValue(fixture());
  vi.mocked(saveLearningPlan).mockResolvedValue(fixture());
});

describe('Learning plan free-course assignments', () => {
  it('shows assigned courses with a separate planned subtotal', async () => {
    renderPlan();
    const section = within(await screen.findByRole('region', { name: 'Assigned free courses' }));
    expect(section.getByText('Standalone skills')).toBeVisible();
    expect(section.getByText('Free Course planned total')).toBeVisible();
    expect(section.getAllByText('6h')).toHaveLength(2);
    expect(screen.getByText((_content, element) => element?.tagName === 'SPAN' && element.textContent === '1 module · 1 free course · 16h total')).toBeVisible();
    expect(section.getByText(/tracked separately from the main programme/)).toBeVisible();
    expect(screen.queryByText('Standalone skills', { selector: 'td' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Extras.*no hours/)).not.toBeInTheDocument();
  });

  it('adds a standalone course through the normal modules payload', async () => {
    vi.mocked(fetchLearningPlan).mockResolvedValue(fixture(false));
    renderPlan();
    const select = await screen.findByLabelText('Free course to add');
    fireEvent.change(select, { target: { value: 'FC-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add free course' }));
    expect(screen.getByText((_content, element) => element?.tagName === 'SPAN' && element.textContent === '1 module · 1 free course · 16h total')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveLearningPlan).toHaveBeenCalledWith('7', ['M1', 'M2'], 'plan-v1'));
  });

  it('offers a canonical course without a module id and saves it by free course id', async () => {
    const data = { ...fixture(false), freeCourseAssignmentVersion: 'free-v1',
      standaloneCourses: [{ freeCourseId: 'FC-1', moduleId: '', courseName: 'Standalone skills' }], available: [] };
    vi.mocked(fetchLearningPlan).mockResolvedValue(data);
    vi.mocked(saveFreeCourseAssignments).mockResolvedValue({
      freeCourses: [{ freeCourseId: 'FC-1', courseName: 'Standalone skills', addedAt: '' }],
      freeCourseAssignmentVersion: 'free-v2',
    });
    renderPlan();
    fireEvent.change(await screen.findByLabelText('Free course to add'), { target: { value: 'FC-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add free course' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveFreeCourseAssignments).toHaveBeenCalledWith('7', ['FC-1'], 'free-v1'));
    expect(saveLearningPlan).not.toHaveBeenCalled();
  });

  it('does not offer an archived course, even when the older catalogue lists it', async () => {
    vi.mocked(fetchFreeProgrammeModules).mockResolvedValueOnce([
      { id: 'W1', courseId: 'FC-OLD', courseName: 'Archived skills' },
    ] as Awaited<ReturnType<typeof fetchFreeProgrammeModules>>);
    vi.mocked(fetchLearningPlan).mockResolvedValue({ ...fixture(false), standaloneCourses: [
      { freeCourseId: 'FC-1', moduleId: '', courseName: 'Standalone skills', archived: false },
      { freeCourseId: 'FC-OLD', moduleId: '', courseName: 'Archived skills', archived: true },
    ] });
    renderPlan();
    expect(await screen.findByRole('option', { name: 'Standalone skills' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Archived skills' })).not.toBeInTheDocument();
  });

  it('keeps the original plan version when a background refresh lands over unsaved edits', async () => {
    const initial = fixture(false);
    const refreshed = { ...fixture(false), planVersion: 'plan-v2' };
    vi.mocked(fetchLearningPlan)
      .mockResolvedValueOnce(initial)
      .mockResolvedValue(refreshed);
    renderPlan();

    fireEvent.change(await screen.findByLabelText('Free course to add'), { target: { value: 'FC-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add free course' }));
    fireEvent.focus(window);
    await waitFor(() => expect(fetchLearningPlan).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveLearningPlan).toHaveBeenCalledWith(
      '7', ['M1', 'M2'], 'plan-v1',
    ));
  });

  it('keeps unsaved module edits visible after a stale-version rejection', async () => {
    vi.mocked(fetchLearningPlan).mockResolvedValue(fixture(false));
    vi.mocked(saveLearningPlan).mockRejectedValueOnce(
      new Error('The training plan changed after it was read.'),
    );
    renderPlan();

    fireEvent.change(await screen.findByLabelText('Free course to add'), { target: { value: 'FC-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add free course' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));

    expect(await screen.findByText('The training plan changed after it was read.')).toBeVisible();
    expect(within(screen.getByRole('region', { name: 'Assigned free courses' })).getByText('Standalone skills')).toBeVisible();
  });

  it('removes the same assignment from the plan and preserves unrelated modules', async () => {
    renderPlan();
    const section = within(await screen.findByRole('region', { name: 'Assigned free courses' }));
    fireEvent.click(section.getByRole('button', { name: 'Remove Standalone skills' }));
    expect(screen.queryByText('Standalone skills', { selector: 'td' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveLearningPlan).toHaveBeenCalledWith('7', ['M1'], 'plan-v1'));
  });

  it('keeps an active learner removal confirmation for standalone courses', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    renderPlan({ hasStarted: true });
    const section = within(await screen.findByRole('region', { name: 'Assigned free courses' }));
    fireEvent.click(section.getByRole('button', { name: 'Remove Standalone skills' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Standalone skills'));
    expect(saveLearningPlan).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it('shows courses in read-only mode without assignment controls', async () => {
    renderPlan({ readOnly: true });
    const section = within(await screen.findByRole('region', { name: 'Assigned free courses' }));
    expect(section.getByText('Standalone skills')).toBeVisible();
    expect(section.queryByRole('button')).not.toBeInTheDocument();
    expect(section.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('preserves a legacy assignment until it also exists in the normal plan', async () => {
    const data = fixture(false);
    data.freeCourses = [{ freeCourseId: 'FC-1', courseName: 'Standalone skills', addedAt: '2026-01-01T00:00:00Z' }];
    vi.mocked(fetchLearningPlan).mockResolvedValue(data);
    renderPlan({ readOnly: true });
    const section = within(await screen.findByRole('region', { name: 'Assigned free courses' }));
    expect(section.getByText('Standalone skills')).toBeVisible();
  });

  it('keeps apprenticeship free courses before Meetings and outside planned hours', async () => {
    const data = fixture(true, 'apprenticeship');
    data.meetings = [{ reviewTemplateId: 'R1', name: 'Review', recurrenceLabel: 'Monthly',
      hoursEach: 2, occurrences: 1, hours: 2, startDate: '', endDate: '' }];
    vi.mocked(fetchLearningPlan).mockResolvedValue(data);
    renderPlan();
    const section = await screen.findByRole('region', { name: 'Assigned free courses' });
    expect(within(section).getByText('Free Course planned total')).toBeVisible();
    expect(within(section).getAllByText('6h')).toHaveLength(2);
    expect(within(section).getByText(/tracked separately from the main programme/)).toBeVisible();
    expect(screen.queryByText('Standalone skills', { selector: 'td' })).not.toBeInTheDocument();
    expect(section.compareDocumentPosition(screen.getByRole('heading', { name: 'Meetings' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText((_content, element) => element?.tagName === 'SPAN' && element.textContent === '1 module · 1 free course · 1 meeting · 12h total')).toBeVisible();
  });

  it('adding an apprenticeship free course saves its assignment without increasing planned hours', async () => {
    vi.mocked(fetchLearningPlan).mockResolvedValue(fixture(false, 'apprenticeship'));
    renderPlan();
    fireEvent.change(await screen.findByLabelText('Free course to add'), { target: { value: 'FC-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add free course' }));
    expect(screen.getByText((_content, element) => element?.tagName === 'SPAN' && element.textContent === '1 module · 1 free course · 10h total')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveLearningPlan).toHaveBeenCalledWith('7', ['M1', 'M2'], 'plan-v1'));
  });

  it('resetting group modules retains independently assigned courses', async () => {
    const data = fixture(true, 'apprenticeship');
    data.plan.push({ ...ordinary, moduleId: 'M3', moduleTitle: 'Extra programme module' });
    vi.mocked(fetchLearningPlan).mockResolvedValue(data);
    renderPlan();
    fireEvent.click(await screen.findByRole('button', { name: 'Reset to group default' }));
    expect(within(screen.getByRole('region', { name: 'Assigned free courses' })).getByText('Standalone skills')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save learning plan' }));
    await waitFor(() => expect(saveLearningPlan).toHaveBeenCalledWith('7', ['M1', 'M2'], 'plan-v1'));
  });

  it('keeps standalone courses out of the core module picker', async () => {
    vi.mocked(fetchLearningPlan).mockResolvedValue(fixture(false, 'apprenticeship'));
    renderPlan();
    fireEvent.click(await screen.findByRole('button', { name: /Add a module/ }));
    expect(screen.queryByRole('button', { name: /Standalone skills/ })).not.toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Standalone skills' })).toBeInTheDocument();
  });
});
