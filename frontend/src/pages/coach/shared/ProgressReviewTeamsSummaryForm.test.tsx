import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { fetchReviewInstanceForm, generateMigratedTeamsSummary, saveReviewInstanceAnswers,
  type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { ReviewInstanceModal } from './ReviewInstanceModal';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(),
  fetchReviewInstanceForm: vi.fn(), generateMigratedTeamsSummary: vi.fn(), saveReviewInstanceAnswers: vi.fn(),
  fetchMigratedReviewIntelligence: vi.fn().mockResolvedValue({ artifacts: [] }),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('./calendarEvents', async original => ({
  ...await original<typeof import('./calendarEvents')>(), fetchCoachCalendarEvents: vi.fn().mockResolvedValue({ events: [] }),
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('the form generates from its own linked meeting in one click, without a booking picker or automatic save', async () => {
  const definition: ReviewInstanceFormDefinition = {
    source: 'aptem', migratedForm: true, readOnly: false, answerVersion: 'v1', reviewRevision: 0,
    instance: { id: 'imported-review:synthetic', reviewTemplateId: 'pr', learnerId: 1, programmeId: 'p',
      occurrenceNumber: 1, status: 'in-progress', targetDate: '2026-12-08', startedAt: null, completedAt: null },
    template: { id: 'pr', name: 'Progress Review', reviewTypeCode: 'aptem_progress_review',
      signatures: { advisor: false, participant: false, employer: false, referrer: false },
      visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
      recurrence: { interval: 3, unit: 'months' }, notifications: {}, allowEditingPriorDays: 0 },
    sections: [{ id: 'summary-section', title: 'Meeting Summary', estimatedMinutes: 5, displayOrder: 1, enabled: true, fields: [
      { id: 'summary', title: 'Meeting Summary', fieldType: 'text_multiline', required: false,
        displayOrder: 1, configuration: { semanticKey: 'meeting_summary' } },
    ] }],
    summaryBinding: { fieldKey: 'summary' },
    signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
      employer: { required: false, signed: false }, referrer: { required: false, signed: false } }, manualOverride: null,
  };
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(definition);
  vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2',
    reviewAnswers: { summary: 'Saved source summary' }, summaryBinding: { fieldKey: 'summary',
      answer: 'Saved source summary', suggestionText: 'Saved source summary', generationStatus: 'ready', status: 'populated' } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal
    instanceId={definition.instance.id} onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);
  const button = await screen.findByRole('button', { name: 'Generate from Teams' });
  expect(button).toBeEnabled();
  expect(generateMigratedTeamsSummary).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Generate from Quality' })).not.toBeInTheDocument();
  fireEvent.click(button);
  await waitFor(() => expect(generateMigratedTeamsSummary).toHaveBeenCalledOnce());
  expect(vi.mocked(generateMigratedTeamsSummary).mock.calls[0].slice(0, 3)).toEqual([definition.instance.id, 'v1', 0]);
  await waitFor(() => expect(screen.getByRole('textbox', { name: /Meeting Summary/ })).toHaveValue('Saved source summary'));
  expect(saveReviewInstanceAnswers).not.toHaveBeenCalled();
});
