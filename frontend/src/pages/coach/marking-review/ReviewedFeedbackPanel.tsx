import { useState } from 'react';
import { CoachFeedbackEditor } from '@/components/feature/CoachFeedbackEditor';
import { FormattedFeedback } from '@/components/feature/FormattedFeedback';
import { coachFetch } from '@/lib/coachFetch';
import { feedbackHtmlToPlainText } from '@/lib/feedbackHtml';
import { formatSystemTimestamp } from '@/lib/format';
import styles from './markingReview.module.css';

export interface FeedbackHistoryEntry {
  editedAt: string;
  editedBy: string;
  /** Why the earlier text was replaced: a feedback edit, or a new decision. */
  reason: 'feedback_edited' | 'decision_changed';
  previousFeedback: string;
}

function ukTime(value: string) {
  return value ? `${formatSystemTimestamp(value, { dateStyle: 'medium', timeStyle: 'short' })} (UK time)` : '';
}

/** Feedback on work that has already been reviewed: read it, edit it, see what it said before. */
export function ReviewedFeedbackPanel({ endpoint, feedback, revision, history, decisionLabel, reviewedBy, onSaved, onChangeDecision }: {
  endpoint: string; feedback: string; revision?: string; history: FeedbackHistoryEntry[];
  decisionLabel: string; reviewedBy: string | null;
  onSaved: (feedback: string) => Promise<void>; onChangeDecision: () => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const editing = draft !== null;

  const save = async () => {
    if (draft === null || saving) return;
    if (!feedbackHtmlToPlainText(draft)) {
      setError('Write feedback for the learner before saving.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      const response = await coachFetch(endpoint, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'edit_feedback', feedback: draft.trim(), revision }),
      });
      const text = await response.text();
      let data: { detail?: string; error?: string; coachFeedback?: string } = {};
      try { data = text ? JSON.parse(text) : {}; } catch { throw new Error(`The feedback could not be saved (server error ${response.status}).`); }
      if (!response.ok) throw new Error(data.detail || data.error || 'The feedback could not be saved.');
      await onSaved(data.coachFeedback ?? draft.trim());
      setDraft(null);
      setSaved(true);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : 'The feedback could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className={styles.feedbackPanel} aria-label="Coach feedback">
      <div className={styles.feedbackHeading}>
        <div><p>Coach feedback</p><h4>{editing ? 'Edit the feedback sent to the learner' : 'Feedback sent to the learner'}</h4></div>
        {!editing && <div className={styles.feedbackActions}>
          <button type="button" onClick={() => { setDraft(feedback); setSaved(false); setError(''); }}>
            <i className="ri-edit-line" aria-hidden="true" /> Edit feedback
          </button>
          <button type="button" onClick={onChangeDecision}>
            <i className="ri-arrow-left-right-line" aria-hidden="true" /> Change decision
          </button>
        </div>}
      </div>
      {editing ? <>
        <CoachFeedbackEditor value={draft} onChange={setDraft} disabled={saving} />
        <p className={styles.aiNotice}><i className="ri-information-line" aria-hidden="true" /> The learner will see the new text. The decision stays “{decisionLabel}”, and the current text is kept in the change history for quality assurance.</p>
        {error && <p className={styles.inlineError} role="alert">{error}</p>}
        <div className={styles.decisionRow}>
          <button type="button" className={styles.cancelEdit} disabled={saving} onClick={() => { setDraft(null); setError(''); }}>Cancel</button>
          <button type="button" className={styles.accept} disabled={saving || draft === feedback} onClick={() => void save()}>
            <i className={saving ? 'ri-loader-4-line' : 'ri-save-line'} aria-hidden="true" /> {saving ? 'Saving…' : 'Save feedback changes'}
          </button>
        </div>
      </> : <>
        {saved && <p className={styles.savedNotice} role="status"><i className="ri-checkbox-circle-line" aria-hidden="true" /> Feedback updated</p>}
        <div className={styles.sentFeedback}>
          {feedback ? <FormattedFeedback value={feedback} className={styles.previousFeedbackText} />
            : <p className={styles.previousFeedbackText}>No written feedback was sent with this decision.</p>}
        </div>
        <p className={styles.feedbackByline}>{decisionLabel}{reviewedBy ? ` by ${reviewedBy}` : ''}{history[0]?.editedAt ? ` · Last edited ${ukTime(history[0].editedAt)}` : ''}</p>
      </>}
      {history.length > 0 && <details className={styles.feedbackHistory}>
        <summary>Feedback change history ({history.length})</summary>
        <ol>
          {history.map((entry, index) => (
            <li key={`${entry.editedAt}-${index}`}>
              <strong>{entry.reason === 'decision_changed' ? 'Replaced with a new decision' : 'Edited'} by {entry.editedBy || 'Coach'}</strong>
              <span>{ukTime(entry.editedAt)}</span>
              <small>Text before this change</small>
              {entry.previousFeedback ? <FormattedFeedback value={entry.previousFeedback} className={styles.previousFeedbackText} />
                : <p className={styles.previousFeedbackText}>No written feedback.</p>}
            </li>
          ))}
        </ol>
      </details>}
    </section>
  );
}
