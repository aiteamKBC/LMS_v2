import { useEffect, useState } from 'react';
import type { ReadingPreferences } from '@/pages/learner/video-watch/readingAccessibility';
import type { useReadingWorkspace, ReadingNote } from './useReadingWorkspace';
import styles from './StudioActivity.module.css';
import { readingEditorDrafts, updateReadingDraftWarning } from './readingDraftMemory';

export function StudioReaderTools({ preferences, onChange, onRead, speaking, onStop, onSave, onHighlight, onClear, saved, notebook, preview }: {
  preferences: ReadingPreferences; onChange: (value: ReadingPreferences) => void; onRead: () => void; speaking: boolean;
  onStop: () => void; onSave: () => void; onHighlight: () => void; onClear: () => void; saved: boolean;
  notebook: ReturnType<typeof useReadingWorkspace>; preview: boolean;
}) {
  const [draft, setDraft] = useState(() => preview ? '' : readingEditorDrafts.get(notebook.scope)?.note || '');
  const [quote, setQuote] = useState(() => preview ? '' : readingEditorDrafts.get(notebook.scope)?.quote || '');
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [older, setOlder] = useState<ReadingNote[] | null>(null);
  const [historyError, setHistoryError] = useState('');
  useEffect(() => {
    if (preview) return;
    if (draft || quote) readingEditorDrafts.set(notebook.scope, { note: draft, quote });
    else readingEditorDrafts.delete(notebook.scope);
    updateReadingDraftWarning();
  }, [notebook.scope, preview, draft, quote]);
  useEffect(() => {
    const synth = window.speechSynthesis;
    const refresh = () => setVoices(synth?.getVoices?.() || []);
    refresh(); synth?.addEventListener?.('voiceschanged', refresh);
    return () => synth?.removeEventListener?.('voiceschanged', refresh);
  }, []);
  const patch = (next: Partial<ReadingPreferences>) => onChange({ ...preferences, ...next });
  return <>
    <section className={styles.comfortPanel} aria-label="Reading accessibility tools"><h3>Make reading comfortable</h3>
      <label>Text size <output>{preferences.fontSize} px</output><input aria-label="Text size" type="range" min={12} max={30} value={preferences.fontSize} onChange={event => patch({ fontSize: Number(event.target.value) })} /></label>
      <label>Typeface<select aria-label="Reading font" value={preferences.font} onChange={event => patch({ font: event.target.value as ReadingPreferences['font'] })}><option value="default">Default font</option><option value="sans">Clear sans serif</option><option value="dyslexia">Dyslexia-friendly</option></select></label>
      <label>Text colour<select value={preferences.textColour || 'ink'} disabled={preferences.colourMode === 'dark' || preferences.colourMode === 'monochrome'} onChange={event => patch({ textColour: event.target.value as ReadingPreferences['textColour'] })}><option value="ink">Charcoal</option><option value="navy">Navy</option><option value="teal">Deep teal</option></select></label>
      <label>Page colour<select aria-label="Reading colour mode" value={preferences.colourMode} onChange={event => patch({ colourMode: event.target.value as ReadingPreferences['colourMode'] })}><option value="paper">White paper</option><option value="cream">Warm cream</option><option value="monochrome">Black &amp; white</option><option value="dark">Dark</option></select></label>
      <label>Line spacing<select value={preferences.lineHeight} onChange={event => patch({ lineHeight: Number(event.target.value) })}>{[1.5, 1.7, 1.9, 2.1].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <label>Letter spacing<select value={preferences.letterSpacing} onChange={event => patch({ letterSpacing: Number(event.target.value) })}>{[0, .05, .1].map(value => <option key={value} value={value}>{value ? `${value}em` : 'Standard'}</option>)}</select></label>
      <label><input type="checkbox" checked={!!preferences.focusParagraph} onChange={event => { onStop(); patch({ focusParagraph: event.target.checked }); }} /> Focus on the current paragraph</label>
      <label><input type="checkbox" checked={preferences.ruler} onChange={event => patch({ ruler: event.target.checked })} /> Reading ruler</label>
      <div className={styles.toolActions}><button type="button" onClick={() => patch({ font: 'sans', colourMode: 'cream', lineHeight: 2.1, letterSpacing: .05 })}>Try dyslexia-friendly spacing</button></div>
      <h3 style={{ marginTop: 23 }}>Listen as you read</h3>
      <label>Voice<select value={preferences.voiceURI || ''} onChange={event => patch({ voiceURI: event.target.value })}><option value="">Device default</option>{voices.map(voice => <option key={voice.voiceURI} value={voice.voiceURI}>{voice.name}</option>)}</select></label>
      <label>Speed<select value={preferences.speechRate || .95} onChange={event => patch({ speechRate: Number(event.target.value) })}>{[.6, .8, .95, 1, 1.2, 1.4].map(rate => <option key={rate} value={rate}>{rate}×</option>)}</select></label>
      <div className={styles.toolActions}><button type="button" aria-pressed={speaking} onClick={onRead}>{speaking ? 'Stop reading' : 'Read aloud'}</button><button type="button" onClick={onHighlight} onMouseDown={event => event.preventDefault()}>Highlight selection</button><button type="button" onClick={onClear} onMouseDown={event => event.preventDefault()}>Clear selected highlight</button></div>
      <label>Highlight colour<select value={preferences.highlightColour} onChange={event => patch({ highlightColour: event.target.value as ReadingPreferences['highlightColour'] })}><option value="yellow">Yellow</option><option value="green">Green</option><option value="pink">Pink</option></select></label>
      <div className={styles.toolActions}><button type="button" onClick={onSave} disabled={notebook.saving}>{saved ? 'Highlights saved' : 'Save highlights'}</button></div>
      <p>Highlights stay on this device. {preview ? 'Preview preferences and notes do not update an account.' : 'Save the notebook to keep notes and preferences in your account.'}</p>
    </section>
    <section className={styles.comfortPanel} aria-label="Your reading notebook"><h3>Your reading notebook</h3><p>{preview ? 'Preview notes stay only while this reading is open.' : 'Private to your signed-in account and this source version. These notes are separate from assessed reflections.'}</p>
      <div className={styles.toolActions}><button type="button" onMouseDown={event => event.preventDefault()} onClick={() => setQuote((window.getSelection()?.toString() || '').slice(0, 2000))}>Use selected passage</button></div>
      {quote && <blockquote>{quote}</blockquote>}
      <label>My note<textarea maxLength={6000} value={draft} onChange={event => setDraft(event.target.value)} /></label>
      <div className={styles.toolActions}><button type="button" disabled={!notebook.ready || !draft.trim() && !quote.trim() || notebook.notes.length >= 100} onClick={() => {
        notebook.setNotes([...notebook.notes, { id: crypto.randomUUID(), quote, note: draft, colour: preferences.highlightColour }]); setDraft(''); setQuote('');
      }}>Add note</button><button type="button" disabled={preview || !notebook.ready || notebook.saving} onClick={onSave}>{notebook.saving ? 'Saving…' : 'Save notebook'}</button></div>
      {!preview && !notebook.ready && !notebook.error && <p role="status">Loading your private notebook…</p>}
      {notebook.dirty && <p role="status">{preview ? 'Unsaved preview notes.' : 'Unsaved notebook changes.'}</p>}
      {notebook.error && <><p role="alert">{notebook.error}</p><button type="button" onClick={() => { if (!notebook.dirty || window.confirm('Reload the server notebook and discard the unsaved notebook changes?')) notebook.reload(); }}>Reload notebook</button></>}
      {notebook.notes.map(note => <article key={note.id}>{note.quote && <blockquote>{note.quote}</blockquote>}<p>{note.note}</p><button type="button" onClick={() => notebook.setNotes(notebook.notes.filter(item => item.id !== note.id))}>Remove note</button></article>)}
      {!!notebook.snapshot?.previousVersions.length && <details><summary>Notes from earlier source versions</summary>{notebook.snapshot.previousVersions.map(version => <button key={version.version} type="button" onClick={() => { void notebook.readVersion(version.version).then(value => { setOlder(value.notes); setHistoryError(''); }).catch(error => setHistoryError(error.message)); }}>{version.notes} notes · {new Date(version.updatedAt).toLocaleDateString('en-GB')}</button>)}{historyError && <p role="alert">{historyError}</p>}{older?.map(note => <article key={note.id}><blockquote>{note.quote}</blockquote><p>{note.note}</p></article>)}</details>}
    </section>
  </>;
}
