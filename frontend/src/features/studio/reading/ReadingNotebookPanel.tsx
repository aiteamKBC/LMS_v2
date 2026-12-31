import { useEffect, useId, useRef, useState } from 'react';
import type { ReadingRoomDraft } from './readingRoomMemory';
import { Download, PencilLine, Quote, RotateCcw, Save, Trash2 } from 'lucide-react';
import { READING_NOTE_MAX_LENGTH, type ReadingNote, type ReadingNoteAnchor } from '@/api/readingWorkspaces';
import { READING_HIGHLIGHT_COLOURS, readingHighlightColourHex, type ReadingHighlightColour } from '@/pages/learner/video-watch/readingAccessibility';
import { formatSystemTimestamp } from '@/lib/format';
import { createReadingNote, type ReadingNotebook } from './useReadingNotebook';
import styles from './studioReading.module.css';

function downloadNotes(title: string, weekName: string, notes: ReadingNote[]) {
  const body = notes.map(note => [
    `Week Name: ${weekName.trim() || 'Not available'}`,
    `Note Name: ${note.text}`,
    `Date: ${(note.updatedAt && formatSystemTimestamp(note.updatedAt)) || 'Not available'}`,
  ].filter(Boolean).join('\n')).join('\n\n---\n\n');
  const blob = new Blob([`${body}\n`], { type: 'text/plain;charset=utf-8' });
  const href = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = href;
  anchor.download = `${title.replace(/[^a-z0-9-_]+/gi, '-').replace(/^-|-$/g, '') || 'reading'}-notes.txt`;
  anchor.click();
  URL.revokeObjectURL(href);
}

