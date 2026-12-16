import { useRef, useState, type CSSProperties } from 'react';
import { ArrowLeft, ArrowUpRight, BookOpen, Check, ChevronLeft, ChevronRight, Download, Headphones, Pause, Play, Square, Trash2 } from 'lucide-react';
import type { StudioDocument, StudioPassage, StudioPoint } from './studioModel';
import { formatPreviewTime, publicAssetUrl } from './studioModel';
import { useStudioSpeech } from './useStudioSpeech';
import type { usePreviewClock } from './usePreviewClock';
import brand from './LearnerStudioWeek.module.css';
import styles from './StudioReadingRoom.module.css';

export interface StudioNote {
  id: string; documentId: string; documentVersion: string; passageId?: string;
  start?: number; end?: number; quote: string; note: string; colour: string;
}
export interface StudioReadingPreferences {
  fontSize: number; font: 'sans' | 'serif' | 'comfortable'; text: string;
  background: 'paper' | 'cream' | 'dark'; lineHeight: number; letterSpacing: number; focus: boolean;
  voice: string; speed: number;
}
interface Props {
  point: StudioPoint; points: StudioPoint[]; documentKind: 'core' | 'extended';
  preferences: StudioReadingPreferences; onPreferences: (next: StudioReadingPreferences) => void;
  notes: StudioNote[]; onNotes: (notes: StudioNote[]) => void;
  drafts: Record<string, string>; onDraft: (id: string, text: string) => void;
  onBack: () => void; onPoint: (id: string) => void; onDocument: (kind: 'core' | 'extended') => void;
  clock: ReturnType<typeof usePreviewClock>;
}
const colours: Record<string, string> = { gold: '#f2df99', teal: '#bfe0d2', rose: '#f4cbd5', lavender: '#ded1f0' };

function AnnotatedPassage({ passage, notes }: { passage: StudioPassage; notes: StudioNote[] }) {
  const marked = notes.filter(note => note.passageId === passage.id && note.start != null && note.end != null);
  const bounds = [...new Set([0, passage.text.length, ...marked.flatMap(note => [note.start!, note.end!])])]
    .filter(index => index >= 0 && index <= passage.text.length).sort((a, b) => a - b);
  return <>{bounds.slice(0, -1).map((start, index) => {
    const end = bounds[index + 1];
    const note = [...marked].reverse().find(item => item.start! <= start && item.end! >= end);
    const text = passage.text.slice(start, end);
    return note ? <mark key={start} style={{ background: colours[note.colour] || colours.gold, color: '#24313a' }} title={note.note}>{text}</mark> : <span key={start}>{text}</span>;
  })}</>;
}

