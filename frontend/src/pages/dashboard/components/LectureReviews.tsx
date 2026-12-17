import { useEffect, useRef, useState } from 'react';
import { feedbackApi, type LectureReviewQueue } from '@/api/feedback';
import { RecordingButton } from '@/components/feature/RecordingControls';
import { useUnsavedReviewGuard } from '@/pages/coach/shared/useUnsavedReviewGuard';
import QualityModal from '@/pages/coaching-recordings/QualityModal';

const when = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/London', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
});
const reasons: Record<string, string> = {
  multiple_teachers: 'More than one lecturer spoke',
  staff_name_mismatch: 'The speaker and staff names differ',
  staff_identity_ambiguous: 'The speaker matches several accounts',
  teaching_identity_unverified: 'The speaker could not be matched to a staff account',
  visitor_identity_conflict: 'The visiting lecturer’s identity needs review',
  awaiting_transcript: 'No timed transcript',
  awaiting_recording: 'No recording available',
  awaiting_attendance: 'No attendance evidence',
  existing_label_changed: 'The saved lecturer has changed',
  evidence_unavailable: 'Evidence unavailable',
};

export default function LectureReviews({ onClose }: { onClose: () => void }) {
  const [queue, setQueue] = useState<LectureReviewQueue>();
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const [choices, setChoices] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number>();
  const saving = useRef(false);
  const dirty = Object.values(choices).some(Boolean);
  const { requestLeave, leavePending, cancelLeave, confirmLeave } = useUnsavedReviewGuard(dirty || !!busy);
  useEffect(() => {
    if (!leavePending) return;
    if (!saving.current && window.confirm('Discard your lecturer selections?')) confirmLeave();
    else cancelLeave();
  }, [leavePending, confirmLeave, cancelLeave]);

  useEffect(() => {
    let active = true;
    feedbackApi.lectureReviews().then(result => {
      if (active) setQueue(result);
    }, () => {
      if (active) setError('Could not load the lecture list.');
    });
    return () => { active = false; };
  }, [retry]);

  const confirm = async (row: LectureReviewQueue['lectures'][number]) => {
    if (saving.current || !choices[row.id]) return;
    saving.current = true;
    setBusy(row.id);
    setError('');
    setSaved('');
    try {
      const value = choices[row.id];
      const result = await feedbackApi.confirmLecturer(row.id, row.revision,
        value.startsWith('speaker:') ? { speakerKey: value.slice('speaker:'.length) } : Number(value));
      setQueue(previous => previous && { ...previous, lectures: previous.lectures.filter(item => item.id !== row.id) });
      setChoices(previous => ({ ...previous, [row.id]: '' }));
      setSaved(`Saved ${result.teacher} for ${row.session}.`);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not confirm the lecturer.');
    } finally {
      setBusy(undefined);
      saving.current = false;
    }
  };
  const reload = () => {
    if (dirty && !window.confirm('Discard your selections and reload the list?')) return;
    setQueue(undefined);
    setChoices({});
    setError('');
    setSaved('');
    setRetry(count => count + 1);
  };
  return <QualityModal title="Review lecturers" onClose={() => { if (!saving.current) requestLeave(onClose); }}
    footer={<>
      <div className="min-w-0 flex-1 text-sm" role={error ? 'alert' : 'status'}>{error || saved || 'Times are shown in UK time.'}</div>
      {error && <RecordingButton type="button" disabled={!!busy} onClick={reload}>Reload list</RecordingButton>}
    </>}>
    {!queue && !error && <p role="status">Loading lectures…</p>}
    {queue && (queue.lectures.length === 0 ? <p>No lectures need review.</p> : <>
      <p className="mb-4 text-sm text-foreground-700">Check the recording before confirming who taught each session. For new lectures, confirmation can trigger feedback emails to eligible attendees.</p>
      <ul className="space-y-3">
        {queue.lectures.map(row => <li key={row.id} className="flex flex-col gap-3 rounded-xl border border-background-200 bg-white p-4 md:flex-row md:items-center">
          <div className="min-w-0 flex-1 text-sm">
            <p className="text-xs font-semibold text-foreground-600">{[row.startsAt && when.format(new Date(row.startsAt)), row.group].filter(Boolean).join(' · ')}</p>
            <h3 className="my-1 break-words font-bold text-foreground-950">{row.session}</h3>
            <p className="text-foreground-700">{reasons[row.reason] || 'Lecturer unverified'}{row.scheduled && ` · Scheduled as ${row.scheduled}`}</p>
            {row.speakersUnavailable && <p className="mt-1 text-amber-800">Could not check the speakers for this lecture. The staff directory is still available.</p>}
            {row.speakers?.filter(s => choices[row.id] === `speaker:${s.key}`).map(s =>
              <p key={s.key} className="mt-1 break-words font-semibold text-primary-700">
                {s.visiting ? 'Visiting lecturer' : 'Verified staff name'} · {s.name}
                {s.displayName !== s.name && ` (shown as ${s.displayName} in Teams)`}
              </p>)}
          </div>
          <label className="flex min-w-0 flex-col gap-1 text-xs font-semibold md:w-64">
            Lecturer
            <select className="w-full rounded-lg border border-background-300 bg-white p-2 text-sm" disabled={!!busy}
              value={choices[row.id] || ''} onChange={event => setChoices({ ...choices, [row.id]: event.target.value })}>
              <option value="">Select a lecturer</option>
              {[true, false].map(visiting => {
                const speakers = row.speakers?.filter(s => s.visiting === visiting);
                return speakers?.length ? <optgroup key={String(visiting)}
                  label={visiting ? 'Visiting lecturers from this lecture' : 'Verified staff name'}>
                  {speakers.map(s => <option key={s.key} value={`speaker:${s.key}`}>
                    {s.name}{s.displayName !== s.name && ` (${s.displayName})`}
                  </option>)}
                </optgroup> : null;
              })}
              {!!queue.teachers.length && <optgroup label="Staff directory">
                {queue.teachers.map(teacher => <option key={teacher.id} value={teacher.id}>{teacher.name}</option>)}
              </optgroup>}
            </select>
          </label>
          <RecordingButton type="button" disabled={!!busy || !choices[row.id]} onClick={() => void confirm(row)}>
            {busy === row.id ? 'Saving…' : 'Confirm lecturer'}
          </RecordingButton>
        </li>)}
      </ul>
    </>)}
  </QualityModal>;
}
