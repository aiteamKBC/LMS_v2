import { RecordingButton, RecordingAnchor } from '@/components/feature/RecordingControls';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useEffect, useRef, useState } from 'react';
import { coachingRecordingUrl, coachingEvidenceUrl, invalidateCoachingPdfs, invalidateCoachingDetails, loadCoachingSession, type CoachingMeeting, type CoachingSessionDetails } from '@/api/coachingRecordings';
import { recordingLabel, recordingLabels } from './model';
import QualitySuggestion from './QualitySuggestion';
import SavedMeetingEvidence from './SavedMeetingEvidence';
import { Download, Play, RefreshCw } from 'lucide-react';
import type { EvidenceTab } from './location';
import { prepareRecordingPlayback, type RecordingOccurrence } from './recordingPlayback';
import detailsStyles from '@/components/feature/RecordingsDetails.module.css';
import { PictureInPictureButton } from '@/components/feature/PictureInPictureButton';

function durationLabel(seconds: number) {
  const value = Math.max(0, Math.floor(seconds));
  return `${Math.floor(value / 60)} min ${value % 60} sec`;
}
function recordedSeconds(files: CoachingSessionDetails['media']['recordings']) {
  const intervals = files.flatMap(file => file.startsAt && file.endsAt ? [[Date.parse(file.startsAt), Date.parse(file.endsAt)]] : [])
    .filter(([start, end]) => Number.isFinite(start) && Number.isFinite(end) && end > start).sort((a, b) => a[0] - b[0]);
  let total = 0, previousEnd = -Infinity;
  for (const [start, end] of intervals) { total += Math.max(0, end - Math.max(start, previousEnd)); previousEnd = Math.max(previousEnd, end); }
  return total / 1000;
}

