import { useEffect, useId, useState } from 'react';
import { ChevronDown, ExternalLink, Headphones, Phone, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { readLearnerJson } from '@/api/learnerRead';
import { RecordingFacts } from './CallDetail';
import type { Call, LectureCall, LiveData } from './liveData';
import { dateLabel } from './previewData';
import { Badge } from './ui';
import css from './SessionDetail.module.css';

type Preview = Pick<Call, 'line' | 'recordings'> & { review?: Call['review'] };

export function LectureCallList({ calls, queue }: { calls: LectureCall[]; queue: string }) {
  const prefix = useId();
  const [expanded, setExpanded] = useState<string>();
  const [attempt, setAttempt] = useState(0);
  const [previews, setPreviews] = useState<Map<string, Preview>>();

  // The call queue and review status are separate reads. Load once on demand
  // and retain only details for verified links in this lecture.
  useEffect(() => {
    if (!attempt) return;
    const controller = new AbortController();
    const options = { signal: controller.signal, force: attempt > 1 };
    Promise.allSettled([
      readLearnerJson<Pick<LiveData, 'calls'>>('/coach_api/qms/hub/calls/', options),
      readLearnerJson<Pick<LiveData, 'signed'>>('/coach_api/qms/hub/actions/', options),
    ]).then(([directory, reviews]) => {
      if (controller.signal.aborted) return;
      const linked = new Set(calls.map(call => call.id));
      const signed = reviews.status === 'fulfilled' ? reviews.value?.signed : undefined;
      const result = new Map<string, Preview>();
      if (directory.status === 'fulfilled' && Array.isArray(directory.value?.calls)) {
        for (const call of directory.value.calls) {
          if (!linked.has(call.id) || !Array.isArray(call.recordings)) continue;
          const review = !Array.isArray(signed) ? undefined :
            signed.some(row => row.source_type === 'engagement_call' && row.source_id === call.id) ? 'Signed' : 'Not started';
          result.set(call.id, { line: call.line, recordings: call.recordings, review });
        }
      }
      setPreviews(result);
    });
    return () => controller.abort();
  }, [attempt, calls]);

  function retry() {
    setPreviews(undefined);
    setAttempt(value => value + 1);
  }

  return <div className={css.managerCallList}>
    {calls.map(call => {
      const open = expanded === call.id;
      const preview = previews?.get(call.id);
      const panel = prefix + call.id;
      return <article key={call.id} className={css.item}>
        <div className={css.lectureCallRow}>
          <span className={css.managerCallIcon} data-answered={call.answered}><Phone size={19} aria-hidden /></span>
          <div className={css.lectureCallAgent}>
            <div className={css.badges}>
              <strong>{call.employee}</strong>
              <Badge tone={call.answered ? 'green' : 'neutral'}>{call.answered ? 'Answered' : 'Not answered'}</Badge>
            </div>
            <p>{call.date ? dateLabel(call.date) : 'Date unavailable'}{call.time && ` · ${call.time} UK`} · {call.duration}</p>
          </div>
          <div className={css.badges}>
            <ShieldCheck size={16} aria-hidden /><Badge>Verified attendance link</Badge>
            {call.lectures.length > 1 && <Badge>{call.lectures.length} lectures</Badge>}
          </div>
          <button className={css.previewToggle} type="button" aria-controls={panel} aria-expanded={open}
            onClick={() => {
              if (!attempt) setAttempt(1);
              setExpanded(open ? undefined : call.id);
            }}>
            {open ? 'Hide preview' : 'Preview call'} <ChevronDown size={16} aria-hidden />
          </button>
        </div>
        <div id={panel} hidden={!open} className={css.callPreview}>
          {open && <>
            {!previews ? <p role="status">Loading call details…</p> : !preview ?
              <p role="alert">Call details unavailable. <button type="button" className={css.inline} onClick={retry}>Retry preview</button></p>
              : <>
                <div className={css.previewMeta}>
                  <span>Call ID: {call.id}</span><span>{preview.line || 'Line unavailable'}</span>
                  <span>Human review: {preview.review ?? 'Unavailable'}</span>
                  {!preview.review && <button type="button" className={css.inline} onClick={retry}>Retry preview</button>}
                </div>
                {preview.recordings.length ? <>
                  {preview.recordings.map((recording, index) => <div className={css.previewRecording} key={index}>
                    <strong><Headphones size={16} aria-hidden />Recording {index + 1}{recording.duration && ` · ${recording.duration}`}</strong>
                    <RecordingFacts recording={recording} />
                  </div>)}
                  <p className={css.muted}>Audio playback and transcript text are unavailable.</p>
                </> : <p>No linked recordings</p>}
              </>}
          </>}
        </div>
        <Link className={css.inline} to={queue + '&record=' + encodeURIComponent(call.id)}>
          Open call review <ExternalLink size={15} aria-hidden />
        </Link>
      </article>;
    })}
  </div>;
}
