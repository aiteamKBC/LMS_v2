import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { useCoachIdentity } from '@/hooks/useCoachIdentity';
import { roleNavMap } from '@/mocks/navigation';
import { readUnmatchedAttendance, linkUnmatchedParticipant, type ReviewSession, type ReviewInbox } from '@/features/coach/attendance/api/unmatchedAttendance';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { invalidateCachedResource } from '@/api/cachedRequest';
import { AppIcon } from '@/components/feature/AppIcon';
import styles from './unmatchedAttendance.module.css';

const nav = roleNavMap.coach;
const when = (value: string) => new Date(value).toLocaleString('en-GB', { timeZone: 'Europe/London', dateStyle: 'medium', timeStyle: 'short' });

export function UnmatchedAttendanceContent({ enabled, identity }: { enabled: boolean; identity: string }) {
  const [params, setParams] = useSearchParams();
  const query = params.toString();
  const key = `${identity}:${query}`;
  const [state, setState] = useState<{ key: string; data?: ReviewInbox; error?: string }>();
  const [revision, setRevision] = useState(0);
  const current = state?.key === key ? state : undefined;
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setState(undefined);
    readUnmatchedAttendance(query).then(data => { if (active) setState({ key, data }); })
      .catch(error => { if (active) setState({ key, error: error instanceof Error ? error.message : 'Unable to load attendance reviews.' }); });
    return () => { active = false; };
  }, [enabled, query, key, revision]);
  const sessions = current?.data?.session ? [current.data.session] : current?.data?.sessions || [];
  const page = Math.max(1, Number(params.get('page')) || 1);
  const summary = current?.data?.session ? { participants: sessions[0]?.participants.length || 0, sessions: sessions[0]?.participants.length ? 1 : 0 }
    : current?.data?.summary;
  function updateSession(updated: ReviewSession) {
    setState(previous => {
      if (previous?.key !== key || !previous.data) return previous;
      const data = previous.data;
      const old = data.session || data.sessions?.find(item => item.id === updated.id && item.moduleId === updated.moduleId);
      return { ...previous, data: { ...data,
        ...(data.session ? { session: updated } : { sessions: data.sessions?.map(item => item.id === updated.id && item.moduleId === updated.moduleId ? updated : item) }),
        ...(data.summary && old ? { summary: {
          participants: data.summary.participants - old.participants.length + updated.participants.length,
          sessions: data.summary.sessions - Number(old.participants.length > 0) + Number(updated.participants.length > 0),
        } } : {}),
      } };
    });
  }
  return <main className={styles.page}>
    <Link to="/coach/attendance" className={styles.back}><AppIcon name="ri-arrow-left-line" /> Back to attendance</Link>
    <header className={styles.heading}>
      <div className={styles.headingCopy}><span className={styles.headingIcon} aria-hidden="true"><AppIcon name="ri-user-search-line" /></span>
        <div><h1>Unmatched attendance</h1><p>Connect Teams participants to the right learners.</p></div></div>
      {summary && <div className={styles.totals} aria-label="Outstanding attendance reviews">
        <div><strong>{summary.participants}</strong><span>Identities to review</span></div>
        <div><strong>{summary.sessions}</strong><span>{summary.sessions === 1 ? 'Session' : 'Sessions'}</span></div>
      </div>}
    </header>
    <div className={styles.guidance}><span aria-hidden="true"><AppIcon name="ri-shield-check-line" /></span>
      <p><strong>Your learners only.</strong> These identities are confirmed as belonging to your learners in this module. Unconfirmed identities remain with Curriculum for review.</p></div>
    {current?.data?.readOnly && <p role="status" className={styles.guidance}>You are viewing this coach’s workspace in read-only mode.</p>}
    {!enabled && <p role="status">Waiting for your coach workspace…</p>}
    {enabled && !current && <p role="status">Loading attendance reviews…</p>}
    {current?.error && <div role="alert" className={styles.error}>{current.error} <button type="button" onClick={() => setRevision(v => v + 1)}>Try again</button></div>}
    {current?.data && !sessions.length && <div className={styles.empty}><h2>No attendance identities need your review</h2><p>{current.data.hasNext ? 'Check earlier sessions using Next.' : 'No outstanding identities are confirmed as belonging to your learners. Unconfirmed identities remain with Curriculum.'}</p></div>}
    {sessions.map(session => <SessionReview key={`${key}:${session.id}:${session.moduleId}`} session={session}
      readOnly={!!current?.data?.readOnly} onUpdated={updateSession} />)}
    {current?.data && !params.has('seriesId') && <nav className={styles.pagination} aria-label="Attendance review pages">
      <button type="button" disabled={page === 1} onClick={() => setParams({ page: String(page-1) })}>Previous</button>
      <span>Page {page}</span>
      <button type="button" disabled={!current.data.hasNext} onClick={() => setParams({ page: String(page+1) })}>Next</button>
    </nav>}
    {params.has('seriesId') && <Link to="/coach/attendance/unmatched">View all attendance reviews</Link>}
  </main>;
}

