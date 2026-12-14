import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchReviewInstanceForm, saveProgressReviewSummary, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { AppIcon } from '@/components/feature/AppIcon';
import { MigratedSummaryActions } from './MigratedSummaryActions';
import type { CoachMeetingArtifactsResponse } from './calendarEvents';

/** Explicit coach action: fetch this review once, preserve drafts, and save only its summary. */
export function ProgressReviewSummaryDialog({ instanceId, onClose, onSaved }: {
  instanceId: string;
  onClose: () => void;
  onSaved: (definition: ReviewInstanceFormDefinition) => void;
}) {
  const titleId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const running = useRef(false);
  const dirty = useRef(false);
  const transcriptDirty = useRef(false);
  const [definition, setDefinition] = useState<ReviewInstanceFormDefinition | null>(null);
  const [summary, setSummary] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [discard, setDiscard] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const policy = definition?.progressReviewCompletion;
  const pendingSummary = Boolean(policy?.enabled && definition?.instance.status === 'awaiting-signature');
  const preparing = Boolean(policy?.enabled && policy.stage === 'preparing'
    && definition && ['scheduled', 'in-progress'].includes(definition.instance.status) && !definition.readOnly);
  const editable = Boolean((pendingSummary || preparing) && !definition?.previewOnly
    && definition?.templateSync?.status !== 'conflict');
  const allSigned = definition && Object.values(definition.signatures).every(item => !item.required || item.signed);
  const field = definition?.sections.flatMap(section => section.fields).find(item => item.id === policy?.summaryFieldId);
  const limit = field?.configuration?.maxLength;
  const maxLength = typeof limit === 'number' ? limit : 4000;

  useEffect(() => {
    const element = dialog.current!;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    element.showModal();
    return () => { element.close(); document.body.style.overflow = overflow; previousFocus?.focus(); };
  }, []);

  useEffect(() => {
    const protectDraft = (event: BeforeUnloadEvent) => {
      if (dirty.current || transcriptDirty.current || running.current) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', protectDraft);
    return () => window.removeEventListener('beforeunload', protectDraft);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    // Skip a cancelled StrictMode mount without a second request or a timer.
    void Promise.resolve().then(async () => {
      if (controller.signal.aborted) return;
      try {
        const result = await fetchReviewInstanceForm(instanceId, controller.signal);
        if (controller.signal.aborted) return;
        setDefinition(result);
        const key = result.progressReviewCompletion?.summaryFieldId;
        const saved = result.sections.flatMap(section => section.fields).find(item => item.id === key)?.answer;
        if (!dirty.current) setSummary(typeof saved === 'string' ? saved : '');
      } catch (reason) {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load this review.');
      } finally { if (!controller.signal.aborted) setLoading(false); }
    });
    return () => controller.abort();
  }, [instanceId, reload]);

  const close = () => {
    if (running.current || busy) return;
    if (dirty.current || transcriptDirty.current) setDiscard(true); else onClose();
  };
  const change = (value: string) => { dirty.current = true; setDiscard(false); setSummary(value); };
  const generated = (result: CoachMeetingArtifactsResponse) => {
    setDefinition(current => current ? { ...current, summaryBinding: result.summaryBinding ?? current.summaryBinding,
      answerVersion: result.answerVersion ?? current.answerVersion } : current);
    const suggestion = result.summaryBinding?.suggestionText;
    if (!dirty.current && suggestion && result.summaryBinding?.generationStatus === 'ready' && !result.summaryBinding.summaryTooLong) change(suggestion);
  };
  const save = async () => {
    if (!definition || !editable || busy || running.current || !summary.trim()) return;
    running.current = true;
    setBusy(true);
    setError('');
    try {
      const updated = await saveProgressReviewSummary(definition.instance.id, summary, definition.answerVersion, definition.reviewRevision);
      dirty.current = false;
      transcriptDirty.current = false;
      onSaved(updated);
      onClose();
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save the summary. Your text is still here.'); }
    finally { running.current = false; setBusy(false); }
  };

  return createPortal(<dialog ref={dialog} aria-labelledby={titleId} onCancel={event => { event.preventDefault(); close(); }}
    className={`m-auto max-h-[92vh] w-[calc(100%-2rem)] overflow-y-auto rounded-2xl border border-primary-100 bg-background-50 p-0 text-foreground-900 shadow-2xl backdrop:bg-black/50 ${expanded ? 'max-w-[96vw]' : 'max-w-6xl'}`}>
    <header className="flex items-center justify-between gap-4 border-b border-primary-100 bg-primary-50 px-6 py-5">
      <div><p className="text-xs font-bold uppercase tracking-wider text-primary-700">Progress Review</p><h2 id={titleId} className="mt-1 text-2xl font-bold">Meeting Summary</h2></div>
      <button type="button" disabled={busy} onClick={close} aria-label="Close Meeting Summary" className="rounded-lg border border-primary-200 bg-white px-3 py-2 text-sm font-semibold disabled:opacity-50">Close</button>
    </header>
    <div className="space-y-4 p-5 sm:p-6">
      {loading ? <p role="status">Loading Meeting Summary...</p> : <>
        {!editable && !preparing && <p role="status">{definition?.instance.status === 'completed' ? 'This review is completed.'
          : 'Submit the Progress Review for signatures before finalising its Meeting Summary. Existing submitted reviews keep their original completion process.'}</p>}
        {definition && <div className="rounded-2xl border border-background-200 bg-background-50 p-4 shadow-sm">
          <label htmlFor={`${titleId}-summary`} className="mb-2.5 block text-base font-semibold leading-5 text-foreground-900">
            <span aria-hidden="true" className="mr-2 inline-flex h-6 min-w-6 items-center justify-center rounded-full bg-primary-100 px-1 text-xs font-bold text-primary-700">1</span>
            Meeting Summary
          </label>
          {definition.summaryBinding && <MigratedSummaryActions instanceId={definition.instance.id}
          binding={definition.summaryBinding} editable={editable} teamsAvailable={definition.booking?.syncState === 'synced'} busy={busy}
          automaticTeamsSource={!definition.booking?.conflict} answerVersion={definition.answerVersion} reviewRevision={definition.reviewRevision}
          showActions={editable || preparing}
          disabledReason="This review is currently read-only. Open its editable form before generating a summary."
          allowManualTranscript onBusyChange={setBusy} onGenerationBusyChange={() => undefined}
          onTranscriptChange={value => { transcriptDirty.current = Boolean(value); }}
          onApplySuggestion={change} onResult={generated} />}
          <div className="space-y-3">
          <div className="flex justify-end">
            <button type="button" disabled={busy} aria-expanded={expanded} onClick={() => setExpanded(value => !value)}
              className="inline-flex h-9 shrink-0 items-center gap-2 rounded-lg border border-background-300 bg-white px-3 text-xs font-bold text-foreground-700 shadow-sm transition hover:border-primary-300 hover:bg-primary-50 focus:outline-none focus:ring-2 focus:ring-primary-200 disabled:opacity-60">
              <AppIcon className={expanded ? 'ri-collapse-diagonal-line' : 'ri-expand-diagonal-line'} />
              {expanded ? 'Collapse editor' : 'Expand editor'}</button></div>
          <textarea id={`${titleId}-summary`} value={summary} onChange={event => change(event.target.value)} disabled={!editable || busy}
            aria-describedby={`${titleId}-summary-help`} maxLength={maxLength}
            className={`w-full resize-y rounded-xl border border-background-300 bg-white px-4 py-3.5 text-[15px] leading-7 text-foreground-800 outline-none transition focus:border-primary-400 focus:ring-2 focus:ring-primary-200 disabled:cursor-not-allowed disabled:bg-background-100 ${expanded ? 'min-h-[55vh]' : 'h-[360px] min-h-[280px]'}`} />
          <p id={`${titleId}-summary-help`} className="text-xs leading-5 text-foreground-500">Review the generated summary or enter it manually, then save your changes. {summary.length} / {maxLength} characters.</p>
          {editable && <p className="text-sm text-primary-800">{preparing ? 'Save your summary draft, then submit the review form for signatures.'
            : allSigned ? 'Saving this summary completes the review and its meeting.' : 'Saving keeps the summary. The review completes automatically after all required signatures are saved.'}</p>}
          </div>
        </div>}
        {policy && <p className="text-xs leading-5 text-foreground-600">{policy.signatureNotice}</p>}
      </>}
      {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}
        <button type="button" disabled={busy || loading} onClick={() => setReload(value => value + 1)} className="ml-2 font-semibold underline">Refresh review (keep my text)</button></div>}
      {discard && <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm"><p>Discard your unsaved summary or transcript?</p>
        <button type="button" onClick={onClose} className="mr-4 mt-2 font-semibold underline">Discard changes</button><button type="button" onClick={() => setDiscard(false)} className="font-semibold underline">Keep editing</button></div>}
    </div>
    <footer className="flex justify-end gap-3 border-t border-primary-100 px-6 py-4">
      <button type="button" disabled={busy} onClick={close} className="rounded-xl border border-primary-100 bg-white px-4 py-3 text-sm font-semibold">Cancel</button>
      {editable && <button type="button" disabled={busy || loading || !summary.trim()} onClick={() => void save()}
        className="rounded-xl bg-primary-700 px-4 py-3 text-sm font-bold text-white disabled:opacity-50">{busy ? 'Working...' : pendingSummary && allSigned ? 'Save & complete review' : 'Save Meeting Summary'}</button>}
    </footer>
  </dialog>, document.body);
}
