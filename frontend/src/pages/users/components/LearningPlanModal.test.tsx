import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LearningPlanModal } from './LearningPlanModal';
import type { LearningPlanResponse } from '@/api/learningPlan';

vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }));

beforeEach(() => vi.stubGlobal('AppIcon', () => null));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('learning plan module targets', () => {
  it.each([120, null])('shows the learner target and its complete plan total when imported hours are %s', async hours => {
    const data: LearningPlanResponse = {
      planVersion: "synthetic-v1", freeCourseAssignmentVersion: "synthetic-free-v1",
      learner: { id: '1', name: 'Example learner', programme: 'PCP', programmeId: 'PCP', cohortId: 'C1', groupId: 'G1',
        cohort: 'Example cohort', group: 'Example group', programmeStatus: 'Active', learnerType: 'apprenticeship' },
      plan: [
        { moduleId: 'M1', moduleTitle: 'Imported module', programmeId: 'PCP', programmeName: 'PCP', groupName: 'Example group', hours },
        { moduleId: 'M2', moduleTitle: 'Native module', programmeId: 'PCP', programmeName: 'PCP', groupName: 'Example group', hours: 30 },
      ], preset: [], available: [], programmes: [], saved: true, freeCourses: [],
      totals: { moduleCount: 2, moduleHours: hours == null ? null : 150, meetingCount: 0, meetingHours: 0,
        totalHours: hours == null ? null : 150 },
    };
    vi.stubGlobal('fetch', vi.fn(async input => {
      if (String(input) !== '/learner_api/learning-plan/1/') throw new Error('Unexpected API request');
      return new Response(JSON.stringify(data));
    }));
    render(<LearningPlanModal learnerId="1" learnerName="Example learner" onClose={() => {}} readOnly />);
    const row = (await screen.findByText('Imported module')).closest('tr')!;
    expect(within(row).getByText(hours == null ? 'Unavailable' : '120h')).toBeVisible();
    expect(screen.getAllByText(hours == null ? 'Unavailable' : '150h').length).toBeGreaterThan(1);
    expect(screen.queryByText('160h 24m')).not.toBeInTheDocument();
    if (hours == null) expect(screen.queryByText('0h')).not.toBeInTheDocument();
  });
});
