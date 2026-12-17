import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CoachMeetingArtifactsPanel } from './CoachMeetingArtifactsPanel';
import { MigratedSummaryActions } from './MigratedSummaryActions';
import { fetchMigratedReviewIntelligence, generateMigratedTeamsSummary, uploadMigratedSummaryTranscript } from '@/api/reviewInstances';
import type { CoachMeetingSummaryPayload } from './calendarEvents';

vi.mock('@/api/reviewInstances', () => ({
  fetchMigratedReviewIntelligence: vi.fn(), generateMigratedTeamsSummary: vi.fn(), uploadMigratedSummaryTranscript: vi.fn(),
}));

const summary: CoachMeetingSummaryPayload = {
  title: 'Synthetic review', overview: 'Progress and evidence discussed.',
  keyPoints: ['Transcript: Learner describes progress; coach asks for evidence.'],
  strengths: ['Coach confirms clear explanation.'], developmentAreas: ['Evidence needs clearer links.'],
  agreedTargets: ['Demonstrate the skill with two examples.'],
  notAgreed: ['Learner declined a Friday deadline.'],
  previousTargets: ['Not done: compare examples; carried forward.'],
  actions: [{ title: 'Consider a comparison', status: 'Proposed', owner: 'Not agreed', dueDate: 'Not agreed' }],
  nextSteps: ['Confirm: Agree a deadline.'], support: [],
};

describe('review summary sections', () => {
  it('reads newly saved Teams evidence without sending a Check Session request', async () => {
    const fetchArtifacts = vi.fn().mockResolvedValueOnce({ artifacts: [] }).mockResolvedValue({
      artifacts: [{ id: 'transcript', graph_artifact_id: 'transcript', artifact_type: 'transcript' }],
    });
    const event = { id: 'synthetic', eventKey: 'synthetic', source: 'mcr' };
    const { rerender } = render(<CoachMeetingArtifactsPanel event={event} fetchArtifacts={fetchArtifacts}
      showAttendance={false} showMeetingSummary={false} hasTeamsMeeting />);
    await screen.findByText(/No meeting recording has been returned/);
    rerender(<CoachMeetingArtifactsPanel event={event} fetchArtifacts={fetchArtifacts}
      showAttendance={false} showMeetingSummary={false} hasTeamsMeeting savedEvidenceVersion="new-evidence" />);
    await screen.findByText('Transcript');
    expect(fetchArtifacts).toHaveBeenCalledTimes(2);
    expect(fetchArtifacts.mock.calls.every(([, , options]) => options.refresh === false)).toBe(true);
  });

  it('the PR form generates directly from its linked meeting without requiring a local booking or a picker', async () => {
    const result = { artifacts: [], summaryBinding: { fieldKey: 'summary', generationStatus: 'ready' as const } };
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue(result);
    const onResult = vi.fn();
    render(<MigratedSummaryActions instanceId="imported-review:synthetic" binding={{ fieldKey: 'summary' }} editable
      automaticTeamsSource teamsAvailable={false} answerVersion="v1" reviewRevision={2} busy={false}
      reviewAnswers={{ action: 'Current draft' }} onResult={onResult} onBusyChange={vi.fn()}
      onGenerationBusyChange={vi.fn()} onApplySuggestion={vi.fn()} />);
    expect(generateMigratedTeamsSummary).not.toHaveBeenCalled();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
    await waitFor(() => expect(onResult).toHaveBeenCalledWith(result));
    expect(generateMigratedTeamsSummary).toHaveBeenCalledWith('imported-review:synthetic', 'v1', 2, { action: 'Current draft' });
  });

  it('displays proposed status and retains all new sections through coach editing and saving', async () => {
    const fetchArtifacts = vi.fn().mockResolvedValue({ artifacts: [], meetingSummary: { summary, status: 'ready' } });
    const saveSummary = vi.fn().mockResolvedValue({ meetingSummary: { summary, status: 'edited' } });
    render(<CoachMeetingArtifactsPanel event={{ id: 'synthetic', eventKey: 'synthetic', source: 'mcr' }}
      fetchArtifacts={fetchArtifacts} saveSummary={saveSummary} showAttendance={false} canEditSummary hasTeamsMeeting />);
    expect(await screen.findByText('Coach confirms clear explanation.')).toBeInTheDocument();
    expect(screen.getByText('Not done: compare examples; carried forward.')).toBeInTheDocument();
    expect(screen.getByText('Evidence needs clearer links.')).toBeInTheDocument();
    expect(screen.getByText('Learner declined a Friday deadline.')).toBeInTheDocument();
    expect(screen.getByText('Proposed: Consider a comparison')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save recap' }));
    await waitFor(() => expect(saveSummary).toHaveBeenCalledWith('synthetic', summary));
  });

  it('passes current unsaved answers for Teams generation and transcript upload', async () => {
    const answers = { progress: 'Current answer', cleared: null };
    const result = { artifacts: [], summaryBinding: { fieldKey: 'summary', generationStatus: 'ready' as const } };
    vi.mocked(fetchMigratedReviewIntelligence).mockResolvedValue(result);
    vi.mocked(uploadMigratedSummaryTranscript).mockResolvedValue(result);
    render(<MigratedSummaryActions instanceId="synthetic" binding={{ fieldKey: 'summary' }} editable
      teamsAvailable busy={false} reviewAnswers={answers} onResult={vi.fn()} onBusyChange={vi.fn()}
      onGenerationBusyChange={vi.fn()} onApplySuggestion={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
    await waitFor(() => expect(fetchMigratedReviewIntelligence).toHaveBeenCalledWith('synthetic', undefined,
      { refresh: true, generateSummary: true, reviewAnswers: answers }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Upload Transcript' })).toBeEnabled());
    const file = new File(['WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nExample'], 'synthetic.vtt', { type: 'text/vtt' });
    fireEvent.change(screen.getByLabelText('Select migrated review transcript'), { target: { files: [file] } });
    await waitFor(() => expect(uploadMigratedSummaryTranscript).toHaveBeenCalledWith('synthetic', file, answers));
  });

  it('keeps legacy summaries without extra sections intact on save', async () => {
    const legacy = { title: 'Historical recap', overview: 'Saved overview', keyPoints: [], actions: [], nextSteps: [], support: [] };
    const fetchArtifacts = vi.fn().mockResolvedValue({ artifacts: [], meetingSummary: { summary: legacy, status: 'ready' } });
    const saveSummary = vi.fn().mockResolvedValue({ meetingSummary: { summary: legacy, status: 'edited' } });
    render(<CoachMeetingArtifactsPanel event={{ id: 'legacy', eventKey: 'legacy', source: 'progress-review' }}
      fetchArtifacts={fetchArtifacts} saveSummary={saveSummary} showAttendance={false} canEditSummary hasTeamsMeeting />);
    await screen.findByText('Historical recap');
    expect(screen.queryByText('Strengths')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save recap' }));
    await waitFor(() => expect(saveSummary).toHaveBeenCalledWith('legacy', legacy));
  });
});
