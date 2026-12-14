import { useEffect, useMemo, useState } from 'react';
import { ExternalLink, Video } from 'lucide-react';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { fetchAbsenceReports, type AbsenceReportData, type MissedAttendanceSession } from '@/api/absenceReports';
import { useAuth } from '@/hooks/useAuth';
import AbsenceReportDialog from '@/pages/learner/attendance/components/AbsenceReportDialog';
import AbsenceReportForm from '@/pages/learner/attendance/components/AbsenceReportForm';
import { canonicalWeekRow } from '@/pages/workspace/learner/weeklyPlanPresentation';
import { weeklySessionJoinState } from '@/pages/workspace/learner/weeklySessionState';
import { dateLabel, ukDate, ukTime } from '@/pages/workspace/learner/overviewSchedule';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';

const action = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-[var(--studio-border-strong)] bg-[var(--studio-accent-surface)] px-3 py-2 text-xs font-semibold text-[var(--studio-accent-ink)] disabled:cursor-not-allowed disabled:opacity-50';

export function StudioWeekLiveSession({ week, session, identity, onRecording }: {
  week: CanonicalWeek; session: CanonicalSelectedWeek['liveSession']; identity: StudioLearnerIdentity;
  onRecording?: () => void;
}) {
  const { auth } = useAuth();
  const [now, setNow] = useState(Date.now);
  const [reportMode, setReportMode] = useState<'absence' | 'catch-up' | null>(null);
  const account = auth.account;
  const ownAccount = account?.role === 'learner' && account.subjectType === 'learner'
    && account.learnerType === identity.kind && String(account.subjectId) === identity.id;
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      const current = Date.now();
      setNow(current);
      const start = Date.parse(session?.start ?? '');
      const end = session?.durationMinutes ? start + session.durationMinutes * 60_000 : NaN;
      const boundaries = [start - 60 * 60_000, start, end].filter(time => time > current);
      timer = setTimeout(tick, Math.min(30_000, Math.max(1, Math.min(...boundaries) - current)));
    };
    const refresh = () => { clearTimeout(timer); tick(); };
    tick(); window.addEventListener('focus', refresh);
    return () => { clearTimeout(timer); window.removeEventListener('focus', refresh); };
  }, [session?.start, session?.durationMinutes]);

  const row = canonicalWeekRow(week, session);
  if (!session || row.kind !== 'session') return null;
  const validStart = Number.isFinite(Date.parse(session.start));
  const { state, canJoin } = weeklySessionJoinState(row, now, session.sessionState === 'cancelled' ? 'cancelled' : undefined);
  const attend = ownAccount && validStart && canJoin && Boolean(session.joinUrl);
  const catchup = state === 'missed' || state === 'unmarked';
  const help = !ownAccount ? 'Preview is read-only.' : state === 'cancelled' ? 'This session is cancelled.'
    : !validStart ? 'Session time is not available yet.' : catchup ? 'This session has ended. Book a catch-up session to arrange your recovery.'
    : !session.joinUrl ? 'A joining link is not available yet.'
    : state === 'upcoming' && !canJoin ? 'Attend opens 1 hour before the session starts.'
    : !canJoin ? 'This session has ended or attendance is already recorded.' : 'Attend is available now.';

  return <section aria-label="Weekly live session" className="mt-4 rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] px-4 py-3">
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
    <div className="min-w-0">
    <div className="mb-1 flex items-center gap-2 text-xs font-semibold text-[var(--studio-accent-ink)]"><Video size={16} aria-hidden="true" />Live session</div>
    <h3 className="text-sm font-semibold">{session.title}</h3>
    <p className="!mt-1 text-xs text-[var(--studio-text-muted)]">{validStart ? `${dateLabel(ukDate(session.start))} · ${ukTime(session.start)}${session.endTime ? ` – ${session.endTime}` : ''} (UK time)` : 'Time to be confirmed'}</p>
    </div>
    <div className="flex shrink-0 flex-wrap gap-2 sm:justify-end">
      {onRecording && <button type="button" className={action} onClick={onRecording}>Watch recording</button>}
      {attend ? <a className={action} href={session.joinUrl!} target="_blank" rel="noopener noreferrer">Attend<ExternalLink size={13} aria-hidden="true" /></a>
        : <button type="button" className={action} disabled title={help}>Attend<ExternalLink size={13} aria-hidden="true" /></button>}
      <button type="button" className={action} disabled={!ownAccount || state === 'cancelled' || state === 'attended'} onClick={() => setReportMode(catchup ? 'catch-up' : 'absence')}>{catchup ? 'Book Catchup Session' : 'Authorised absence'}</button>
    </div>
    </div>
    <p className="!mt-2 text-xs text-[var(--studio-text-muted)]">{help}</p>
    {reportMode && ownAccount && <AbsenceReportDialog title={reportMode === 'catch-up' ? 'Book Catchup Session' : 'Report Absence'} onClose={() => setReportMode(null)}>
      <SessionAbsence identity={identity} session={session} mode={reportMode} onClose={() => setReportMode(null)} />
    </AbsenceReportDialog>}
  </section>;
}

/** Resolve the exact canonical occurrence from the same eligible register as Tab View. */
function SessionAbsence({ identity, session, mode, onClose }: {
  identity: StudioLearnerIdentity; session: NonNullable<CanonicalSelectedWeek['liveSession']>; mode: 'absence' | 'catch-up'; onClose: () => void;
}) {
  const [match, setMatch] = useState<MissedAttendanceSession | null>(null);
  const [data, setData] = useState<AbsenceReportData | null>(null);
  const initialRead = useMemo(() => data ? { kind: identity.kind, learnerId: identity.id, data } : undefined, [data, identity.kind, identity.id]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let cancelled = false;
    setLoading(true); setError(''); setMatch(null); setData(null);
    fetchAbsenceReports(identity.kind, identity.id).then(data => {
      if (cancelled) return;
      setData(data);
      const matches = data.missedSessions.filter(item => item.dateIso === session.date
        && (item.sessionId === session.id || item.sessionId === `teams:${session.id}`));
      setMatch(matches.length === 1 ? matches[0] : null);
    }).catch(failure => { if (!cancelled) setError(failure instanceof Error ? failure.message : 'Could not load absence eligibility.'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [identity.kind, identity.id, session.id, session.date, revision]);
  if (loading) return <p role="status" className="p-4 text-sm">{mode === 'catch-up' ? 'Loading catch-up options…' : 'Loading absence options…'}</p>;
  if (error) return <div role="alert" className="p-4 text-sm"><p>{error}</p><button className={`${action} mt-3`} onClick={() => setRevision(value => value + 1)}>Try again</button></div>;
  if (!match) return <p role="status" className="p-4 text-sm">This session is not currently available for an absence report.</p>;
  return <AbsenceReportForm initialRead={initialRead} initialRecoveryMethod={mode === 'catch-up' ? 'catch-up' : undefined} preselectMatch={{ id: match.id, dateIso: match.dateIso, title: match.title }} onCancel={onClose} showGuidance={false} showHistory={mode !== 'catch-up'} compact />;
}