function SessionReview({ session: initial, readOnly, onUpdated }: { session: ReviewSession; readOnly: boolean; onUpdated: (session: ReviewSession) => void }) {
  const [session, setSession] = useState(initial);
  const [choices, setChoices] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const saving = useRef(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const refresh = async () => {
    const data = await readUnmatchedAttendance(new URLSearchParams({ seriesId: session.seriesId,
      sessionNumber: String(session.sessionNumber), moduleId: session.moduleId }).toString());
    if (!data.session) throw new Error('The updated session was incomplete. Please refresh.');
    if (mounted.current) { setSession(data.session); setChoices({}); onUpdated(data.session); }
  };
  async function link(index: number) {
    if (saving.current || readOnly || !choices[index]) return;
    saving.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const result = await linkUnmatchedParticipant(session, session.participants[index], Number(choices[index]));
      invalidateLearnerReads();
      invalidateCachedResource('coach-attendance-context');
      invalidateCachedResource('coach-attendance-detail');
      if (!mounted.current) return;
      setNotice(`Identity linked to ${result.learnerName}. ${result.scope === 'session' ? 'Applies to this session only.' : 'Applies across this module.'}`);
      if (result.recalculation !== 'complete') setError('The identity was saved, but attendance reporting still needs to be refreshed. Contact support to review it.');
      await refresh();
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : 'Could not link this identity.');
    } finally { saving.current = false; if (mounted.current) setBusy(false); }
  }
  return <section className={styles.session} aria-label={`Session ${session.sessionNumber} identity review`}>
    <header><div className={styles.sessionHeading}><span className={styles.calendarIcon} aria-hidden="true"><AppIcon name="ri-calendar-event-line" /></span>
      <div><p className={styles.eyebrow}>Session {session.sessionNumber} <span>· {when(session.startsAt)} · UK time</span></p><h2>{session.title}</h2></div></div>
      <span className={styles.count} data-complete={!session.participants.length || undefined}>{session.participants.length ? `${session.participants.length} unmatched` : 'Reviewed'}</span></header>
    {notice && <p role="status" className={styles.success}>{notice}</p>}
    {error && <p role="alert" className={styles.error}>{error}</p>}
    {!session.reportReady && <p>Awaiting a completed Teams attendance report.</p>}
    {!session.participants.length && <p className={styles.success}>No identities belonging to your learners need review in this session.</p>}
    {session.participants.map((person, index) => <div className={styles.person} key={`${person.email}:${person.sourceRecordIds?.join(',')}:${index}`}>
      <div className={styles.identity}><span className={styles.avatar} aria-hidden="true">{(person.name || '?').trim().split(/\s+/).slice(0,2).map(word => word[0]).join('').toUpperCase()}</span>
        <div><span className={styles.fieldLabel}>Teams participant</span><strong>{person.name || 'Unnamed participant'}</strong><p>{person.email || 'No reported email'}</p>
        <small><AppIcon name="ri-time-line" /> {Math.floor(person.seconds/60)}m {person.seconds%60}s in Teams</small>
        {person.identityAmbiguous && <p className={styles.warning}>Similar names need careful review.</p>}</div></div>
      <label className={styles.match}>Match to your learner
        <select aria-label={`Match ${person.email || person.name} to learner`} value={choices[index] || ''} disabled={busy || readOnly || !session.reportReady}
          onChange={event => setChoices(previous => ({ ...previous, [index]: event.target.value }))}>
          <option value="">Choose learner…</option>
          {session.candidates.map(candidate => <option value={candidate.learnerProfileId} key={candidate.learnerProfileId}>{candidate.name} · {candidate.email}</option>)}
        </select>
        <span className={styles.hint}>Your learners assigned to this module</span>
      </label>
      <button type="button" className={styles.primary} disabled={busy || readOnly || !session.reportReady || !choices[index]} onClick={() => void link(index)}><span aria-hidden="true"><AppIcon name="ri-links-line" /></span>{busy ? 'Saving…' : 'Link identity'}</button>
    </div>)}
    <footer className={styles.sessionFooter}><span><AppIcon name="ri-lock-line" /> Links are saved with your review history.</span><button type="button" disabled={busy} onClick={() => {
      if (saving.current) return;
      saving.current = true; setBusy(true); setError('');
      void refresh().catch(reason => { if (mounted.current) setError(reason instanceof Error ? reason.message : 'Could not refresh.'); })
        .finally(() => { saving.current = false; if (mounted.current) setBusy(false); });
    }}>Refresh session</button></footer>
  </section>;
}

export default function UnmatchedAttendancePage() {
  const coach = useCoachIdentity();
  return <WorkspaceShell role="coach" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
    pageTitle="Unmatched attendance" pageSubtitle="Review participant identities" userName={coach.name} userRole="Progress Coach">
    <UnmatchedAttendanceContent enabled={coach.isInitialized && !!coach.email} identity={coach.email || ''} />
  </WorkspaceShell>;
}
