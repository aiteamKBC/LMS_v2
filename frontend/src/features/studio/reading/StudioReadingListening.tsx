import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';
import { Headphones, Volume2 } from 'lucide-react';
import type { LearnerKind } from '@/api/learnerDetail';
import { useAuth } from '@/hooks/useAuth';
import { ComponentBody, type ReadingListenControls } from '@/pages/learner/video-watch/page';
import { stopReadingNarration } from '@/pages/learner/video-watch/readingNarration';
import { useComponentActivityLifecycle } from '@/pages/learner/video-watch/useComponentActivityLifecycle';
import { StudioAudioDeck } from './StudioAudioDeck';
import { StudioRecordingTransport } from './StudioRecordingTransport';

const action = 'inline-flex min-h-10 items-center justify-center gap-2 !rounded-lg border border-[var(--studio-border-strong)] px-3 py-2 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)] disabled:cursor-not-allowed disabled:opacity-50';
const selectStyle = 'h-11 min-w-0 w-full !rounded-lg border border-[var(--studio-border-strong)] !bg-[var(--studio-surface)] px-3 text-sm text-[var(--studio-text)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--studio-focus)]';
export function StudioReadingListening({ kind, learnerId, controls, companions }: {
  kind: LearnerKind; learnerId: string; controls: ReadingListenControls; companions: { id: string; title: string; expectedHours?: number | null }[];
}) {
  const id = useId();
  const [mode, setMode] = useState<'device' | 'conversation'>('device');
  const [selectedId, setSelectedId] = useState(companions[0]?.id ?? '');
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
  const selected = companions.find(item => item.id === selectedId) ?? companions[0];
  const select = (next: typeof mode) => { controls.stop(); stopReadingNarration(); setMode(next); };
  const keys = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'device' : event.key === 'End' ? 'conversation' : mode === 'device' ? 'conversation' : 'device';
    select(next); document.getElementById(`${id}-${next}`)?.focus();
  };
  return <section aria-labelledby={`${id}-title`} className="mb-5 rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-accent-surface)] p-4 text-[var(--studio-text)] sm:p-5 [&_a]:!text-[var(--studio-accent-ink)]">
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2"><h3 id={`${id}-title`} className="text-base font-semibold tracking-tight">Listen as you read</h3><span className="text-xs text-[var(--studio-text-muted)]">One reading timer</span></div>
    <div role="tablist" aria-label="Reading listening options" onKeyDown={keys} className="mb-4 flex flex-wrap gap-2">
      <button id={`${id}-device`} role="tab" aria-selected={mode === 'device'} aria-controls={`${id}-panel`} tabIndex={mode === 'device' ? 0 : -1} className={`${action} !min-h-11 px-4 ${mode === 'device' ? '!border-[var(--studio-accent-ink)] !bg-[var(--studio-accent-ink)] !text-white' : '!bg-[var(--studio-surface)] text-[var(--studio-accent-ink)]'}`} onClick={() => select('device')}><Volume2 size={16} aria-hidden="true" />Device read-aloud</button>
      <button id={`${id}-conversation`} role="tab" aria-selected={mode === 'conversation'} aria-controls={`${id}-panel`} tabIndex={mode === 'conversation' ? 0 : -1} className={`${action} !min-h-11 px-4 ${mode === 'conversation' ? '!border-[var(--studio-accent-ink)] !bg-[var(--studio-accent-ink)] !text-white' : '!bg-[var(--studio-surface)] text-[var(--studio-accent-ink)]'}`} onClick={() => select('conversation')}><Headphones size={16} aria-hidden="true" />Tutor conversation</button>
    </div>
    <div id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${mode}`} className="border-t border-[var(--studio-border-strong)] pt-4">
      {mode === 'device' ? <div className="space-y-4"><p className="text-sm leading-6 text-[var(--studio-text-muted)]">Hear the reading text and open PDF page in your device’s voice.</p>
        <StudioAudioDeck title={selectedVoice?.name || 'Device read-aloud'} playing={controls.speaking && !controls.paused}
          playLabel={controls.paused ? 'Resume' : controls.speaking ? 'Pause' : 'Read aloud'}
          onPlay={() => controls.paused ? controls.resume() : controls.speaking ? controls.pause() : controls.onRead({ voice: selectedVoice, rate })}
          onStop={controls.stop} stopDisabled={!controls.speaking} error={controls.error}
          status={controls.paused ? 'Paused' : controls.speaking ? 'Reading aloud · One reading timer' : 'Choose a voice and press play to read.'}>
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-40 flex-1 text-xs font-semibold">Voice<select className={`${selectStyle} mt-1`} value={selectedVoice ? voiceId : ''} onChange={event => { controls.stop(); setVoiceId(event.target.value); }}>
            <option value="">Device default</option>{voices.map(voice => <option key={voiceKey(voice)} value={voiceKey(voice)}>{voice.name} ({voice.lang})</option>)}
          </select></label>
          <label className="w-24 shrink-0 text-xs font-semibold">Speed<select className={`${selectStyle} mt-1`} value={rate} onChange={event => { controls.stop(); setRate(Number(event.target.value)); }}>{[0.75, 1, 1.25, 1.5, 2].map(speed => <option key={speed} value={speed}>{speed}×</option>)}</select></label>
        </div>
        </StudioAudioDeck>
      </div> : selected ? <>
        {companions.length > 1 ? <label className="mb-3 block text-xs font-semibold">Recording<select className={`${selectStyle} mt-2`} value={selected.id} onChange={event => setSelectedId(event.target.value)}>{companions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
          : <h4 className="mb-2 text-base font-semibold">{selected.title}</h4>}
        <StudioRequiredBadge hours={selected.expectedHours} />
        <p className="mb-4 text-sm text-[var(--studio-text-muted)]">A recorded companion to this reading.</p>
        <ReadingConversation key={selected.id} kind={kind} learnerId={learnerId} componentId={selected.id} title={selected.title} />
      </> : <p className="text-sm text-[var(--studio-text-muted)]">No tutor recording is linked to this reading. You can use Device read-aloud.</p>}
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
