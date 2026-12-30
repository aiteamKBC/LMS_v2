import type { RefObject } from 'react';
import { Clock3, Search, UserRound } from 'lucide-react';
import type { HubEvidence } from './contracts';
import css from './SessionDetail.module.css';

const speakerName = (cue: HubEvidence) => cue.speaker?.trim() || '';
const initials = (name: string) => {
  const parts = name.split(/\s+/);
  return [parts[0], parts.length > 1 ? parts.at(-1) : '']
    .map(part => Array.from(part || '')[0] || '').join('').toLocaleUpperCase();
};

export function ManagerTranscript({ cues, results, query, onQueryChange, selected, selectedRef }: {
  cues: HubEvidence[];
  results: HubEvidence[];
  query: string;
  onQueryChange: (value: string) => void;
  selected?: string;
  selectedRef: RefObject<HTMLElement | null>;
}) {
  // Use the full source list so searching never changes a speaker's colour.
  const speakers = [...new Set(cues.map(speakerName))];
  const namedSpeakers = speakers.filter(Boolean);
  const tone = (name: string) => name ? namedSpeakers.indexOf(name) % 8 : 'unknown';

  return <div className={css.managerTranscript}>
    <div className={css.transcriptTools}>
      <label className={css.transcriptSearch}>
        <Search size={18} aria-hidden="true" />
        <input type="search" aria-label="Search transcript" placeholder="Search by speaker, words or time…"
          value={query} onChange={event => onQueryChange(event.target.value)} />
      </label>
      <span className={css.transcriptCount} role="status">
        {query.trim() ? `${results.length} of ${cues.length} passages` : `${cues.length} passage${cues.length === 1 ? '' : 's'}`}
      </span>
    </div>
    {!!speakers.length && <div className={css.transcriptLegend}>
      <span>Speakers</span>
      <ul aria-label="Transcript speakers">
        {speakers.map(name => <li key={name} className={css.transcriptSpeaker} data-speaker-tone={tone(name)}>
          <span aria-hidden="true" />{name || 'Speaker unavailable'}
        </li>)}
      </ul>
    </div>}
    <div className={css.transcriptPassages}>
      {results.map(cue => {
        const name = speakerName(cue);
        return <article key={cue.id} className={`${css.transcriptPassage} ${css.transcriptSpeaker}`}
          data-speaker-tone={tone(name)} data-selected={selected === cue.id}
          ref={selected === cue.id ? selectedRef : undefined}>
          <span className={css.speakerAvatar} aria-hidden="true">
            {name ? initials(name) : <UserRound size={18} />}
          </span>
          <div className={css.transcriptPassageBody}>
            <header className={css.transcriptPassageHead}>
              <strong>{name || 'Speaker unavailable'}</strong>
              <span className={css.transcriptTime}><Clock3 size={14} aria-hidden="true" />{cue.timestamp}</span>
            </header>
            <p>{cue.text}</p>
          </div>
        </article>;
      })}
      {!results.length && <p className={css.transcriptEmpty} role="status">
        {cues.length ? 'No matching passages.' : 'No transcript passages available in this report.'}
      </p>}
    </div>
  </div>;
}
