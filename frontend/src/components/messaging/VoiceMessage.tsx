import { useEffect, useRef, useState } from 'react';
import { LoaderCircle, Pause, Play } from 'lucide-react';
import styles from './Chat.module.css';
import { clock } from './dates';

/** Only one voice message plays at a time. */
let playing: HTMLAudioElement | null = null;

/** Loads when first played. */
export function VoiceMessage({ url, seconds, sender }: { url: string; seconds: number; sender: string }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [source, setSource] = useState<string>();
  const [state, setState] = useState<'paused' | 'loading' | 'playing' | 'failed'>('paused');
  const [at, setAt] = useState(0);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => () => { if (source) URL.revokeObjectURL(source); }, [source]);

  const start = () => {
    const player = audio.current;
    if (!player) return;
    if (playing !== player) playing?.pause();
    playing = player;
    player.play().catch(() => { if (mounted.current) setState('failed'); });
  };
  // The first play starts once the file is in place.
  useEffect(() => { if (source) start(); }, [source]);

  const toggle = async () => {
    if (state === 'loading') return;
    if (state === 'playing') { audio.current?.pause(); return; }
    if (source) { start(); return; }
    setState('loading');
    try {
      // Fetched whole: some browsers refuse to play an address that cannot send parts of a file.
      const response = await fetch(url, { credentials: 'include' });
      if (!response.ok) throw new Error();
      const made = URL.createObjectURL(await response.blob());
      if (mounted.current) setSource(made); else URL.revokeObjectURL(made);
    } catch {
      if (mounted.current) setState('failed');
    }
  };

  const seek = (value: number) => { setAt(value); if (audio.current) audio.current.currentTime = value; };

  return <div role="group" aria-label={`Voice message from ${sender}, ${clock(seconds)}`} className={styles.voice}>
    <button type="button" onClick={() => void toggle()} aria-label={state === 'playing' ? 'Pause' : 'Play'} title={state === 'playing' ? 'Pause' : 'Play'} className={`${styles.round} ${styles.play}`}>
      {state === 'loading' ? <LoaderCircle size={18} aria-hidden="true" className="animate-spin" />
        : state === 'playing' ? <Pause size={18} aria-hidden="true" /> : <Play size={18} aria-hidden="true" />}
    </button>
    <input type="range" min={0} max={seconds} step={0.1} value={Math.min(at, seconds)} disabled={!source} aria-label="Position" aria-valuetext={clock(at)} onChange={event => seek(Number(event.target.value))} />
    <span className="w-8 shrink-0 text-xs tabular-nums">{clock(at || state === 'playing' ? at : seconds)}</span>
    {state === 'failed' && <p role="alert" className="w-full text-xs italic">This voice message could not be played.</p>}
    <audio ref={audio} src={source} onPlay={() => setState('playing')} onPause={() => setState('paused')} onError={() => { if (source) setState('failed'); }}
      onTimeUpdate={event => setAt(event.currentTarget.currentTime)} onEnded={() => { setState('paused'); setAt(0); }} />
  </div>;
}
