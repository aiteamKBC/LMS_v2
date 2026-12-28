import type { AutomaticReviewSession } from '@/api/reviewInstances';

export function AutomaticMeetingSummary({ session, error, onUse, maxLength }: {
  session?: AutomaticReviewSession | null;
  error?: string;
  onUse?: (text: string) => void;
  maxLength?: number;
}) {
  if (error) return <p role="status" className="text-sm text-amber-800">{error}</p>;
  if (!session) return null;
  const draft = session.draft;
  const exceedsLimit = Boolean(draft && maxLength && draft.text.length > maxLength);
  return <section aria-label="Automatic Meeting Summary" className="space-y-2 rounded-xl border border-primary-100 bg-primary-50 p-4 text-sm text-primary-900">
    <h3 className="font-bold">Meeting Summary from Teams</h3>
    {session.state === 'failed' && <p role="status">The last automatic Teams check failed. {session.poll && 'Another check is scheduled.'}</p>}
    {session.generationFailed && <p role="status">The summary could not be generated from the saved transcript. {session.poll && 'Another attempt is scheduled.'}</p>}
    {draft ? <>
      <details><summary className="cursor-pointer font-semibold">Review suggested summary</summary>
        <p className="mt-2 whitespace-pre-wrap select-text text-foreground-800">{draft.text}</p>
      </details>
      {draft.truncated && <p>The suggestion uses an excerpt of the transcript.</p>}
      {onUse && (exceedsLimit ? <p>Shorten the suggestion to fit the summary field ({maxLength} characters).</p>
        : <button type="button" onClick={() => onUse(draft.text)} className="rounded-lg border border-primary-200 bg-white px-3 py-2 font-semibold">Use draft in Meeting Summary</button>)}
    </> : !session.generationFailed && session.state !== 'failed' && <p>{session.poll
      ? 'Teams is checked automatically. A suggested summary will appear here when the meeting transcript is available.'
      : 'The automatic checks finished without a suggested summary.'}</p>}
  </section>;
}
