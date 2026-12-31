import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { ChevronDown, Headphones, Volume2 } from 'lucide-react';
import type { LearnerKind } from '@/api/learnerDetail';
import { useAuth } from '@/hooks/useAuth';
import { ComponentBody, type ReadingListenControls } from '@/pages/learner/video-watch/page';
import { stopReadingNarration } from '@/pages/learner/video-watch/readingNarration';
import { useComponentActivityLifecycle } from '@/pages/learner/video-watch/useComponentActivityLifecycle';
import { StudioAudioDeck } from './StudioAudioDeck';
import { StudioRecordingTransport } from './StudioRecordingTransport';

const action = 'inline-flex min-h-10 items-center justify-center gap-2 !rounded-lg border border-[var(--studio-border-strong)] px-3 py-2 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)] disabled:cursor-not-allowed disabled:opacity-50';
const selectStyle = 'h-11 min-w-0 w-full !rounded-lg border border-[var(--studio-border-strong)] !bg-[var(--studio-surface)] px-3 text-sm text-[var(--studio-text)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)]';
export type ReadingCompanion = { id: string; title: string; expectedHours?: number | null; available?: boolean; category?: 'reading' | 'point' };
export interface TutorConversationPanel {
  initialId?: string;
  initialOpen?: boolean;
  enabled?: boolean;
  render: (companion: ReadingCompanion) => ReactNode;
  onSelection?: (id: string) => void;
  onModeChange?: (conversation: boolean) => void;
  onActiveChange?: (active: boolean) => void;
  mappingNotice?: ReactNode;
}
export function StudioReadingListening({ kind, learnerId, controls, companions, conversation, collapsible = false }: {
  kind: LearnerKind; learnerId: string; controls: ReadingListenControls; companions: ReadingCompanion[];
  conversation?: TutorConversationPanel;
  collapsible?: boolean;
}) {
  const id = useId();
  const [expanded, setExpanded] = useState(!collapsible);
  const open = !collapsible || expanded;
  const [mode, setMode] = useState<'device' | 'conversation'>(conversation?.initialOpen ? 'conversation' : 'device');
  const [selectedId, setSelectedId] = useState(conversation ? conversation.initialId ?? (companions.length === 1 ? companions[0].id : '') : companions[0]?.id ?? '');
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voiceId, setVoiceId] = useState('');
  const [rate, setRate] = useState(1);
  const voiceKey = (voice: SpeechSynthesisVoice) => voice.voiceURI || `${voice.name}:${voice.lang}`;
  const selectedVoice = voices.find(voice => voiceKey(voice) === voiceId);
  useEffect(() => {
    const speech = window.speechSynthesis;
    if (!speech) return;
    const update = () => setVoices([...new Map((speech.getVoices?.() ?? []).map(voice => [voice.voiceURI || `${voice.name}:${voice.lang}`, voice])).values()]);
    update(); speech.addEventListener?.('voiceschanged', update);
    return () => speech.removeEventListener?.('voiceschanged', update);
  }, []);
  const stopDevice = controls.stop;
  useEffect(() => () => { stopDevice(); stopReadingNarration(); }, [stopDevice]);
  const selected = companions.find(item => item.id === selectedId) ?? (!conversation ? companions[0] : companions.length === 1 ? companions[0] : undefined);
  const hasPointRecordings = companions.some(item => item.category === 'point');
  const activeConversation = open && mode === 'conversation' && !!selected && selected.available !== false && conversation?.enabled !== false;
  const activeChanged = conversation?.onActiveChange;
  useEffect(() => { activeChanged?.(activeConversation); return () => activeChanged?.(false); }, [activeChanged, activeConversation]);
  const select = (next: typeof mode) => { controls.stop(); stopReadingNarration(); setMode(next); conversation?.onModeChange?.(next === 'conversation'); };
  const toggle = () => {
    if (open) { controls.stop(); stopReadingNarration(); }
    conversation?.onModeChange?.(!open && mode === 'conversation');
    setExpanded(!open);
  };
  const keys = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'device' : event.key === 'End' ? 'conversation' : mode === 'device' ? 'conversation' : 'device';
    select(next); document.getElementById(`${id}-${next}`)?.focus();
  };
  return <section aria-labelledby={`${id}-title`} className="mb-5 rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-accent-surface)] p-4 text-[var(--studio-text)] sm:p-5 [&_a]:!text-[var(--studio-accent-ink)]">
    <GuidanceScreenRegistration workflow="conversation" page="Reading Room" leave="reading-back" step={!open ? 'Open listening tools' : mode !== 'conversation' ? 'Choose Tutor Conversation' : !selected ? 'Choose a recording' : 'Listen to the selected recording'} priority={25}
      state={mode === 'conversation' && (!companions.length || selected?.available === false) ? 'blocked' : 'available'}
      next={!open ? 'reading-listen' : mode !== 'conversation' ? 'reading-conversation' : !selected ? 'reading-recording' : selected.available === false ? undefined : 'reading-play'}
      actions={[{target:'reading-back',label:'Back to Week',instruction:'Use Back to Week when you are ready to leave the Reading Room.'},{ target: 'reading-listen', label: 'Listen as you read', instruction: 'Open Listen as you read in the current Reading Room.' },
        { target: 'reading-conversation', label: 'Tutor conversation', instruction: 'Select the Tutor conversation tab. Only linked or explicitly assigned recordings appear.' },
        { target: 'reading-recording', label: 'Tutor recording', instruction: 'Choose an available recording from this list.', required: true },
        { target: 'reading-play', label: 'Play recording', instruction: 'Use the player to start or pause the selected recording yourself.' }]} />
    <div className="studio-listening-heading mb-4 flex flex-wrap items-center justify-between gap-2" data-open={open}>
      <h3 id={`${id}-title`} className={collapsible ? 'w-full text-base font-semibold tracking-tight' : 'text-base font-semibold tracking-tight'}>
        {collapsible ? <button type="button" data-studio-guide="reading-listen" aria-label="Listen as you read" aria-expanded={open} aria-controls={`${id}-body`} onClick={toggle} className="flex min-h-9 w-full items-center gap-2 text-left">
          <span>Listen as you read</span><span className="ml-auto hidden text-xs font-normal text-[var(--studio-text-muted)] sm:inline">{activeConversation ? 'Separate listening activity' : 'One reading timer'}</span><ChevronDown size={20} aria-hidden="true" className={`ml-auto shrink-0 transition-transform sm:ml-1 ${open ? 'rotate-180' : ''}`} />
        </button> : 'Listen as you read'}
      </h3>
      {!collapsible && <span className="text-xs text-[var(--studio-text-muted)]">{conversation && mode === 'conversation' ? 'Separate listening activity' : 'One reading timer'}</span>}
    </div>
    <div id={`${id}-body`} hidden={!open}>
    <div role="tablist" aria-label="Reading listening options" onKeyDown={keys} className="mb-4 flex flex-wrap gap-2">
      <button id={`${id}-device`} role="tab" aria-selected={mode === 'device'} aria-controls={`${id}-panel`} tabIndex={mode === 'device' ? 0 : -1} className={`${action} !min-h-11 px-4 ${mode === 'device' ? '!border-[var(--studio-accent-ink)] !bg-[var(--studio-accent-ink)] !text-white' : '!bg-[var(--studio-surface)] text-[var(--studio-accent-ink)]'}`} onClick={() => select('device')}><Volume2 size={16} aria-hidden="true" />Device read-aloud</button>
      <button data-studio-guide="reading-conversation" id={`${id}-conversation`} role="tab" aria-selected={mode === 'conversation'} aria-controls={`${id}-panel`} tabIndex={mode === 'conversation' ? 0 : -1} className={`${action} !min-h-11 px-4 ${mode === 'conversation' ? '!border-[var(--studio-accent-ink)] !bg-[var(--studio-accent-ink)] !text-white' : '!bg-[var(--studio-surface)] text-[var(--studio-accent-ink)]'}`} onClick={() => select('conversation')}><Headphones size={16} aria-hidden="true" />Tutor conversation</button>
    </div>
    <div id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${mode}`} className="border-t border-[var(--studio-border-strong)] pt-4">
      {mode === 'device' ? <div className="studio-listening-device space-y-4"><p className="text-sm leading-6 text-[var(--studio-text-muted)]">Hear the reading text and open PDF page in your device’s voice.</p>
        <StudioAudioDeck title={selectedVoice?.name || 'Device read-aloud'} playing={controls.speaking && !controls.paused}
          playLabel={controls.paused ? 'Resume' : controls.speaking ? 'Pause' : 'Read aloud'}
          onPlay={() => controls.paused ? controls.resume() : controls.speaking ? controls.pause() : controls.onRead({ voice: selectedVoice, rate })}
          onStop={controls.stop} stopDisabled={!controls.speaking} error={controls.error}
          timeline={<div>
            <div className="flex items-center justify-between gap-3 text-xs font-semibold">
              <label htmlFor={`${id}-position`}>Reading position</label>
              <span className="tabular-nums">{controls.navigation?.partCount ? `Part ${controls.navigation.partIndex + 1} of ${controls.navigation.partCount}` : 'Not started'}</span>
            </div>
            <input id={`${id}-position`} type="range" min={0} max={Math.max(1, (controls.navigation?.partCount ?? 0) - 1)} step={1}
              value={controls.navigation?.partIndex ?? 0} disabled={(controls.navigation?.partCount ?? 0) < 2}
              aria-valuetext={controls.navigation?.partCount ? `Part ${controls.navigation.partIndex + 1} of ${controls.navigation.partCount}` : 'Start reading to enable seeking'}
              aria-describedby={`${id}-position-help`} onChange={event => controls.navigation?.seek(Number(event.target.value))}
              className="block h-9 w-full cursor-pointer accent-[var(--studio-accent-ink)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)] disabled:cursor-not-allowed disabled:opacity-40" />
            <p id={`${id}-position-help`} className="text-xs text-[var(--studio-text-muted)]">{controls.navigation?.partCount
              ? 'Drag to move backward or forward through the reading.' : 'Press play to enable seeking through the reading.'}</p>
          </div>}
          status={controls.paused ? 'Paused' : controls.speaking ? 'Reading aloud · One reading timer' : 'Choose a voice and press play to read.'}>
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-40 flex-1 text-xs font-semibold">Voice<select className={`${selectStyle} mt-1`} value={selectedVoice ? voiceId : ''} onChange={event => { controls.stop(); setVoiceId(event.target.value); }}>
            <option value="">Device default</option>{voices.map(voice => <option key={voiceKey(voice)} value={voiceKey(voice)}>{voice.name} ({voice.lang})</option>)}
          </select></label>
          <label className="w-24 shrink-0 text-xs font-semibold">Speed<select className={`${selectStyle} mt-1`} value={rate} onChange={event => { controls.stop(); setRate(Number(event.target.value)); }}>{[0.75, 1, 1.25, 1.5, 2].map(speed => <option key={speed} value={speed}>{speed}×</option>)}</select></label>
        </div>
        </StudioAudioDeck>
      </div> : conversation ? <>
        {(companions.length > 1 || hasPointRecordings) && <label className="mb-3 block text-xs font-semibold">Tutor recording<select data-studio-guide="reading-recording" aria-label="Tutor recording" className={`${selectStyle} mt-2`} value={selected?.id ?? ''} onChange={event => { setSelectedId(event.target.value); conversation.onSelection?.(event.target.value); }}>
          <option value="">Choose a recording</option>{(['reading', 'point'] as const).map(category => {
            const items = companions.filter(item => (item.category ?? 'reading') === category);
            return !!items.length && <optgroup key={category} label={category === 'reading' ? 'Linked to this reading' : 'Additional Point Recordings'}>
              {items.map(item => <option key={item.id} value={item.id}>{item.title}{item.available === false ? ' — unavailable' : ''}</option>)}
            </optgroup>;
          })}
        </select></label>}
        {hasPointRecordings && <p className="mb-3 text-sm text-[var(--studio-text-muted)]">Additional Point Recordings belong to this Learning Point. Their source reading is unavailable; they are not linked to the selected reading.</p>}
        {selected?.category === 'point' && <p className="mb-2 text-sm font-semibold">Additional Point Recording</p>}
        {selected && <StudioRequiredBadge hours={selected.expectedHours} />}
        {selected ? selected.available === false ? <p role="status">This linked tutor recording is not currently available.</p> : open && conversation.enabled !== false ? conversation.render(selected) : null
          : <p role="status">{companions.length ? hasPointRecordings ? 'Choose a reading conversation or an additional Point recording.' : 'More than one recording is explicitly linked to this reading. Choose the conversation you want to hear.' : 'No verified tutor conversation is linked to this reading. You can use Device read-aloud.'}</p>}
        {conversation.mappingNotice}
      </> : selected ? <>
        {companions.length > 1 ? <label className="mb-3 block text-xs font-semibold">Recording<select className={`${selectStyle} mt-2`} value={selected.id} onChange={event => setSelectedId(event.target.value)}>{companions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
          : <h4 className="mb-2 text-base font-semibold">{selected.title}</h4>}
        <StudioRequiredBadge hours={selected.expectedHours} />
        <p className="mb-4 text-sm text-[var(--studio-text-muted)]">A recorded companion to this reading.</p>
        {open && <ReadingConversation key={selected.id} kind={kind} learnerId={learnerId} componentId={selected.id} title={selected.title} />}
      </> : <p className="text-sm text-[var(--studio-text-muted)]">No tutor recording is linked to this reading. You can use Device read-aloud.</p>}
    </div>
    </div>
  </section>;
}

/** Reuse canonical assignment/access checks and audio renderer, with all audio tracking disabled. */
function ReadingConversation({ kind, learnerId, componentId, title }: { kind: LearnerKind; learnerId: string; componentId: string; title: string }) {
  const { auth } = useAuth();
  const account = auth.account;
  const allowed = account?.role === 'staff' || account?.role === 'admin'
    || account?.role === 'learner' && account.subjectType === 'learner' && String(account.subjectId) === learnerId;
  const activity = useComponentActivityLifecycle({ kind, id: learnerId, componentId, readOnly: true });
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = root.current;
    return () => element?.querySelectorAll('audio,video').forEach(media => (media as HTMLMediaElement).pause());
  }, []);
  return <div ref={root}>
    {activity.loading ? <p role="status">Loading the recording…</p>
      : activity.loadError ? <div role="alert"><p>{activity.loadError}</p><button className={`${action} mt-2 bg-[var(--studio-surface)]`} onClick={() => activity.setLoadRevision(value => value + 1)}>Try again</button></div>
      : !allowed || !activity.component || activity.contentKind !== 'audio' || !activity.openable || !activity.componentAccess.open ? <p role="status">This recording is not currently available.</p>
      : <ComponentBody component={activity.component} contentKind="audio" parsed={null} title={title} preview readingCompanion
        renderAudio={(player, ref) => <StudioRecordingTransport audioRef={ref} title={title}>{player}</StudioRecordingTransport>}
        onDuration={() => undefined} onProgress={() => undefined} onPlayingChange={playing => { if (playing) stopReadingNarration(); }}
        onEnded={() => undefined} onUnsupported={() => undefined} />}
  </div>;
}
