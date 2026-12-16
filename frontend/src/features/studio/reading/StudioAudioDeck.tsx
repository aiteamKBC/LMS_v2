import type { ReactNode } from 'react';
import { Headphones, Pause, Play, Square } from 'lucide-react';

const control = 'inline-flex h-12 w-12 items-center justify-center !rounded-full border border-[var(--studio-border-strong)] !bg-[var(--studio-surface)] text-[var(--studio-content-ink)] shadow-sm transition hover:!bg-[var(--studio-content-surface)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--studio-focus)] disabled:cursor-not-allowed disabled:opacity-40';

/** Presentation only: speech and recordings keep their existing playback engines. */
export function StudioAudioDeck({ title, status, playing, playLabel, onPlay, onStop, stopDisabled, disabled, error, children, timeline }: {
  title: string; status: string; playing: boolean; playLabel: string;
  onPlay: () => void; onStop: () => void; stopDisabled?: boolean; disabled?: boolean;
  error?: string | null; children?: ReactNode; timeline?: ReactNode;
}) {
  return <div data-studio-tone="audio" className="studio-audio-deck overflow-hidden rounded-[1.75rem] border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-4 shadow-[var(--studio-audio-shadow)] sm:p-5">
    {timeline && <div className="mb-5 rounded-2xl border border-[var(--studio-teal-border)] bg-[var(--studio-surface)] px-4 py-3">{timeline}</div>}
    <div className="studio-audio-deck-layout grid items-center gap-5 min-[600px]:grid-cols-[minmax(0,1fr)_11rem]">
      <div className="studio-audio-deck-content min-w-0 space-y-4">
        <div className="studio-audio-deck-display rounded-2xl border border-[var(--studio-surface)] bg-[var(--studio-content-surface)] p-4 shadow-inner sm:p-5">
          <div className="mb-3 flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[.18em] text-[var(--studio-text-muted)]">
            <span aria-hidden="true" className={`h-2 w-2 rounded-full ${playing ? 'bg-[var(--studio-content-ink)]' : 'bg-[var(--studio-wave-muted)]'}`} />
            {playing ? 'Playing' : status === 'Paused' ? 'Paused' : 'Ready'}
            <Headphones size={14} aria-hidden="true" className="ml-auto" />
          </div>
          <p className="break-words text-base font-semibold leading-snug text-[var(--studio-heading)]">{title}</p>
          <p role={error ? 'alert' : 'status'} className={`mt-3 text-sm leading-relaxed ${error ? 'text-red-800' : 'text-[var(--studio-text-muted)]'}`}>{error || status}</p>
        </div>
        {children}
      </div>
      <div className="studio-audio-deck-controls flex items-center justify-center gap-4 min-[600px]:flex-col">
        <div className="studio-audio-deck-disc relative flex h-36 w-36 shrink-0 items-center justify-center rounded-full border border-[var(--studio-border-strong)] bg-[repeating-radial-gradient(circle_at_center,var(--studio-teal-border)_0px,var(--studio-teal-border)_3px,var(--studio-content-surface)_4px,var(--studio-content-surface)_7px)] shadow-[var(--studio-audio-disc-shadow)] sm:h-40 sm:w-40">
          <button data-studio-guide="reading-play" type="button" aria-label={playLabel} disabled={disabled} onClick={onPlay}
            className="flex h-20 w-20 items-center justify-center !rounded-full border-4 border-[var(--studio-teal-border)] !bg-[var(--studio-content-ink)] !text-[var(--studio-on-accent)] shadow-[var(--studio-audio-button-shadow)] transition hover:!bg-[var(--studio-content-ink)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--studio-focus)] disabled:cursor-not-allowed disabled:opacity-40">
            {playing ? <Pause size={28} fill="currentColor" aria-hidden="true" /> : <Play size={30} fill="currentColor" aria-hidden="true" className="ml-1" />}
          </button>
        </div>
        <div className="flex flex-col items-center gap-1.5 min-[600px]:flex-row min-[600px]:gap-2">
          <button type="button" aria-label="Stop" className={control} disabled={stopDisabled} onClick={onStop}><Square size={17} fill="currentColor" aria-hidden="true" /></button>
          <span className="text-xs font-medium text-[var(--studio-text-muted)]">Stop</span>
        </div>
      </div>
    </div>
  </div>;
}
