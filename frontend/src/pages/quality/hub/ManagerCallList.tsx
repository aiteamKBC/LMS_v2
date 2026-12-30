import { CalendarDays, Clock3, ExternalLink, Headphones, Phone, Play, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { LectureCall, SessionDetailData } from './liveData';
import { dateLabel } from './previewData';
import { Badge } from './ui';
import css from './SessionDetail.module.css';

export function ManagerCallList({ calls, queue }: {
  calls: NonNullable<SessionDetailData['calls']> | LectureCall[];
  queue: string;
}) {
  return <div className={css.managerCallList}>
    {calls.map(call => {
      const recordings = 'recordings' in call ? call.recordings : undefined;
      const date = /^\d{4}-\d{2}-\d{2}$/.test(call.date) ? dateLabel(call.date) : call.date || 'Date unavailable';
      return <article key={call.id} className={css.managerCallCard}>
        <div className={css.managerCallMain}>
          <header className={css.managerCallHeader}>
            <span className={css.managerCallIcon} data-answered={call.answered}><Phone size={22} aria-hidden="true" /></span>
            <div className={css.managerCallAgent}><span>Call centre agent</span><h4>{call.employee}</h4></div>
            <Badge tone={call.answered ? 'green' : 'neutral'}>{call.answered ? 'Answered' : 'Not answered'}</Badge>
          </header>
          <dl className={css.managerCallFacts}>
            <div><dt><CalendarDays size={15} aria-hidden="true" />Call date</dt><dd>{date}</dd></div>
            <div><dt><Clock3 size={15} aria-hidden="true" />Time (UK)</dt><dd>{call.time || 'Time unavailable'}</dd></div>
            <div><dt><Phone size={15} aria-hidden="true" />Call duration</dt><dd>{call.duration || 'Duration unavailable'}</dd></div>
          </dl>
        </div>
        <div className={css.managerCallRecordings}>
          <div className={css.managerCallRecordingHeading}>
            <Headphones size={18} aria-hidden="true" /><h4>Call recordings</h4>
            {recordings && <span>{recordings.length}</span>}
          </div>
          {recordings?.length ? <>
            {recordings.map((duration, index) => <div key={index} className={css.managerCallRecording}>
              <div><strong>Recording {index + 1}</strong><span>{duration ? `Duration: ${duration}` : 'Duration unavailable'}</span></div>
              <button type="button" disabled aria-label={`Play recording ${index + 1}`}>
                <Play size={16} aria-hidden="true" />Play recording
              </button>
            </div>)}
            <p className={css.managerCallPlaybackNote}>Playback is currently unavailable.</p>
          </> : <p className={css.managerCallPlaybackNote}>
            {recordings ? 'No linked recordings.' : 'Recording details are unavailable.'}
          </p>}
        </div>
        <footer className={css.managerCallFooter}>
          <span><ShieldCheck size={16} aria-hidden="true" />Verified review / meeting link</span>
          <Link to={queue + '&record=' + encodeURIComponent(call.id)}>Open call review <ExternalLink size={15} aria-hidden="true" /></Link>
        </footer>
      </article>;
    })}
  </div>;
}
