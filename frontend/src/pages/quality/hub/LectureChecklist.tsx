import { useEffect, useRef, useState } from 'react';
import { useHubQuery } from './location';
import { elapsed } from './teachingStats';
import { Bot, BookOpen, CalendarDays, Captions, ChevronDown, ClipboardCheck, Download, FileText, PhoneCall, Video, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Card, SessionCalls } from './SessionDetail';
import { dateLabel } from './previewData';
import detail from './SessionDetail.module.css';
import { readLearnerJson } from '@/api/learnerRead';
import { Badge } from './ui';
import type { LectureCall, LiveData } from './liveData';
import styles from './QualityHub.module.css';

export type LectureReport = {
  id: string;
  version?: string;
  state: 'Needs review' | 'Not delivered' | 'Timing assessed' | 'Completed';
  reason: string;
  minutes: number | null;
  scheduledStart?: string;
  scheduledEnd?: string;
  actualStart?: string | null;
  actualEnd?: string | null;
  first?: string;
  last?: string;
  participation: { spoke: number; attended: number; percent: number } | null;
  criteria: {
    id: string;
    title: string;
    source: 'Observation' | 'Measured';
    prompts?: string[];
    descriptors: Record<string, string>;
    allowNa?: boolean;
    rating: string | null;
    reason?: string;
    clips?: { start: number; end: number; text?: string; speaker?: string }[];
  }[];
};

const tones: Record<string, string> = {
  Met: 'green', 'Partially Met': 'amber', 'Not Met': 'red',
  Gold: 'gold', Green: 'green', Amber: 'amber', Red: 'red',
};

const ukTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
const ukDate = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/London', day: 'numeric', month: 'short', year: 'numeric',
});

