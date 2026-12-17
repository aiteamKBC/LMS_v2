/** Actual read-only Dev API snapshots; canonical frontend calculations unchanged. */
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it, vi } from 'vitest';
import { monthlySubmissionAnswer } from '../src/features/studio/ai/intelligence';
import { fetchMonthlySubmission, fetchMonthlySubmissionDates } from '../src/api/monthlySubmission';
import { readStatuses } from '../src/features/studio/assignments/useStudioAssignmentPlan';
import { groupMonthlyAssignments, statusLabels } from '../src/pages/learner/monthly-submission/model';

vi.mock('../src/api/monthlySubmission', () => ({ fetchMonthlySubmission: vi.fn(), fetchMonthlySubmissionDates: vi.fn() }));
vi.mock('../src/features/studio/assignments/useStudioAssignmentPlan', () => ({ readStatuses: vi.fn() }));
const folder = resolve('../docs/frontend-features/studio-ai/final-acceptance');
type Snapshot = { learner: string; kind: string; source: Awaited<ReturnType<typeof fetchMonthlySubmission>>;
  dates: Awaited<ReturnType<typeof fetchMonthlySubmissionDates>>;
  statuses: { activityType: string; activityId: string; status: string; submissionCount?: number }[] };
const snapshots = JSON.parse(readFileSync(resolve(folder, 'submission-snapshots.json'), 'utf8')) as Snapshot[];

it('compares both actual Dev snapshots with the unchanged Monthly Submission selector', async () => {
  expect(snapshots.map(row => row.kind)).toEqual(['commercial', 'apprenticeship']);
  const results = [];
  for (const snapshot of snapshots) {
    const assignments = snapshot.statuses.filter(row => row.activityType === 'assignment');
    const saved = { statuses: Object.fromEntries(assignments.map(row => [row.activityId, row.status])),
      submissionCounts: Object.fromEntries(assignments.filter(row => Number.isInteger(row.submissionCount) && row.submissionCount! >= 0).map(row => [row.activityId, row.submissionCount!])) };
    vi.mocked(fetchMonthlySubmission).mockResolvedValue(snapshot.source);
    vi.mocked(fetchMonthlySubmissionDates).mockResolvedValue(snapshot.dates);
    vi.mocked(readStatuses).mockResolvedValue(saved);
    const groups = groupMonthlyAssignments(snapshot.source, snapshot.dates, null, saved.statuses, saved.submissionCounts);
    expect(groups.length).toBeGreaterThan(0);
    const selected = groups.filter(row => row.month).slice(0, 2);
    expect(selected.length).toBeGreaterThan(0);
    for (const group of selected) {
      const actual = await monthlySubmissionAnswer({ kind: snapshot.kind, id: '990071' }, `My monthly submission ${group.month}`, new AbortController().signal);
      for (const row of group.assignments.slice(0, 8)) {
        expect(actual.text).toContain(`${row.title}: ${statusLabels[row.status] || 'Status unavailable'}`);
        expect(actual.text).toContain(row.awaitingBrief ? 'Awaiting assignment brief.' : row.action + '.');
      }
      expect(actual.metrics.providerRequests).toBe(0);
      results.push({ learner: snapshot.learner, month: group.month, comparedAssignments: Math.min(group.assignments.length, 8),
        status: 'PASS', response: actual.text, canonicalStatuses: group.assignments.slice(0, 8).map(row => row.status) });
    }
  }
  writeFileSync(resolve(folder, 'submission-parity.json'), JSON.stringify({
    mode: 'Actual sanitized Dev responses replayed through unchanged selectors; no mocked calculations; transport replay is not database timing', results,
  }, null, 2));
});
