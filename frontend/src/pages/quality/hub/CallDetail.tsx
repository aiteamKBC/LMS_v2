import type { RefObject } from 'react';
import { ArrowUpRight, CalendarDays, Clock3, ClipboardCheck, FileText, Headphones, Info, Phone, PhoneMissed, Play, ShieldCheck, Timer, X } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import type { Call, LectureCall } from './liveData';
import { dateLabel } from './previewData';
import { Badge } from './ui';
import shared from './QualityHub.module.css';
import css from './CallDetail.module.css';

export function CallDetail({ call, lectures, dialog, close }: {
  call: Call;
  lectures?: LectureCall['lectures'];
  dialog: RefObject<HTMLDialogElement | null>;
  close: () => void;
}) {
  const CallIcon = call.answered ? Phone : PhoneMissed;
  const [params] = useSearchParams();
  const teachingMode = params.get('mode') === 'team' ? 'team' : 'manager';
  return <dialog ref={dialog} className={`${shared.dialog} ${css.dialog}`} aria-labelledby="report-title"
    onCancel={event => { event.preventDefault(); close(); }}>
    <header className={css.header}>
      <div className={css.identity}>
        <span className={css.callIcon}><CallIcon size={24} aria-hidden="true" /></span>
        <div>
          <span className={css.eyebrow}>Call details</span>
          <h2 id="report-title">{call.employee || 'Employee unavailable'}</h2>
          <div className={css.meta}><span>Call ID: {call.id}</span><span>{call.line || 'Line unavailable'}</span></div>
        </div>
      </div>
      <button type="button" className={`${shared.iconButton} ${css.close}`} aria-label="Close record" onClick={close}><X size={20} /></button>
    </header>

    <div className={css.body}>
      <div className={css.status}>
        <Badge tone={call.answered ? 'green' : 'neutral'}>{call.answered ? 'Answered' : 'Not answered'}</Badge>
        <span><ShieldCheck size={15} aria-hidden="true" />Read-only</span>
      </div>
      <dl className={css.facts}>
        <div><dt><CalendarDays size={16} aria-hidden="true" />Call date</dt><dd>{call.date ? dateLabel(call.date) : 'Date unavailable'}</dd></div>
        <div><dt><Clock3 size={16} aria-hidden="true" />Time (UK)</dt><dd>{call.time || 'Time unavailable'}</dd></div>
        <div><dt><Timer size={16} aria-hidden="true" />Call duration</dt><dd>{call.duration || 'Duration unavailable'}</dd></div>
        <div><dt><ClipboardCheck size={16} aria-hidden="true" />Human review</dt><dd><Badge tone={call.review === 'Signed' ? 'green' : 'neutral'}>{call.review || 'Status unavailable'}</Badge></dd></div>
      </dl>

      <section className={css.recordings} aria-labelledby="call-recordings-title">
        <div className={css.sectionHeading}>
          <div><Headphones size={19} aria-hidden="true" /><h3 id="call-recordings-title">Call recordings</h3></div>
          <span>{call.recordings.length} {call.recordings.length === 1 ? 'recording' : 'recordings'}</span>
        </div>
        {call.recordings.length ? <>
          <div className={css.recordingList}>
            {call.recordings.map((recording, index) => <article key={index} className={css.recording} aria-labelledby={`call-recording-${index}`}>
              <header className={css.recordingHeader}>
                <div className={css.recordingIdentity}>
                  <span className={css.recordingIcon}><Headphones size={19} aria-hidden="true" /></span>
                  <div><h4 id={`call-recording-${index}`}>Recording {index + 1}</h4><p>{recording.duration ? `Duration: ${recording.duration}` : 'Duration unavailable'}</p></div>
                </div>
                <div className={css.playback}>
                  <button type="button" disabled aria-label={`Play recording ${index + 1}`} aria-describedby="call-playback-note"><Play size={15} aria-hidden="true" />Play recording</button>
                  <span>Playback unavailable</span>
                </div>
              </header>
              <RecordingFacts recording={recording} />
            </article>)}
          </div>
          <p className={css.note} id="call-playback-note"><Info size={16} aria-hidden="true" /><span>Audio playback and transcript text are not available in this view.</span></p>
        </> : <div className={css.empty}><Headphones size={26} aria-hidden="true" /><div><h4>No linked recordings</h4><p>No recording details are available for this call.</p></div></div>}
      </section>

      {!!lectures?.length && <section className={css.related} aria-labelledby="call-teaching-title">
        <h3 id="call-teaching-title">Linked live teaching</h3>
        <p>Open a session to view its attendance follow-up.</p>
        {lectures.map(row => <Link key={row.id} to={`?mode=${teachingMode}&page=teaching&list=sessions&detail=calls&record=${encodeURIComponent(row.id)}`}>
          <div><strong>{row.title}</strong><span>{row.date ? dateLabel(row.date) : 'Date unavailable'}{row.group && ` · ${row.group}`}</span></div>
          <ArrowUpRight size={18} aria-hidden="true" />
        </Link>)}
      </section>}
    </div>
  </dialog>;
}

export function RecordingFacts({ recording }: { recording: Call['recordings'][number] }) {
  return <dl className={css.recordingFacts}>
    <div><dt>AI rating</dt><dd><Badge tone={{ Excellent: 'green', Good: 'blue', Bad: 'red', 'Not rated': 'neutral' }[recording.rating || '']}>{recording.rating || 'No categorical rating'}</Badge></dd></div>
    <div><dt>AI score</dt><dd>{recording.score != null ? <><strong>{recording.score}</strong><span className={css.scoreScale}> / 5</span></> : 'Not scored'}</dd></div>
    <div><dt><FileText size={14} aria-hidden="true" />Transcript status</dt><dd><Badge tone={recording.transcript === 'ready' ? 'green' : 'neutral'}>{recording.transcript === 'ready' ? 'Ready' : recording.transcript || 'Status unavailable'}</Badge></dd></div>
  </dl>;
}
