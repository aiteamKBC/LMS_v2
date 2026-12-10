import { useEffect, useState, type ReactNode, type RefObject } from 'react';
import { StudioAudioDeck } from './StudioAudioDeck';
import { RecordingWaveform } from './StudioRecordingWaveform';

const time = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
const selectStyle = 'mt-1 h-10 w-full !rounded-lg border border-[var(--studio-border-strong)] !bg-[var(--studio-surface)] px-3 text-sm text-[var(--studio-accent-ink)]';

/** Controls the canonical audio element; does not load a second player or track learning time. */
export function StudioRecordingTransport({ audioRef, children, title }: {
  audioRef: RefObject<HTMLAudioElement | null>; children: ReactNode; title: string;
}) {
  const [state, setState] = useState({ current: 0, duration: 0, playing: false, rate: 1, volume: 1, waiting: false });
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    const update = () => setState(previous => ({ ...previous, current: audio.currentTime || 0,
      duration: Number.isFinite(audio.duration) ? audio.duration : 0, playing: !audio.paused && !audio.ended,
      rate: audio.playbackRate, volume: audio.volume, waiting: audio.paused || audio.ended ? false : previous.waiting }));
    const wait = () => setState(previous => ({ ...previous, waiting: true }));
    const ready = () => { setError(null); setState(previous => ({ ...previous, waiting: false })); update(); };
    const failed = () => { setError('This recording could not be played. Try again or open it in a new tab.'); setState(previous => ({ ...previous, waiting: false, playing: false })); };
    const events = ['loadedmetadata', 'durationchange', 'timeupdate', 'play', 'pause', 'ended', 'ratechange', 'volumechange'] as const;
    events.forEach(event => audio.addEventListener(event, update));
    audio.addEventListener('waiting', wait); audio.addEventListener('playing', ready); audio.addEventListener('canplay', ready); audio.addEventListener('error', failed);
    update();
    return () => {
      events.forEach(event => audio.removeEventListener(event, update));
      audio.removeEventListener('waiting', wait); audio.removeEventListener('playing', ready); audio.removeEventListener('canplay', ready); audio.removeEventListener('error', failed);
      audio.pause();
    };
  }, [audioRef]);
  const toggle = async () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (!audio.paused) { audio.pause(); return; }
    try { setError(null); await audio.play(); } catch { setError('Playback could not start. Try again or open the recording in a new tab.'); }
  };
  const stop = () => { const audio = audioRef.current; if (audio) { audio.pause(); audio.currentTime = 0; setState(previous => ({ ...previous, current: 0, playing: false })); } };
  return <>
    {children}
    <StudioAudioDeck title={title} playing={state.playing} playLabel={state.playing ? 'Pause recording' : 'Play recording'} onPlay={() => void toggle()} onStop={stop}
      stopDisabled={!state.playing && state.current === 0} error={error}
      status={state.waiting ? 'Buffering recording…' : state.playing ? 'Listening to the recording' : state.current > 0 ? 'Paused' : 'Ready to listen'}
      timeline={<>
        <div className="mb-2 flex items-center justify-between text-[11px] font-medium text-[var(--studio-text-muted)]"><span>Recording</span><span className="font-mono tabular-nums">{time(state.current)} <span className="opacity-60">/</span> {state.duration ? time(state.duration) : '—:—'}</span></div>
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
