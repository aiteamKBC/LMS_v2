import { useEffect, useState } from 'react';
import { loadRecordingPeaks } from './recordingAudioPeaks';

const time = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

export function RecordingWaveform({ source, duration, current, onSeek }: {
  source: string; duration: number; current: number; onSeek: (seconds: number) => void;
}) {
  const [waveform, setWaveform] = useState<{ source: string; peaks: number[] | null; failed: boolean }>({ source: '', peaks: null, failed: false });
  useEffect(() => {
    if (!source || !duration) return;
    const controller = new AbortController();
    if (typeof OfflineAudioContext === 'undefined' || duration > 30 * 60) {
      setWaveform({ source, peaks: null, failed: true });
      return;
    }
    loadRecordingPeaks(source, controller.signal).then(peaks => {
      if (!controller.signal.aborted) setWaveform({ source, peaks, failed: false });
    }).catch(() => {
      if (!controller.signal.aborted) setWaveform({ source, peaks: null, failed: true });
    });
    return () => controller.abort();
  }, [source, duration]);
  const peaks = waveform.source === source ? waveform.peaks : null;
  const failed = waveform.source === source && waveform.failed;
  const progress = duration ? Math.min(1, Math.max(0, current / duration)) : 0;
  return <div>
    <div className="group relative h-24 overflow-hidden rounded-xl border border-[var(--studio-brand-border)] bg-gradient-to-b from-[var(--studio-surface)] to-[var(--studio-accent-surface)] focus-within:ring-2 focus-within:ring-[var(--studio-focus)] focus-within:ring-offset-2">
      <svg aria-hidden="true" viewBox="0 0 1000 96" preserveAspectRatio="none" className="absolute inset-0 h-full w-full">
        {[24, 48, 72].map(y => <line key={y} x1="0" x2="1000" y1={y} y2={y} stroke="var(--studio-brand-border)" strokeWidth=".7" />)}
        {peaks?.map((peak, index) => {
          const x = (index + 0.5) * 1000 / peaks.length;
          const height = Math.max(1, peak * 66);
          return <line key={index} x1={x} x2={x} y1={48 - height / 2} y2={48 + height / 2}
            stroke={index / peaks.length < progress ? 'var(--studio-accent-ink)' : 'var(--studio-wave-muted)'} strokeWidth="2" />;
        })}
      </svg>
      {!peaks && <span className="pointer-events-none absolute inset-0 flex items-center justify-center px-6 text-center text-xs text-[var(--studio-text-muted)]">{failed ? 'Waveform unavailable · seeking still available' : 'Loading waveform…'}</span>}
      <span aria-hidden="true" className="pointer-events-none absolute bottom-0 top-0 w-0.5 bg-[var(--studio-accent-strong)]" style={{ left: `${progress * 100}%`, transform: 'translateX(-50%)' }}>
        <span className="absolute -left-[3px] top-1 h-2 w-2 rounded-full bg-[var(--studio-accent-strong)]" />
      </span>
      <input type="range" aria-label="Recording position" aria-valuetext={`${time(current)} of ${time(duration)}`} min={0} max={duration || 0} step={0.1}
        value={current} disabled={!duration} onChange={event => onSeek(Number(event.target.value))}
        className="absolute inset-0 m-0 h-full w-full cursor-pointer opacity-0 disabled:cursor-not-allowed" />
    </div>
    <div aria-hidden="true" className="mt-2 flex justify-between font-mono text-[10px] tabular-nums text-[var(--studio-text-muted)]">
      {[0, 0.25, 0.5, 0.75, 1].map(fraction => <span key={fraction}>{duration ? time(duration * fraction) : '—:—'}</span>)}
    </div>
  </div>;
}
