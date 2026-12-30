import { useId, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, ChevronDown, Clock3, FileText, ListChecks, Play, Video, VideoOff } from 'lucide-react';
import type { HubEvidence } from './contracts';
import type { Session } from './liveData';
import { useHubQuery } from './location';
import { rubrics } from './previewData';
import { Badge } from './ui';
import css from './SessionDetail.module.css';

export function ManagerMoments({ session, cues, hasTranscript, jump, playback }: {
  playback?: { player: ReactNode; positive: ReactNode; quote: (cue: HubEvidence) => ReactNode };
  session: Session;
  cues: HubEvidence[];
  hasTranscript: boolean;
  jump: (id: string) => void;
}) {
  const { href, inspectionNav } = useHubQuery();
  const recordingNote = useId();
  const [negative, setNegative] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const criteria = session.answers.filter(answer => !negative || answer.rag === 'red');
  const speakers = [...new Set(cues.map(cue => cue.speaker?.trim() || '').filter(Boolean))];
  const redCount = session.answers.filter(answer => answer.rag === 'red').length;

  return <div className={css.managerMoments}>
    <aside className={css.momentsSources} aria-label="Meeting sources">
      {playback?.player ?? <section className={css.momentsSourceCard}>
        <header><Video size={19} aria-hidden="true" /><h3>Meeting recording</h3></header>
        <div className={css.momentsRecordingState}>
          <span className={css.momentsVideoIcon}><VideoOff size={28} aria-hidden="true" /></span>
          <strong>Playback unavailable</strong>
          <p id={recordingNote}>The meeting recording cannot be played in this view yet.</p>
          <button type="button" disabled aria-describedby={recordingNote}>
            <Play size={16} aria-hidden="true" />Play meeting recording
          </button>
        </div>
        <p className={css.momentsSourceNote}>You can still read the available transcript passages in this report.</p>
      </section>}
      <section className={css.momentsSourceCard}>
        <header><FileText size={19} aria-hidden="true" /><h3>Meeting transcript</h3></header>
        <div className={css.momentsTranscriptLink}>
          <strong>{cues.length} passage{cues.length === 1 ? '' : 's'} available</strong>
          <p>{hasTranscript ? 'Read the available meeting transcript and search by speaker, words or time.'
            : 'Read the time-stamped excerpts cited in this report.'}</p>
          <Link {...inspectionNav} to={href({ detail: 'transcript' })}>Open transcript<ArrowUpRight size={16} aria-hidden="true" /></Link>
        </div>
      </section>
    </aside>

    <section className={css.momentsMain} aria-label="Meeting moments">
      <div className={css.momentsHeading}>
        <span><ListChecks size={21} aria-hidden="true" /></span>
        <div><h3>Meeting moments</h3><p>{!playback && 'Evidence grouped by criterion. '}Check the original words and context before making a judgement.</p></div>
      </div>
      <div className={css.momentsFilters} aria-label="Filter meeting moments">
        {[false, true].map(value => <button key={String(value)} type="button"
          aria-pressed={negative === value} onClick={() => setNegative(value)}>
          {value ? 'Negative moments' : playback ? 'Positive moments' : 'Criteria moments'}
          {(value || !playback) && <span aria-hidden="true">{value ? redCount : session.answers.length}</span>}
        </button>)}
      </div>
      {negative && <p className={css.momentsFilterNote}>Red criteria only. Missing evidence does not establish a negative incident.</p>}

      <div className={css.momentsCriteria}>
        {playback && !negative ? playback.positive : <>
        {criteria.map(answer => {
          const definition = rubrics[session.kind].criteria.find(criterion => criterion.id === answer.id);
          const evidence = answer.evidence.filter(cue => cue.sessionId === session.id && cue.timestamp);
          const label = answer.label || definition?.label || 'Criterion';
          const isExpanded = expanded.has(answer.id);
          const evidenceId = `${recordingNote}-${answer.id}-evidence`;
          return <article key={answer.id} className={css.momentsCriterion}>
            <header>
              <h4>{label}</h4>
              <Badge tone={answer.rag}>{answer.status}</Badge>
            </header>
            <div className={css.momentsEvidence}>
              {evidence.length && playback ? evidence.map(playback.quote) : evidence.length ? <>
                <button type="button" className={css.momentsDisclosure}
                  aria-expanded={isExpanded} aria-controls={evidenceId}
                  aria-label={`${isExpanded ? 'Hide' : 'Show'} ${evidence.length} transcript excerpt${evidence.length === 1 ? '' : 's'} for ${label}`}
                  onClick={() => setExpanded(current => {
                    const next = new Set(current);
                    if (next.has(answer.id)) next.delete(answer.id);
                    else next.add(answer.id);
                    return next;
                  })}>
                  <FileText size={16} aria-hidden="true" />
                  <span>{evidence.length} transcript excerpt{evidence.length === 1 ? '' : 's'}</span>
                  <small>{isExpanded ? 'Hide' : 'Show'}</small>
                  <ChevronDown size={17} aria-hidden="true" />
                </button>
                <div id={evidenceId} className={css.momentsEvidenceList} hidden={!isExpanded}>
                {evidence.map(cue => {
                  const speaker = cue.speaker?.trim() || '';
                  return <blockquote key={cue.id} className={`${css.momentsQuote} ${css.transcriptSpeaker}`}
                    data-speaker-tone={speaker ? speakers.indexOf(speaker) % 8 : 'unknown'}>
                    <div className={css.momentsQuoteMeta}>
                      <strong>{speaker || 'Speaker unavailable'}</strong>
                      <span><Clock3 size={14} aria-hidden="true" />{cue.timestamp}</span>
                    </div>
                    <p>{cue.text}</p>
                    <button type="button" onClick={() => jump(cue.id)}>
                      <FileText size={14} aria-hidden="true" />Transcript<ArrowUpRight size={14} aria-hidden="true" />
                    </button>
                  </blockquote>;
                })}
                </div>
              </> : <p className={css.momentsNoEvidence}><Clock3 size={17} aria-hidden="true" />No time-stamped passage for this criterion.</p>}
            </div>
          </article>;
        })}
        {!criteria.length && <p className={css.momentsEmpty} role="status">{negative
          ? 'No red criteria in this report.' : 'No criteria evidence is available in this report.'}</p>}
        </>}
      </div>
    </section>
  </div>;
}