export function ReadingNotebookPanel({ notebook, title, weekName, passage, passageAnchor, onUseSelection, onClearPassage, memory }: {
  notebook: ReadingNotebook;
  title: string;
  weekName: string;
  passage: string;
  passageAnchor?: ReadingNoteAnchor;
  onUseSelection: () => void;
  onClearPassage: () => void;
  memory?: ReadingRoomDraft;
}) {
  const id = useId();
  const [draft, setDraft] = useState(memory?.editor?.draft ?? '');
  const [colour, setColour] = useState<ReadingHighlightColour>(memory?.editor?.colour ?? 'yellow');
  const [editing, setEditing] = useState<ReadingNote | null>(memory?.editor?.editing ?? null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const pending = useRef<ReadingNote[] | null>(memory?.editor?.pending ?? null);
  const editor = useRef({ draft, colour, editing });
  editor.current = { draft, colour, editing };
  useEffect(() => () => { if (memory) memory.editor = { ...editor.current, pending: pending.current }; }, [memory]);
  const { status, notes, message } = notebook;
  const busy = status === 'saving';

  if (status === 'private') {
    return <p className={styles.panelLead}>Reading notes are private to the learner. This preview cannot open or change them.</p>;
  }
  if (status === 'loading') return <p className={styles.panelLead} role="status">Loading your notes…</p>;
  if (status === 'load-error') {
    return (
      <div className={styles.notice} role="alert">
        <p>{message}</p>
        <button type="button" className={styles.outlineButton} onClick={notebook.retry}><RotateCcw aria-hidden="true" />Try again</button>
      </div>
    );
  }

  const commit = async (next: ReadingNote[]) => {
    pending.current = next;
    const ok = await notebook.save(next);
    if (ok) pending.current = null;
    return ok;
  };

  const submit = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    const next = editing
      ? notes.map(note => note.id === editing.id ? { ...note, text, colour } : note)
      : [...notes, { ...createReadingNote(text, passage), colour, ...(passageAnchor ? { anchor: passageAnchor } : {}) }];
    if (await commit(next)) {
      setDraft(''); setEditing(null);
      if (!editing) onClearPassage();
    }
  };

  const remove = async (noteId: string) => {
    setConfirmDelete(null);
    await commit(notes.filter(note => note.id !== noteId));
    if (editing?.id === noteId) { setEditing(null); setDraft(''); }
  };

  const statusText = status === 'saving' ? 'Saving…'
    : status === 'saved' ? 'All notes saved'
    : status === 'ready' ? (notes.length ? 'Notes restored from your last visit' : 'Notes are private to you')
    : '';

  return (
    <div className={styles.notebook}>
      <section aria-labelledby={`${id}-passage`}>
        <h3 id={`${id}-passage`} className={styles.fieldHeading}><Quote aria-hidden="true" />Selected passage</h3>
        {passage
          ? <blockquote className={styles.passage} style={{ backgroundColor: readingHighlightColourHex(colour), color: '#111827' }}>{passage}</blockquote>
          : <p className={styles.panelHint}>Select text in the reading, then choose “Use selected text”.</p>}
        <div className={styles.inlineActions}>
          <button type="button" className={styles.chipButton} onMouseDown={event => event.preventDefault()} onClick={onUseSelection}>Use selected text</button>
          {passage && <button type="button" className={styles.textButton} onClick={onClearPassage}>Clear</button>}
        </div>
      </section>

      <label className={styles.field} htmlFor={`${id}-note`}>
        <span className={styles.fieldHeading}><PencilLine aria-hidden="true" />{editing ? 'Edit note' : 'Add a note'}</span>
        <textarea id={`${id}-note`} rows={4} maxLength={READING_NOTE_MAX_LENGTH} value={draft}
          onChange={event => setDraft(event.target.value)} placeholder="Key takeaway, question or next step…" />
        <small className={styles.counter} aria-live="polite">{draft.length} / {READING_NOTE_MAX_LENGTH}</small>
      </label>
      <fieldset className="flex flex-wrap gap-3" disabled={busy}>
        <legend className="mb-2 text-sm font-semibold">Note colour</legend>
        {(Object.keys(READING_HIGHLIGHT_COLOURS) as ReadingHighlightColour[]).map(value => <label key={value} className="inline-flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border border-[var(--studio-border)] px-3 py-2 text-sm">
          <input type="radio" name={`${id}-colour`} value={value} checked={colour === value} onChange={() => setColour(value)} />
          <span className="h-4 w-4 rounded-full border border-black/15" style={{ backgroundColor: readingHighlightColourHex(value) }} aria-hidden="true" />
          {READING_HIGHLIGHT_COLOURS[value].label}
        </label>)}
      </fieldset>
      <div className={styles.inlineActions}>
        <button type="button" className={styles.primaryButton} onClick={() => void submit()} disabled={!draft.trim() || busy}>
          <Save aria-hidden="true" />{editing ? 'Update note' : 'Save note'}
        </button>
        {editing && <button type="button" className={styles.textButton} onClick={() => { setEditing(null); setDraft(''); }}>Cancel</button>}
        {notes.length > 0 && (
          <button type="button" className={styles.outlineButton} onClick={() => downloadNotes(title, weekName, notes)}>
            <Download aria-hidden="true" />Download my notes
          </button>
        )}
      </div>

      <div className={styles.saveState} data-state={status} aria-live="polite">
        {statusText && <span>{statusText}</span>}
        {status === 'save-error' && (
          <span role="alert">{message}{' '}
            <button type="button" className={styles.textButton} disabled={!pending.current}
              onClick={() => pending.current && void commit(pending.current)}>Retry</button>
          </span>
        )}
        {status === 'conflict' && (
          <span role="alert">{message}{' '}
            <button type="button" className={styles.textButton} onClick={notebook.acceptLatest}>Load latest notes</button>
            {draft.trim() && ' Your unsaved text is kept here.'}
          </span>
        )}
      </div>

      {notes.length > 0 && (
        <ol className={styles.noteList} aria-label="Saved notes">
          {notes.map(note => (
            <li key={note.id}>
              {note.passage && <blockquote className={styles.passage} style={note.colour ? { backgroundColor: readingHighlightColourHex(note.colour), color: '#111827' } : undefined}>{note.passage}</blockquote>}
              <p>{note.text}</p>
              <div className={styles.noteMeta}>
                {note.updatedAt && <time dateTime={note.updatedAt}>{formatSystemTimestamp(note.updatedAt)}</time>}
                {confirmDelete === note.id ? (
                  <span className={styles.inlineActions}>
                    Delete this note?
                    <button type="button" className={styles.textButton} disabled={busy} onClick={() => void remove(note.id)}>Delete</button>
                    <button type="button" className={styles.textButton} onClick={() => setConfirmDelete(null)}>Keep</button>
                  </span>
                ) : (
                  <span className={styles.inlineActions}>
                    <button type="button" className={styles.textButton} disabled={busy}
                      onClick={() => { setEditing(note); setDraft(note.text); setColour(note.colour ?? 'yellow'); }}>Edit</button>
                    <button type="button" className={styles.textButton} disabled={busy} aria-label={`Delete note: ${note.text.slice(0, 40)}`}
                      onClick={() => setConfirmDelete(note.id)}><Trash2 aria-hidden="true" />Delete</button>
                  </span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