export function StudioReadingRoom({ point, points, documentKind, preferences, onPreferences, notes, onNotes, drafts, onDraft, onBack, onPoint, onDocument, clock }: Props) {
  const doc = point.reading?.[documentKind] as StudioDocument;
  const [pages, setPages] = useState<Record<string, number>>({});
  const [focusPositions, setFocusPositions] = useState<Record<string, number>>({});
  const [view, setView] = useState<'text' | 'pdf'>('text');
  const [listen, setListen] = useState<'device' | 'tutor'>('device');
  const [colour, setColour] = useState('gold');
  const [selection, setSelection] = useState<Partial<StudioNote> | null>(null);
  const [message, setMessage] = useState('');
  const article = useRef<HTMLElement>(null);
  const notebook = useRef<HTMLTextAreaElement>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const noteNumber = useRef(0);
  const activity = `reading-${point.id}`;
  const speech = useStudioSpeech(doc.documentId, () => { audio.current?.pause(); clock.start(activity); }, clock.pause);
  const page = pages[doc.documentId] || 1;
  const pagePassages = doc.passages.filter(passage => passage.page === page);
  const paragraphs = pagePassages.filter(passage => passage.kind !== 'heading');
  const focusKey = `${doc.documentId}:${page}`;
  const focused = Math.min(focusPositions[focusKey] || 0, Math.max(0, paragraphs.length - 1));
  const currentNotes = notes.filter(note => note.documentId === doc.documentId && note.documentVersion === doc.documentVersion);
  const oldNotes = notes.filter(note => note.documentId === doc.documentId && note.documentVersion !== doc.documentVersion).length;
  const currentSelection = selection?.documentId === doc.documentId && selection.documentVersion === doc.documentVersion ? selection : null;
  const draft = drafts[doc.documentId] || '';
  const pdf = publicAssetUrl(doc.pdfUrl);
  const narration = point.narration?.url ? publicAssetUrl(point.narration.url) : null;
  const transcript = point.narration?.transcriptUrl ? publicAssetUrl(point.narration.transcriptUrl) : null;
  const change = (patch: Partial<StudioReadingPreferences>) => onPreferences({ ...preferences, ...patch });
  const stopMedia = () => { speech.stop(); audio.current?.pause(); clock.pause(); };
  const selectedText = () => {
    const selected = window.getSelection();
    if (!selected || selected.isCollapsed || !selected.rangeCount || !article.current) return;
    const range = selected.getRangeAt(0);
    const element = (range.startContainer.nodeType === Node.ELEMENT_NODE ? range.startContainer as Element : range.startContainer.parentElement)?.closest('[data-passage-id]');
    if (!element || !article.current.contains(element) || !element.contains(range.endContainer)) {
      setMessage('Choose text within one paragraph, or use its Make a note button.'); return;
    }
    const passage = doc.passages.find(item => item.id === element.getAttribute('data-passage-id'));
    if (!passage) return;
    const prefix = range.cloneRange(); prefix.selectNodeContents(element); prefix.setEnd(range.startContainer, range.startOffset);
    const start = prefix.toString().length;
    const quote = range.toString();
    if (passage.text.slice(start, start + quote.length) !== quote) { setMessage('The selection could not be anchored. Use Make a note for this paragraph.'); return; }
    setSelection({ documentId: doc.documentId, documentVersion: doc.documentVersion, passageId: passage.id, start, end: start + quote.length, quote }); setMessage('');
  };
  const saveNote = () => {
    if (!draft.trim() && !currentSelection?.quote) return;
    const note: StudioNote = { id: `preview-note-${++noteNumber.current}-${Date.now()}`, documentId: doc.documentId,
      documentVersion: doc.documentVersion, quote: currentSelection?.quote || '', note: draft.trim(), colour,
      passageId: currentSelection?.passageId, start: currentSelection?.start, end: currentSelection?.end };
    onNotes([...notes, note]); onDraft(doc.documentId, ''); setSelection(null);
    setMessage('Note kept in this preview. It is not saved to a learner account.');
  };
  const surface: CSSProperties = {
    fontSize: `${preferences.fontSize}px`, lineHeight: preferences.lineHeight, letterSpacing: `${preferences.letterSpacing}em`,
    fontFamily: preferences.font === 'serif' ? 'Georgia, "Times New Roman", serif'
      : preferences.font === 'comfortable' ? '"OpenDyslexic", "Comic Sans MS", "Trebuchet MS", sans-serif' : 'Arial, Helvetica, sans-serif',
    background: preferences.background === 'dark' ? '#16242b' : preferences.background === 'cream' ? '#fff3d8' : '#fff',
    color: preferences.background === 'dark' ? '#f4f0e7' : ({ ink: '#27363e', navy: '#183b54', teal: '#18594f' }[preferences.text] || '#27363e'),
  };
  return <div className={`${brand.studioRoot} ${styles.readerRoot}`}>
    <header className={styles.brandBar}><div className={styles.brand}><img src="/studio-preview/kbc-crest.png" width="44" height="52" alt="Kent Business College crest" /><span>School of Project Controls<small>KENT BUSINESS COLLEGE</small></span></div><button type="button" onClick={() => { stopMedia(); onBack(); }}><ArrowLeft size={13} /> Return to the module</button></header>
    <main className={styles.readerMain}>
      <section className={styles.readerHero}><div><p className={brand.eyebrow}>THE TRANSFORMATION STUDIO · READING ROOM</p><h1>{doc.title}</h1><p>Point {points.findIndex(item => item.id === point.id) + 1} · {point.title}</p></div>
        <div className={styles.timeCard}><span>Point reading time · preview</span><output aria-label="Preview reading time">{formatPreviewTime(clock.seconds[activity] || 0)}</output><button type="button" onClick={() => clock.toggle(activity)}>{clock.active === activity ? 'Pause reading timer' : 'Start reading timer'}</button><small>{clock.active === activity ? 'Running' : 'Paused'} · unsaved preview time</small></div>
      </section>
      <div className={styles.previewNotice}>Learner preview · Reading time, notes and drafts stay in this open preview. No learner account or learning record is updated.</div>
      <p className={styles.comfortHint}>Choose a comfortable view, then start the reading timer.</p>
      <nav className={styles.pointNav} aria-label="Reading point">{points.filter(item => item.reading).map((item, index) => <button key={item.id} type="button" aria-current={item.id === point.id ? 'page' : undefined} onClick={() => { stopMedia(); onPoint(item.id); }}><span>{String(index + 1).padStart(2, '0')}</span>{item.title}</button>)}</nav>
      <div className={styles.readerToolbar}><label>Choose your reading<select value={documentKind} onChange={event => { stopMedia(); onDocument(event.target.value as 'core' | 'extended'); }}><option value="core">Book extract</option><option value="extended">Extended reading</option></select></label>
        <div className={styles.viewTabs} role="group" aria-label="Reading view"><button type="button" aria-pressed={view === 'text'} onClick={() => setView('text')}>Accessible text</button><button type="button" aria-pressed={view === 'pdf'} onClick={() => { stopMedia(); setView('pdf'); }}>Original PDF</button></div>
        {pdf && <a href={pdf} target="_blank" rel="noreferrer">Download PDF <Download size={12} /></a>}
      </div>
      <div className={styles.readingGrid}>
        <div className={styles.textColumn}>
          <section className={styles.listenPanel} aria-labelledby="studio-listen-title"><div className={styles.listenHeading}><h2 id="studio-listen-title">Listen as you read</h2><span>One point · one practice timer</span></div>
            <div className={styles.listenModes} role="group" aria-label="Listening mode"><button type="button" aria-pressed={listen === 'device'} onClick={() => { stopMedia(); setListen('device'); }}>Device read-aloud</button><button type="button" aria-pressed={listen === 'tutor'} onClick={() => { stopMedia(); setListen('tutor'); }}>Tutor conversation <small>AI presenters</small></button></div>
            {listen === 'device' ? <><p>Hear this page in your device's voice. Available in Accessible text.</p><div className={styles.speechActions}><button type="button" disabled={view !== 'text'} onClick={() => speech.paused ? speech.resume() : speech.read((preferences.focus ? paragraphs.slice(focused, focused + 1) : pagePassages).map(passage => passage.text), preferences.voice, preferences.speed)}><Play size={11} fill="currentColor" />{speech.paused ? 'Resume' : 'Read aloud'}</button><button type="button" disabled={!speech.speaking || speech.paused} onClick={speech.pause}><Pause size={11} /> Pause</button><button type="button" disabled={!speech.speaking} onClick={speech.stop}><Square size={10} /> Stop</button><label>Voice<select value={preferences.voice} onChange={event => change({ voice: event.target.value })}><option value="">Device default</option>{speech.voices.map(voice => <option key={voice.voiceURI} value={voice.voiceURI}>{voice.name} ({voice.lang})</option>)}</select></label><label>Speed<select value={preferences.speed} onChange={event => change({ speed: Number(event.target.value) })}>{[.6, .8, 1, 1.2, 1.4].map(speed => <option key={speed} value={speed}>{speed}×</option>)}</select></label></div><small>Voices and pronunciation depend on your browser and device.</small>{speech.error && <p role="alert" className={styles.error}>{speech.error}</p>}</>
              : <div className={styles.tutorPanel}><span className={brand.label}>TWO AI BRITISH PRESENTERS</span><h3>A conversation about this point</h3><p>Explore the core and extended reading through a source-based conversation. This is an explanation, rather than a word-for-word reading of the PDF.</p>{narration ? <audio key={point.id} ref={audio} controls preload="none" src={narration} aria-label="Tutor conversation" onPlay={() => { speech.stop(); clock.start(activity); }} onPause={clock.pause} onEnded={clock.pause} onError={() => { clock.pause(); setMessage('The tutor audio could not load. The text and device read-aloud remain available.'); }} /> : <p>Audio is not available for this point.</p>}{transcript && <a href={transcript} target="_blank" rel="noreferrer">Read the transcript <ArrowUpRight size={11} /></a>}</div>}
          </section>
          <div className={styles.pageTools}><label>Source page <select value={page} onChange={event => { stopMedia(); setPages(previous => ({ ...previous, [doc.documentId]: Number(event.target.value) })); }}>{Array.from({ length: doc.pages }, (_, index) => <option key={index + 1} value={index + 1}>{index + 1}</option>)}</select></label><span>{doc.label} · {doc.pages} source pages</span><button type="button" onClick={() => { stopMedia(); setPages(previous => ({ ...previous, [doc.documentId]: 1 })); }}>Back to page 1 ↑</button></div>
          {preferences.focus && view === 'text' && <div className={styles.focusControls}><span>Paragraph {paragraphs.length ? focused + 1 : 0} of {paragraphs.length}</span><button type="button" aria-label="Previous paragraph" disabled={focused <= 0} onClick={() => setFocusPositions(previous => ({ ...previous, [focusKey]: focused - 1 }))}><ChevronLeft size={15} /> Previous</button><button type="button" aria-label="Next paragraph" disabled={focused >= paragraphs.length - 1} onClick={() => setFocusPositions(previous => ({ ...previous, [focusKey]: focused + 1 }))}>Next <ChevronRight size={15} /></button></div>}
          {view === 'pdf' ? <section className={styles.pdfPanel}>{pdf ? <iframe title="Original source PDF" src={`${pdf}#page=${page}`} /> : <p role="alert">The source PDF is unavailable.</p>}</section>
            : <article ref={article} className={styles.readingPaper} style={surface} aria-label="Accessible source reading" onMouseUp={selectedText} onKeyUp={selectedText} tabIndex={0}><div className={styles.sourceLabel}>SOURCE PDF · PAGE {page} / {doc.pages}{pdf && <a href={`${pdf}#page=${page}`} target="_blank" rel="noreferrer">View original page ↗</a>}</div>
              {!pagePassages.length && <p role="status">No accessible text is available on this source page. You can view the original PDF.</p>}
              {pagePassages.filter(passage => !preferences.focus || passage.kind === 'heading' || passage.id === paragraphs[focused]?.id).map(passage => passage.kind === 'heading'
                ? <h2 key={passage.id} data-passage-id={passage.id}>{passage.text}</h2>
                : <div key={passage.id} className={styles.passage}><button type="button" className={styles.makeNote} onClick={() => { setSelection({ documentId: doc.documentId, documentVersion: doc.documentVersion, passageId: passage.id, start: 0, end: passage.text.length, quote: passage.text }); notebook.current?.focus(); }}>Make a note</button><p data-passage-id={passage.id}><AnnotatedPassage passage={passage} notes={currentNotes} /></p></div>)}
            </article>}
          <div className={styles.pageFooter}><button type="button" disabled={page <= 1} onClick={() => { stopMedia(); setPages(previous => ({ ...previous, [doc.documentId]: page - 1 })); }}><ChevronLeft size={15} /> Previous page</button><span>Page {page} of {doc.pages}</span><button type="button" disabled={page >= doc.pages} onClick={() => { stopMedia(); setPages(previous => ({ ...previous, [doc.documentId]: page + 1 })); }}>Next page <ChevronRight size={15} /></button></div>
        </div>
        <aside className={styles.readerSidebar} aria-label="Reading tools and notebook"><details className={styles.settingsPanel} open><summary>Make reading comfortable<small>Text, spacing &amp; focus</small></summary><div className={styles.settingsGrid}><label className={styles.fullWidth}>Text size <output>{preferences.fontSize} px</output><input type="range" min="16" max="32" step="1" value={preferences.fontSize} onChange={event => change({ fontSize: Number(event.target.value) })} /></label>
          <label>Typeface<select value={preferences.font} onChange={event => change({ font: event.target.value as StudioReadingPreferences['font'] })}><option value="sans">Clear sans serif</option><option value="serif">Book serif</option><option value="comfortable">Comfortable type</option></select></label>
          <label>Text colour<select value={preferences.text} disabled={preferences.background === 'dark'} onChange={event => change({ text: event.target.value })}><option value="ink">Charcoal</option><option value="navy">Navy</option><option value="teal">Deep teal</option></select></label>
          <label>Page colour<select value={preferences.background} onChange={event => change({ background: event.target.value as StudioReadingPreferences['background'] })}><option value="paper">Soft white</option><option value="cream">Warm cream</option><option value="dark">Dark</option></select></label>
          <label>Line spacing<select value={preferences.lineHeight} onChange={event => change({ lineHeight: Number(event.target.value) })}><option value={1.5}>Standard</option><option value={1.8}>Open</option><option value={2.1}>Generous</option></select></label>
          <label>Letter spacing<select value={preferences.letterSpacing} onChange={event => change({ letterSpacing: Number(event.target.value) })}><option value={0}>Standard</option><option value={.04}>Open</option><option value={.08}>Wide</option></select></label>
          <label className={`${styles.fullWidth} ${styles.checkbox}`}><input type="checkbox" checked={preferences.focus} onChange={event => change({ focus: event.target.checked })} />Focus on the current paragraph</label>
          <button type="button" className={`${styles.fullWidth} ${styles.spacingButton}`} onClick={() => change({ font: 'sans', background: 'cream', lineHeight: 2.1, letterSpacing: .04 })}>Try dyslexia-friendly spacing</button>
          <button type="button" className={styles.resetButton} onClick={() => change({ fontSize: 20, font: 'sans', text: 'ink', background: 'paper', lineHeight: 1.8, letterSpacing: 0, focus: false })}>Reset display</button>
          <p className={styles.fullWidth}>Choose what feels comfortable for you. The spacing preset uses a clear font, generous spacing and a warm background.</p>
        </div></details>
        <section className={styles.notesPanel} aria-labelledby="studio-notes-heading"><div className={styles.notesHeading}><h2 id="studio-notes-heading">Your reading notebook</h2><span>{currentNotes.length}</span></div><p>Select text to highlight it, or use a paragraph's Make a note button.</p><p className={styles.previewOnly}>Preview notebook · kept only while this preview is open.</p>
          <label className={styles.quoteLabel}>Selected passage<output>{currentSelection?.quote || 'No text selected. You can write a general note below.'}</output></label>
          <label>Highlight colour<select value={colour} onChange={event => setColour(event.target.value)}><option value="gold">Gold</option><option value="teal">Teal</option><option value="rose">Rose</option><option value="lavender">Lavender</option></select></label>
          <label>My note<textarea ref={notebook} maxLength={6000} value={draft} onChange={event => onDraft(doc.documentId, event.target.value)} placeholder="A useful insight and what I will do next…" /></label>
          <button type="button" className={styles.saveNote} disabled={!draft.trim() && !currentSelection?.quote} onClick={saveNote}><Check size={13} /> Add note to preview</button>
          {message && <p role="status" className={styles.noteMessage}>{message}</p>}
          {oldNotes > 0 && <p className={styles.noteMessage}>{oldNotes} notes from an earlier source version are retained separately.</p>}
          <div className={styles.noteList}>{currentNotes.map(note => <article key={note.id} style={{ borderLeftColor: colours[note.colour] || colours.gold }}>{note.quote && <blockquote>{note.quote}</blockquote>}{note.note && <p>{note.note}</p>}<button type="button" aria-label="Delete preview note" onClick={() => onNotes(notes.filter(item => item.id !== note.id))}><Trash2 size={12} /> Remove</button></article>)}</div>
        </section>
        <section className={styles.breakPanel}><Headphones size={20} /><h3>One idea at a time.</h3><p>Read a little. Listen if it helps. Pause when you need to, and return to your next useful insight.</p><BookOpen size={15} /></section>
        </aside>
      </div>
    </main>
  </div>;
}