export default function SessionDetails({ eventKey, analysisContext, analysisEventKey, reference, occurrence, category, timeZone = 'UTC', onPreviewChange, activeTab, onTabChange, section }: { eventKey: string; analysisContext?: string; analysisEventKey?: string; reference?: string; occurrence?: RecordingOccurrence; category?: CoachingMeeting['category']; timeZone?: string; onPreviewChange?: (open: boolean) => void; activeTab?: EvidenceTab; onTabChange?: (tab: EvidenceTab) => void; section?: EvidenceTab }) {
  const [data, setData] = useState<CoachingSessionDetails | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [playing, setPlaying] = useState('');
  const [playError, setPlayError] = useState('');
  const [preparing, setPreparing] = useState(false);
  const [playback, setPlayback] = useState<{ url: string; reference?: string; kind?: 'bunny'; attempt: number } | null>(null);
  const playbackRequest = useRef<AbortController | null>(null);
  const playbackAttempt = useRef(0);
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (section && section !== 'recordings' && document.pictureInPictureElement !== video.current) video.current?.pause();
  }, [section, playback]);
  const [showTypeReview, setShowTypeReview] = useState(false);
  const [captionError, setCaptionError] = useState(false);
  const [captionRetry, setCaptionRetry] = useState(0);
  const [attendancePaused, setAttendancePaused] = useState(false);
  const refresh = () => { invalidateCoachingPdfs(); invalidateCoachingDetails(); setRevision(value => value + 1); };
  useEffect(() => {
    const controller = new AbortController();
    playbackRequest.current?.abort();
    setData(null); setError(''); setPlaying(''); setPlayError(''); setPlayback(null); setPreparing(false); setShowTypeReview(false); setAttendancePaused(false);
    void loadCoachingSession(eventKey, controller.signal, reference, 'attendance')
      .then(value => { if (!controller.signal.aborted) setData(value); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Session details could not be loaded.'); });
    return () => { controller.abort(); playbackRequest.current?.abort(); };
  }, [eventKey, revision, reference]);

  const play = async (id: string) => {
    if (!data) return;
    playbackRequest.current?.abort();
    const controller = new AbortController();
    playbackRequest.current = controller;
    const attempt = ++playbackAttempt.current;
    setPlaying(id); setPlayError(''); setPlayback(null); setPreparing(true); setCaptionError(false); setCaptionRetry(0);
    try {
      const result = await prepareRecordingPlayback({ eventKey: data.eventKey, recordingId: id,
        reference, occurrence, ...(data.media.recordings.find(file => file.id === id)?.source === 'bunny' ? { source: 'bunny' as const } : {}) }, controller.signal);
      if (!controller.signal.aborted) setPlayback({ ...result, attempt });
    } catch (reason) {
      if (!controller.signal.aborted) setPlayError(reason instanceof Error ? reason.message : 'This recording could not be played. Retry playback.');
    } finally {
      if (!controller.signal.aborted) setPreparing(false);
    }
  };

  const attendancePending = data?.attendance.state === 'pending';
  const evidencePending = attendancePending || data?.media.check?.state === 'pending';
  const evidenceVisible = section !== 'overview' && section !== 'quality';
  const clock = new Intl.DateTimeFormat('en-GB', { timeZone, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
  const stamp = (value: string) => clock.format(new Date(value));
  const starts = (data?.media.recordings ?? []).flatMap(file => file.startsAt && Number.isFinite(Date.parse(file.startsAt)) ? [Date.parse(file.startsAt)] : []);
  const firstRecording = starts.length ? Math.min(...starts) : null;
  useEffect(() => {
    if (!evidencePending || !evidenceVisible) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    const check = async () => {
      try {
        const value = await loadCoachingSession(eventKey, controller.signal, reference, 'attendance');
        if (controller.signal.aborted) return;
        setData(value);
        if (value.attendance.state === 'pending' || value.media.check?.state === 'pending') {
          if (++attempts < 2) timer = setTimeout(check, 20000);
          else setAttendancePaused(true);
        }
      } catch (reason) {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Attendance could not be refreshed.');
      }
    };
    timer = setTimeout(check, 20000);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [evidencePending, evidenceVisible, eventKey, reference, revision]);

  return <section aria-label="Recordings and attendance" className={section ? '' : 'mt-4 border-t border-background-200 pt-4'}>
    <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-bold">{section === 'attendance' ? 'Attendance' : section === 'transcript' || section === 'analysis' ? 'Transcript & AI analysis' : 'Recordings'}</h3>
      <RecordingButton onClick={refresh} className="inline-flex items-center gap-1 text-xs font-semibold text-primary-700"><RefreshCw size={12} />Refresh details</RecordingButton></div>
    {!data && !error && <p  className="mt-3 text-sm"><LoadingSkeleton label="Loading saved recordings and attendance…" variant="rows" /></p>}
    {error && <p role="alert" className="mt-3 text-sm text-rose-800">{error} <RecordingButton onClick={refresh} className="font-semibold underline">Retry details</RecordingButton></p>}
    {data && <>
      {evidencePending && attendancePaused && <p className="mt-2 text-xs text-foreground-500">Automatic checks have stopped. Use Refresh details to check again.</p>}
      {data.partial && data.media.check?.state !== 'failed' && <p role="alert" className="mt-3 text-sm text-amber-900">Some saved evidence could not be checked. Refresh details to try again.</p>}
      <div hidden={Boolean(section && section !== 'recordings')}>
      {data.media.check?.state === 'failed' && <p role="alert" className="mt-3 text-xs text-amber-900">The latest recording check failed. These are the last saved parts; additional parts could not be checked. Use Refresh calendars to request another check.</p>}
      {!data.media.recordings.length && <p className="mt-3 text-xs text-foreground-600">{recordingLabel(data.media)}{data.media.check?.state === 'complete' && data.media.check.reason === 'no-recordings-returned' ? '. This does not prove the meeting was not recorded. Use Refresh calendars to request another check.' : ''}</p>}
      {data.media.recordings.length > 0 && <p className="mt-3 text-xs text-foreground-600">{data.media.recordings.length} recording {data.media.recordings.length === 1 ? 'part' : 'parts'}{recordedSeconds(data.media.recordings) > 0 && ` · ${durationLabel(recordedSeconds(data.media.recordings))} recorded in total`}. All saved parts are listed below. Recording and attendance times are shown in {timeZone}.</p>}
      <ul className="mt-3 space-y-3">{data.media.recordings.map((file, index) => {
        const duration = file.startsAt && file.endsAt ? (Date.parse(file.endsAt) - Date.parse(file.startsAt)) / 1000 : null;
        return <li key={file.id} className={`${detailsStyles.card} rounded-xl border border-background-200 bg-white p-3 shadow-sm`}>
          <div className="flex flex-wrap items-center justify-between gap-2"><span className="text-sm font-semibold">Recording {index + 1}</span>
            <span className={`rounded-full px-2 py-1 text-[10px] font-semibold ${file.state === 'ready' ? `${detailsStyles.ready} bg-emerald-50 text-emerald-800` : 'bg-amber-50 text-amber-800'}`}>{file.state === 'ready' ? 'Ready' : recordingLabels[file.state]}</span></div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-foreground-500">{duration !== null && duration > 0 && <span>{durationLabel(duration)} recorded</span>}
            {file.source === 'microsoft' && <span>SharePoint recording</span>}</div>
          {file.startsAt && file.endsAt && duration !== null && duration > 0 && <p className="mt-2 break-words text-[11px] leading-5 text-foreground-600">Microsoft recording times: {stamp(file.startsAt)} – {stamp(file.endsAt)}</p>}
          {file.state === 'ready' && <div className="mt-3 flex flex-wrap gap-2">
            <RecordingButton aria-label={`Play recording ${index + 1}`} aria-pressed={playing === file.id} disabled={preparing && playing === file.id} className={`${detailsStyles.secondary} inline-flex items-center gap-1.5 rounded-lg border border-primary-200 px-3 py-2 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:opacity-50`} onClick={() => void play(file.id)}><Play size={13} />Play</RecordingButton>
            <RecordingAnchor variant="primary" aria-label={`Download recording ${index + 1}`} className={`${detailsStyles.primary} inline-flex items-center gap-1.5 rounded-lg bg-primary-600 px-3 py-2 text-xs font-semibold text-white hover:bg-primary-700`} href={coachingRecordingUrl(data.eventKey, file.id, false, playback?.reference ?? reference)} target="_blank" rel="noopener noreferrer"><Download size={13} />Download</RecordingAnchor>
          </div>}
        </li>;
      })}</ul>
      {playing && data.media.recordings.some(file => file.id === playing && file.state === 'ready') && <div className="mt-4">
        {preparing && <p role="status" className="text-sm">Preparing recording…</p>}
        {playback?.kind === 'bunny' && (!section || section === 'recordings') && <iframe key={playback.attempt}
          title="Coaching recording player" src={playback.url} className="aspect-video w-full rounded-lg border-0 bg-black"
          allow="autoplay; encrypted-media; picture-in-picture" allowFullScreen referrerPolicy="strict-origin-when-cross-origin" />}
        {playback && playback.kind !== 'bunny' && <video ref={video} key={playback.attempt} aria-label="Coaching recording player" className="aspect-video w-full rounded-lg bg-black" controls autoPlay={!section || section === 'recordings'} preload="metadata"
          src={playback.url}
          onErrorCapture={event => { if ((event.target as HTMLElement).tagName === 'TRACK') setCaptionError(true); }}
          onError={event => { if (event.target === event.currentTarget) setPlayError('This recording could not be played. Retry playback to reload the video.'); }}>
          <track key={captionRetry} kind="captions" label="English" srcLang="en" default
            src={`${playback.url}&format=captions&captionRetry=${captionRetry}`}
            onError={() => setCaptionError(true)} onLoad={() => setCaptionError(false)} />
        </video>}
        {playback && playback.kind !== 'bunny' && <PictureInPictureButton getVideo={() => video.current} />}
        {playback && captionError && <p role="status" className="mt-2 text-sm leading-relaxed text-foreground-600">
          English captions are not available yet. You can continue watching.{' '}
          <RecordingButton type="button" className="min-h-11 rounded-md px-2 font-semibold text-primary-700 underline focus-visible:outline focus-visible:outline-2"
            onClick={() => { setCaptionError(false); setCaptionRetry(value => value + 1); }}>Retry captions</RecordingButton>
        </p>}
        {playError && <p role="alert" className="mt-2 text-sm text-rose-800">{playError} <RecordingButton className="font-semibold underline" onClick={() => void play(playing)}>Retry playback</RecordingButton></p>}
      </div>}
      </div>
      <div hidden={Boolean(section && section !== 'attendance')}>
      {!section && <h3 className="mt-6 border-t border-background-200 pt-4 text-sm font-bold">Attendance</h3>}
      {data.attendance.source === 'coaching-session' && <p className="mt-1 text-xs text-foreground-500">From the saved Coaching Session attendance report.</p>}
      {data.attendance.state === 'available' && reference && <RecordingAnchor className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-primary-700" href={coachingEvidenceUrl(data.eventKey, 'attendance', reference)}><Download size={12} />Download attendance</RecordingAnchor>}
      {data.attendance.state === 'pending' && <p className="mt-2 text-sm text-foreground-600">The attendance report is not available yet. Attendance remains pending.</p>}
      {data.attendance.state === 'unavailable' && <p role="alert" className="mt-2 text-sm text-amber-900">Saved attendance could not be loaded. No absence is inferred.</p>}
      {data.attendance.state === 'available' && <div className="mt-2 overflow-x-auto">
        <table className="w-full text-left text-xs"><caption className="sr-only">Saved meeting attendance</caption>
          <thead><tr className="border-b border-background-200"><th className="py-2 pr-3">Participant</th><th className="py-2 pr-3">Role</th><th className="py-2 pr-3">Status</th><th className="py-2">Time present</th></tr></thead>
          <tbody>{data.attendance.rows.map((row, index) => <tr key={`${row.email || row.name}:${index}`} className="border-b border-background-100">
            <td className="max-w-40 break-words py-2 pr-3">{row.name || row.displayName || row.email || 'Unidentified participant'}</td><td className="py-2 pr-3">{row.role || '—'}</td>
            <td className="py-2 pr-3">{row.status || 'pending'}</td><td className="py-2">
              <span>{row.totalAttendanceSeconds == null ? '—' : durationLabel(row.totalAttendanceSeconds)}</span>
              {row.firstJoinedAt && <span className="mt-1 block text-[10px] text-foreground-500">First joined: {stamp(row.firstJoinedAt)}</span>}
              {row.lastLeftAt && <span className="block text-[10px] text-foreground-500">Last left: {stamp(row.lastLeftAt)}</span>}
              {firstRecording !== null && row.firstJoinedAt && firstRecording > Date.parse(row.firstJoinedAt) && <span className="mt-1 block text-[10px] text-primary-700">First recording starts {durationLabel(Math.round((firstRecording - Date.parse(row.firstJoinedAt)) / 1000))} after this participant joined.</span>}
            </td>
          </tr>)}</tbody></table>
        {!data.attendance.rows.length && <p className="mt-2 text-sm">No participant rows are available in the saved report.</p>}
      </div>}
      </div>
      <div hidden={Boolean(section && section !== 'transcript' && section !== 'analysis')}>
      <SavedMeetingEvidence key={`${data.eventKey}:${reference ?? ''}:${revision}`} evidence={data.evidence} eventKey={data.eventKey} reference={reference} category={category} onPreviewChange={onPreviewChange} activeTab={activeTab} onTabChange={onTabChange} />
      {analysisContext && <div className="mt-5 border-t border-background-200 pt-4">
        <RecordingButton className="text-xs font-semibold text-primary-700 underline" aria-expanded={showTypeReview} onClick={() => setShowTypeReview(value => !value)}>{showTypeReview ? 'Close optional meeting type check' : 'Optional meeting type check'}</RecordingButton>
        {showTypeReview && <QualitySuggestion key={`${eventKey}:${analysisContext}`} eventKey={analysisEventKey || eventKey} context={analysisContext} />}
      </div>}
      </div>
    </>}
  </section>;
}
