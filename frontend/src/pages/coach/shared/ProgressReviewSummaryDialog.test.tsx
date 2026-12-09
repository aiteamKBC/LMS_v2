import { StrictMode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchReviewInstanceForm, fetchMigratedReviewIntelligence, saveProgressReviewSummary, uploadMigratedSummaryTranscript, generateMigratedTeamsSummary, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { ProgressReviewSummaryDialog } from './ProgressReviewSummaryDialog';

vi.mock('@/api/reviewInstances', () => ({ fetchReviewInstanceForm: vi.fn(), fetchMigratedReviewIntelligence: vi.fn(),
  saveProgressReviewSummary: vi.fn(), uploadMigratedSummaryTranscript: vi.fn(), generateMigratedTeamsSummary: vi.fn() }));

function fixture(allSigned = true): ReviewInstanceFormDefinition {
  return { migratedForm: true, readOnly: true, answerVersion: 'v1', reviewRevision: 0,
    instance: { id: 'imported-review:synthetic', status: 'awaiting-signature' },
    template: { reviewTypeCode: 'aptem_progress_review' },
    progressReviewCompletion: { enabled: true, summaryFieldId: 'summary', stage: 'awaiting-summary',
      signatureNotice: 'Your signature confirms the answers. The coach may add the Meeting Summary afterwards without asking you to sign again.' },
    sections: [{ id: 'summary', fields: [{ id: 'summary', answer: '', configuration: {} }] }],
    summaryBinding: { fieldKey: 'summary' }, booking: { syncState: 'synced' },
    signatures: { advisor: { required: true, signed: true }, employer: { required: true, signed: allSigned },
      participant: { required: true, signed: allSigned } },
  } as unknown as ReviewInstanceFormDefinition;
}

const originalShowModal = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
const originalClose = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'close');
beforeEach(() => {
  vi.resetAllMocks();
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.open = false; } });
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(fixture());
});
afterEach(() => {
  cleanup();
  for (const [name, descriptor] of [['showModal', originalShowModal], ['close', originalClose]] as const) {
    if (descriptor) Object.defineProperty(HTMLDialogElement.prototype, name, descriptor);
    else Reflect.deleteProperty(HTMLDialogElement.prototype, name);
  }
});

function open() {
  const onSaved = vi.fn(), onClose = vi.fn();
  render(<StrictMode><ProgressReviewSummaryDialog instanceId="imported-review:synthetic" onSaved={onSaved} onClose={onClose} /></StrictMode>);
  return { onSaved, onClose };
}