function duration(ms: number) {
  const seconds = Math.floor(ms / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  if (!seconds) return '<1s';
  const prefix = hours ? `${hours}h ${String(minutes).padStart(2, '0')}m ` : minutes ? `${minutes}m ` : '';
  return prefix + (seconds % 60) + 's';
}

function timeRange(from?: string | null, to?: string | null) {
  if (!from || !to) return null;
  const start = Date.parse(from);
  const end = Date.parse(to);
  if (!(start < end)) return null;
  const showDates = ukDate.format(start) !== ukDate.format(end);
  const clock = (time: number) => (showDates ? ukDate.format(time) + ' ' : '') + ukTime.format(time);
  return { start, end, label: clock(start) + ' – ' + clock(end) + ' UK', length: duration(end - start) };
}

function relativeTime(diff: number, reference: string) {
  if (!diff) return 'at ' + reference;
  return duration(Math.abs(diff)) + (diff < 0 ? ' before ' : ' after ') + reference;
}

function LectureTiming({ report }: { report: LectureReport }) {
  const schedule = timeRange(report.scheduledStart, report.scheduledEnd);
  const meeting = timeRange(report.actualStart, report.actualEnd);
  const transcript = timeRange(report.first, report.last);
  const overlaps = meeting && transcript && transcript.start < meeting.end && transcript.end > meeting.start;
  const delay = overlaps ? transcript.start - meeting.start : 0;
  return (
    <>
      <dl className={styles.lectureTiming}>
        {schedule && <div>
          <dt><CalendarDays size={17} aria-hidden />Scheduled lecture</dt>
          <dd><strong>{schedule.length}</strong>{schedule.label}</dd>
        </div>}
        <div>
          <dt><Video size={17} aria-hidden />Actual Teams meeting</dt>
          <dd>{meeting ? <><strong>{meeting.length}</strong>{meeting.label}</> : 'Timing unavailable'}</dd>
          {schedule && meeting && <dd>
            <span>Opened {relativeTime(meeting.start - schedule.start, 'scheduled start')}</span>
            <span>Closed {relativeTime(meeting.end - schedule.end, 'scheduled end')}</span>
          </dd>}
        </div>
        <div>
          <dt><Captions size={17} aria-hidden />Transcript span</dt>
          <dd>{transcript ? <><strong>{transcript.length}</strong>{transcript.label}</>
            : report.minutes != null ? report.minutes + ' min' : 'Timing unavailable'}</dd>
          {schedule && transcript && <dd>
            <span>First cue {relativeTime(transcript.start - schedule.start, 'scheduled start')}</span>
            <span>Last cue {relativeTime(transcript.end - schedule.end, 'scheduled end')}</span>
          </dd>}
        </div>
      </dl>
      <p className={styles.timingNote}>
        {delay >= 1000 && <>The first transcript cue is <strong>{duration(delay)}</strong> after the meeting started. </>}
        {meeting && transcript && !overlaps && <>The meeting and transcript times do not overlap. Check the source times. </>}
        Duration and punctuality are based on the first and last transcript cues.
      </p>
    </>
  );
}

type Criterion = LectureReport['criteria'][number];

function Guidance({ item }: { item: Criterion }) {
  return <>
    {item.prompts?.map(prompt => <p key={prompt}>{prompt}</p>)}
    {item.id === 'criterion-3' && <p>Speaking participation excludes the tutor. It provides context for the observation and does not set the grade.</p>}
    <dl className={styles.lectureGuidance}>
      {Object.entries(item.descriptors).map(([grade, description]) => (
        <div key={grade}><dt data-rating={grade.toLowerCase()}>{grade}</dt><dd>{description}</dd></div>
      ))}
    </dl>
    {item.allowNa && <p>N/A is available for this criterion.</p>}
  </>;
}

function Evidence({ item }: { item: Criterion }) {
  return <>
    {item.reason && <p>{item.reason}</p>}
    {item.clips?.map((clip, index) => (
      <blockquote key={index} className={detail.quote}>
        {clip.text || 'Transcript excerpt unavailable'}
        <small>{clip.speaker && clip.speaker + ' · '}{elapsed(clip.start)} – {elapsed(clip.end)} · from transcript start</small>
      </blockquote>
    ))}
  </>;
}

function Rating({ item, assessed }: { item: Criterion; assessed: boolean }) {
  return item.rating ? <Badge tone={tones[item.rating] || 'neutral'}>{item.rating}</Badge> :
    <span>{assessed ? 'Awaiting assessment' : 'Unscored'}</span>;
}

// Reuse a verified list (including an empty one). A slow or failed directory
// must not prevent an open lecture from checking its own attendance links.
function useLectureCalls(id: string, active: boolean, directory?: LectureCall[] | null) {
  const [slow, setSlow] = useState(false);
  const [result, setResult] = useState<LectureCall[] | null>();
  const [attempt, setAttempt] = useState(0);
  const waiting = active && directory === undefined;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => setSlow(true), 5000);
    return () => window.clearTimeout(timer);
  }, [waiting]);

  const lookup = active && (directory === null || (waiting && slow));
  useEffect(() => {
    if (!lookup) return;
    const controller = new AbortController();
    const { signal } = controller;
    setResult(undefined);
    readLearnerJson<{ lectureCalls: LectureCall[] | null }>(
      '/coach_api/qms/hub/lecture-calls/?id=' + encodeURIComponent(id),
      { signal, cache: 'no-store' },
    ).then(({ lectureCalls }) => {
      if (signal.aborted) return;
      const verified = Array.isArray(lectureCalls) &&
        lectureCalls.every(call => call.lectures.some(lecture => lecture.id === id));
      setResult(verified ? lectureCalls : null);
    }).catch(() => {
      if (!signal.aborted) setResult(null);
    });
    return () => controller.abort();
  }, [id, lookup, attempt]);
  return { calls: directory ?? result, retryCalls: () => setAttempt(n => n + 1) };
}

