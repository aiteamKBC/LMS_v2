import { useEffect, useState, type ReactNode, type RefObject } from 'react';
import { StudioAudioDeck } from './StudioAudioDeck';
import { RecordingWaveform } from './StudioRecordingWaveform';
import { Pause, Play, Square } from 'lucide-react';
import { Cover } from '../lovable/Art';
import type { RecordingBookmark } from './readingRoomMemory';

const time = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
const selectStyle = 'mt-1 h-10 w-full !rounded-lg border border-[var(--studio-border-strong)] !bg-[var(--studio-surface)] px-3 text-sm text-[var(--studio-accent-ink)]';

/** Controls the canonical audio element; does not load a second player or track learning time. */
export function StudioRecordingTransport({ audioRef, children, title, presentation, bookmark }: {
  audioRef: RefObject<HTMLAudioElement | null>; children: ReactNode; title: string;
  presentation?: 'reference' | 'reading';
  bookmark?: RecordingBookmark;
}) {
  const [state, setState] = useState({ current: 0, duration: 0, playing: false, rate: 1, volume: 1, waiting: false });
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    const saved = bookmark ? { ...bookmark } : null;
    let restored = !saved;
    const remember = () => {
      // Browsers can reset currentTime when React detaches the element. Retain
      // the last connected playback event instead of overwriting it with zero.
      if (bookmark && restored && audio.isConnected) Object.assign(bookmark, { source: audio.currentSrc || audio.src, position: audio.currentTime || 0, rate: audio.playbackRate, volume: audio.volume });
    };
    const restore = () => {
      if (restored || !audio.readyState) return;
      if (saved?.source === (audio.currentSrc || audio.src)) {
        audio.currentTime = Math.max(0, Math.min(saved.position ?? 0, Number.isFinite(audio.duration) ? audio.duration : saved.position ?? 0));
        audio.playbackRate = saved.rate ?? 1; audio.volume = saved.volume ?? 1;
      }
      restored = true;
    };
    restore();
    audio.addEventListener('loadedmetadata', restore);
    const update = () => setState(previous => ({ ...previous, current: audio.currentTime || 0,
      duration: Number.isFinite(audio.duration) ? audio.duration : 0, playing: !audio.paused && !audio.ended,
      rate: audio.playbackRate, volume: audio.volume, waiting: audio.paused || audio.ended ? false : previous.waiting }));
    const wait = () => setState(previous => ({ ...previous, waiting: true }));
    const ready = () => { setError(null); setState(previous => ({ ...previous, waiting: false })); update(); };
    const failed = () => { setError('This recording could not be played. Try again or open it in a new tab.'); setState(previous => ({ ...previous, waiting: false, playing: false })); };
    const events = ['loadedmetadata', 'durationchange', 'timeupdate', 'play', 'pause', 'ended', 'ratechange', 'volumechange'] as const;
    events.forEach(event => audio.addEventListener(event, update));
    events.forEach(event => audio.addEventListener(event, remember));
    audio.addEventListener('waiting', wait); audio.addEventListener('playing', ready); audio.addEventListener('canplay', ready); audio.addEventListener('error', failed);
    update();
    return () => {
      remember(); audio.removeEventListener('loadedmetadata', restore);
      events.forEach(event => audio.removeEventListener(event, remember));
      events.forEach(event => audio.removeEventListener(event, update));
      audio.removeEventListener('waiting', wait); audio.removeEventListener('playing', ready); audio.removeEventListener('canplay', ready); audio.removeEventListener('error', failed);
      audio.pause();
    };
  }, [audioRef, bookmark]);
  const toggle = async () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (!audio.paused) { audio.pause(); return; }
    try { setError(null); await audio.play(); } catch { setError('Playback could not start. Try again or open the recording in a new tab.'); }
  };
  const stop = () => { const audio = audioRef.current; if (audio) { audio.pause(); audio.currentTime = 0; setState(previous => ({ ...previous, current: 0, playing: false })); } };
  if (presentation === 'reference') return <div className="studio-reference-audio-transport">
    {children}
    <div className="flex items-center gap-3"><Cover seed={title} kind="audio" className="h-16 w-14 shrink-0" /><p className="min-w-0 flex-1 text-sm font-semibold">{title}</p>
      <button data-studio-guide="reading-play" className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-forest text-primary-foreground" onClick={() => void toggle()} aria-label={state.playing ? 'Pause recording' : 'Play recording'}>{state.playing ? <Pause size={18} /> : <Play size={18} />}</button>
      <button onClick={stop} aria-label="Stop recording" disabled={!state.playing && !state.current}><Square size={15} /></button>
    </div>
    <div className="mt-3"><RecordingWaveform source={audioRef.current?.currentSrc || audioRef.current?.src || ''} duration={state.duration} current={state.current} onSeek={current => { if (audioRef.current) audioRef.current.currentTime = current; }} /></div>
    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground"><span>{time(state.current)} / {state.duration ? time(state.duration) : '—:—'}</span>
      <label>Speed <select aria-label="Playback speed" value={state.rate} onChange={event => { if (audioRef.current) audioRef.current.playbackRate = Number(event.target.value); }}>{[.75,1,1.25,1.5,2].map(rate => <option key={rate} value={rate}>{rate}×</option>)}</select></label>
      <label className="flex items-center gap-2">Volume<input aria-label="Volume" type="range" min={0} max={1} step={.05} value={state.volume} onChange={event => { if (audioRef.current) audioRef.current.volume = Number(event.target.value); }} /></label>
    </div>{state.waiting && <p role="status">Buffering recording…</p>}{error && <p role="alert">{error}</p>}
  </div>;
  return <>
    {children}
    <StudioAudioDeck title={title} playing={state.playing} playLabel={state.playing ? 'Pause recording' : 'Play recording'} onPlay={() => void toggle()} onStop={stop}
      stopDisabled={!state.playing && state.current === 0} error={error}
      status={state.waiting ? 'Buffering recording…' : state.playing ? 'Listening to the recording' : state.current > 0 ? 'Paused' : 'Ready to listen'}
      timeline={<>
        <div className="mb-2 flex items-center justify-between text-[11px] font-medium text-[var(--studio-text-muted)]"><span>Recording</span><span aria-label="Playback progress" className="font-mono tabular-nums">{time(state.current)} <span className="opacity-60">/</span> {state.duration ? time(state.duration) : '—:—'}</span></div>
        <RecordingWaveform source={audioRef.current?.currentSrc || audioRef.current?.src || ''} duration={state.duration} current={state.current}
          onSeek={current => { if (audioRef.current) audioRef.current.currentTime = current; setState(previous => ({ ...previous, current })); }} />
      </>}>
      <div className="grid grid-cols-2 items-end gap-3">
        <label className="text-xs font-semibold text-[var(--studio-text-muted)]">Conversation speed<select className={selectStyle} value={state.rate} onChange={event => { if (audioRef.current) audioRef.current.playbackRate = Number(event.target.value); }}>
          {[0.75, 1, 1.25, 1.5, 2].map(rate => <option key={rate} value={rate}>{rate}×</option>)}
        </select></label>
        <label className="text-xs font-semibold text-[var(--studio-text-muted)]">Volume<input type="range" min={0} max={1} step={0.05} value={state.volume} className="mt-1 block h-10 w-full accent-[var(--studio-accent-strong)]" onChange={event => { if (audioRef.current) audioRef.current.volume = Number(event.target.value); }} /></label>
      </div>
    </StudioAudioDeck>
  </>;
}