describe('Progress Review summary after signing', () => {
  it('uses the linked Quality transcript with one Generate from Teams click and waits for explicit save', async () => {
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...fixture(), booking: undefined });
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2', summaryBinding: {
      fieldKey: 'summary', suggestionText: 'Summary from saved Quality transcript', generationStatus: 'ready', suggestionSource: 'quality_transcript' } });
    open();
    expect(await screen.findByRole('button', { name: 'Generate from Teams' })).toBeEnabled();
    expect(generateMigratedTeamsSummary).not.toHaveBeenCalled();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Generate from Quality' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Summary from saved Quality transcript'));
    expect(generateMigratedTeamsSummary).toHaveBeenCalledExactlyOnceWith('imported-review:synthetic', 'v1', 0, undefined);
    expect(fetchMigratedReviewIntelligence).not.toHaveBeenCalled();
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save & complete review' }));
    await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenCalledWith('imported-review:synthetic', 'Summary from saved Quality transcript', 'v2', 0));
  });

  it('preserves coach edits and reports a missing linked transcript without saving', async () => {
    vi.mocked(generateMigratedTeamsSummary).mockRejectedValue(new Error('No saved transcript is available.'));
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Coach draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No saved transcript');
    expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Coach draft');
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
  });

  it.each(['scheduled', 'in-progress'])('can generate and save a summary draft while %s without completing', async status => {
    const data = fixture();
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...data, readOnly: false, instance: { ...data.instance, status },
      progressReviewCompletion: { ...data.progressReviewCompletion!, stage: 'preparing' } });
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2', summaryBinding: {
      fieldKey: 'summary', suggestionText: 'Draft summary', generationStatus: 'ready' } });
    open();
    for (const name of ['Generate from Teams', 'Upload Transcript', 'Paste Transcript']) {
      expect(await screen.findByRole('button', { name })).toBeEnabled();
    }
    expect(screen.queryByRole('button', { name: 'Save & complete review' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Generate from Teams' }));
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Draft summary'));
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save Meeting Summary' }));
    await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenCalledWith('imported-review:synthetic', 'Draft summary', 'v2', 0));
  });

  it('keeps upload and manual entry available without a synced Teams meeting', async () => {
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...fixture(), booking: undefined });
    vi.mocked(uploadMigratedSummaryTranscript).mockResolvedValue({ artifacts: [], summaryBinding: {
      fieldKey: 'summary', suggestionText: 'Uploaded transcript summary', generationStatus: 'ready' } });
    open();
    expect(await screen.findByRole('button', { name: 'Generate from Teams' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Upload Transcript' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Paste Transcript' })).toBeEnabled();
    expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toBeEnabled();
    const file = new File(['Learner: I will send the evidence.'], 'review.txt', { type: 'text/plain' });
    fireEvent.change(screen.getByLabelText('Select migrated review transcript'), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Uploaded transcript summary'));
    expect(uploadMigratedSummaryTranscript).toHaveBeenCalledWith('imported-review:synthetic', file, undefined);
    expect(fetchMigratedReviewIntelligence).not.toHaveBeenCalled();
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
  });

  it('loads once under StrictMode and saves only the summary with its version', async () => {
    const completed = { ...fixture(), instance: { ...fixture().instance, status: 'completed' } };
    vi.mocked(saveProgressReviewSummary).mockResolvedValue(completed);
    const callbacks = open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Final reviewed summary' } });
    expect(fetchReviewInstanceForm).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/without asking you to sign again/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save & complete review' }));
    await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenCalledWith('imported-review:synthetic', 'Final reviewed summary', 'v1', 0));
    expect(callbacks.onSaved).toHaveBeenCalledWith(completed);
    expect(callbacks.onClose).toHaveBeenCalledOnce();
  });

  it('does not promise completion while signatures are missing', async () => {
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue(fixture(false));
    open();
    expect(await screen.findByRole('button', { name: 'Save Meeting Summary' })).toBeDisabled();
    expect(screen.getByText(/completes automatically after all required signatures/)).toBeInTheDocument();
  });

  it('generates from Teams without saving or completing until the coach saves', async () => {
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2',
      summaryBinding: { fieldKey: 'summary', suggestionText: 'AI draft', generationStatus: 'ready' } });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Generate from Teams' }));
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('AI draft'));
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save & complete review' }));
    await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenCalledWith('imported-review:synthetic', 'AI draft', 'v2', 0));
  });

  it('supports pasted transcripts and preserves an edited summary during generation', async () => {
    vi.mocked(uploadMigratedSummaryTranscript).mockResolvedValue({ artifacts: [], answerVersion: 'v2', summaryBinding: {
      fieldKey: 'summary', suggestionText: 'Generated suggestion', replacementAvailable: true, generationStatus: 'ready' } });
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Coach edits' } });
    fireEvent.click(screen.getByRole('button', { name: 'Paste Transcript' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Transcript text' }), { target: { value: 'Learner: I will upload evidence.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Generate from pasted transcript' }));
    await waitFor(() => expect(uploadMigratedSummaryTranscript).toHaveBeenCalledOnce());
    expect(vi.mocked(uploadMigratedSummaryTranscript).mock.calls[0][1].name).toBe('manual-transcript.txt');
    expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Coach edits');
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
  });

  it('retains text on conflict and explicitly refreshes the version before retry', async () => {
    vi.mocked(saveProgressReviewSummary).mockRejectedValueOnce(new Error('This review changed.'));
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Unsaved text' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save & complete review' }));
    await screen.findByRole('alert');
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...fixture(), answerVersion: 'v3' });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh review (keep my text)' }));
    await waitFor(() => expect(fetchReviewInstanceForm).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Unsaved text');
    fireEvent.click(screen.getByRole('button', { name: 'Save & complete review' }));
    await waitFor(() => expect(saveProgressReviewSummary).toHaveBeenLastCalledWith('imported-review:synthetic', 'Unsaved text', 'v3', 0));
  });

  it('protects an unsaved summary when closing the popup', async () => {
    const callbacks = open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Meeting Summary' }), { target: { value: 'Unsaved text' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close Meeting Summary' }));
    expect(callbacks.onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('Unsaved text');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(callbacks.onClose).toHaveBeenCalledOnce();
  });

  it.each(['completed', 'historical', 'monthly', 'preview'])('keeps %s reviews read only', async kind => {
    const data = fixture();
    vi.mocked(fetchReviewInstanceForm).mockResolvedValue({ ...data,
      instance: { ...data.instance, status: kind === 'completed' ? 'completed' : data.instance.status },
      template: { ...data.template, reviewTypeCode: kind === 'monthly' ? 'aptem_mcm' : data.template.reviewTypeCode },
      previewOnly: kind === 'preview',
      progressReviewCompletion: kind === 'historical' || kind === 'monthly' ? null : data.progressReviewCompletion });
    open();
    expect(await screen.findByRole('textbox', { name: 'Meeting Summary' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Generate from Teams' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save & complete review' })).not.toBeInTheDocument();
  });

  it('protects pasted transcript text before generation', async () => {
    const callbacks = open();
    fireEvent.click(await screen.findByRole('button', { name: 'Paste Transcript' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Transcript text' }), { target: { value: 'Unsaved transcript' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close Meeting Summary' }));
    expect(callbacks.onClose).not.toHaveBeenCalled();
    expect(screen.getByText('Discard your unsaved summary or transcript?')).toBeInTheDocument();
  });

  it('does not insert an old AI suggestion when generation fails', async () => {
    vi.mocked(generateMigratedTeamsSummary).mockResolvedValue({ artifacts: [], answerVersion: 'v2',
      summaryBinding: { fieldKey: 'summary', suggestionText: 'Old AI text', generationStatus: 'failed' } });
    open();
    fireEvent.click(await screen.findByRole('button', { name: 'Generate from Teams' }));
    await screen.findByRole('alert');
    expect(screen.getByRole('textbox', { name: 'Meeting Summary' })).toHaveValue('');
    expect(saveProgressReviewSummary).not.toHaveBeenCalled();
  });
});