export function LectureChecklist({ lesson, calls: directory, close }: {
  lesson: LiveData['teaching'][number];
  calls?: LectureCall[] | null;
  close: () => void;
}) {
  const [report, setReport] = useState<LectureReport>();
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const { params, href } = useHubQuery();
  const criterion = params.get('criterion');
  const tab = params.get('detail');
  const showCalls = tab === 'calls';
  const showReport = tab === 'ai-report';
  const { calls, retryCalls } = useLectureCalls(lesson.id, showCalls, directory);
  const target = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!target.current) return;
    target.current.open = true;
    target.current.querySelector('summary')?.focus({ preventScroll: true });
    target.current.scrollIntoView?.({ block: 'center' });
  }, [report, criterion, tab]);
  useEffect(() => {
    if (showCalls) return;
    const controller = new AbortController();
    const { signal } = controller;
    setReport(undefined);
    setFailed(false);
    readLearnerJson<LectureReport>('/coach_api/qms/hub/lecture/?id=' + encodeURIComponent(lesson.id) + '&evidence=1',
      { signal, cache: 'no-store' }).then((data) => {
      if (signal.aborted) return;
      if (data.id !== lesson.id || !Array.isArray(data.criteria)) setFailed(true);
      else setReport(data);
    }).catch(() => {
      if (!signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [lesson.id, attempt, showCalls]);

  const participation = report?.participation;
  const assessed = report?.state === 'Timing assessed' || report?.state === 'Completed';
  const refresh = () => retry(n => n + 1);
  const pending = !failed && !report;
  const facts = <>
    <div className={styles.lectureFacts}>
      {assessed && <span>Learners who spoke <strong>{participation
        ? `${participation.spoke} of ${participation.attended} (${participation.percent}%)`
        : 'Not verified'}</strong></span>}
    </div>
    {report && <LectureTiming report={report} />}
  </>;
  return <>
    <header className={detail.head}>
      <h2 id="report-title">{lesson.title}</h2>
      <button type="button" className={detail.close} aria-label="Close record" onClick={close}><X size={19} /></button>
      <p>{[lesson.tutor, lesson.date && dateLabel(lesson.date), lesson.group].filter(Boolean).join(' · ')}</p>
      <div className={detail.row}>
        <div className={detail.badges}>
          <Badge>Live Teaching</Badge><Badge>Saved assessment · {lesson.score}</Badge>{lesson.programme}
        </div>
        {showReport && <button type="button" className={detail.switcher} onClick={refresh} disabled={pending}>
          {pending ? 'Checking report…' : 'Refresh report'}
        </button>}
        <button type="button" className={detail.print} title="Print this tab or save it as PDF" onClick={() => window.print()}>
          <Download size={16} />Export PDF
        </button>
      </div>
    </header>
    <nav className={detail.nav} aria-label="Session details">
      <Link to={href({ detail: 'summary' })} aria-current={!showCalls && !showReport ? 'page' : undefined}>
        <FileText size={15} />Summary
      </Link>
      <Link to={href({ detail: 'calls' })} aria-current={showCalls ? 'page' : undefined}>
        <PhoneCall size={15} />Calls{calls && ' (' + calls.length + ')'}
      </Link>
      <Link to={href({ detail: 'ai-report' })} aria-current={showReport ? 'page' : undefined}>
        <Bot size={15} />AI Report
      </Link>
    </nav>
    <div key={tab} className={detail.body} role="region" aria-label="Session content" tabIndex={0}>
      {showCalls ? <SessionCalls lecture calls={calls} retryCalls={retryCalls} /> : failed ? (
        <div role="alert" className={styles.notice}>
          Unable to load this lecture’s checklist. <button type="button" onClick={refresh}>Retry</button>
        </div>
      ) : !report ? <p role="status">Checking lecture evidence…</p> : showReport ? <>
        <Card icon={Bot} title="Live Teaching · AI Report" description={report.reason}>
          <div className={detail.badges}>
            <Badge>{report.state}</Badge>
            <Badge>{report.criteria.filter(item => item.rating).length} of {report.criteria.length} criteria assessed</Badge>
            {report.version}
          </div>
          {facts}
        </Card>
        {report.criteria.map((item, index) => (
          <Card key={item.id} icon={ClipboardCheck} tone="blue" criterion={item.id}
            title={<>{index + 1}. <span>{item.title}</span></>}
            description={item.source === 'Measured' ? 'Measured timing' : 'AI observation'}
            side={<Rating item={item} assessed={assessed} />}>
            <Evidence item={item} />
            <details><summary>Evidence guidance</summary><Guidance item={item} /></details>
          </Card>
        ))}
      </> : <>
        <Card icon={BookOpen} title="Lecture summary">{facts}</Card>
        <Card icon={ClipboardCheck} tone="teal" title={`Teaching checklist · ${report.criteria.length} criteria`}>
          <p className={styles.lectureState}>
            <Badge tone={assessed ? 'green' : 'amber'}>{report.state}</Badge> {report.reason}
          </p>
          <ol className={styles.lectureItems}>
            {report.criteria.map((item, index) => (
              <li key={item.id}>
                <details ref={item.id === criterion ? target : undefined}>
                  <summary>
                    <span>{index + 1}</span>
                    <strong>{item.title}</strong>
                    <Rating item={item} assessed={assessed} />
                    <ChevronDown aria-hidden size={16} />
                  </summary>
                  <div>
                    <strong>{item.source}</strong>
                    <Evidence item={item} />
                    <Guidance item={item} />
                  </div>
                </details>
              </li>
            ))}
          </ol>
        </Card>
      </>}
    </div>
  </>;
}
