import { useEffect, useState } from 'react';
import { Expand } from 'lucide-react';
import { useAuth } from '@/hooks/useAuth';
import { posterPreview } from '../home/posterPreview';
import type { WeeklyPoster } from '../home/weeklyPoster';
import { useVisibleResource } from './useVisibleResource';
import { StudioDialog } from './StudioDialog';

export function ReferencePoster({ poster, weekNumber, weekLabel }: { poster: WeeklyPoster; weekNumber: number; weekLabel?: string }) {
  const { auth } = useAuth();
  const { ref, visible } = useVisibleResource();
  const [image, setImage] = useState('');
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!visible || auth.account?.id == null) return;
    let active = true;
    setImage(''); setError('');
    posterPreview(`${auth.account.id}:${poster.componentId}`, poster.url, poster.version)
      .then(value => { if (active) setImage(value); }).catch(() => { if (active) setError('Poster preview is unavailable. Open the original document.'); });
    return () => { active = false; };
  }, [visible, auth.account?.id, poster.componentId, poster.url, poster.version]);
  return <figure ref={ref} data-component-id={poster.componentId} className="relative mx-auto w-full max-w-sm min-w-0 border border-border bg-card p-3.5 shadow-[0_12px_28px_-16px_var(--brand-deep)] lg:max-w-none">
    <div className="mb-3 flex items-center justify-between gap-3 border-b border-border pb-3 text-[9px] font-medium uppercase tracking-[0.16em] text-primary">
      <span>Weekly cover</span><span>{weekLabel ?? `Week ${String(weekNumber).padStart(2, '0')}`}</span>
    </div>
    <button onClick={() => setOpen(true)} className="block w-full" aria-label="View full poster">
      {image ? <img src={image} alt={poster.title} className="block h-auto w-full object-contain" />
        : <span className="grid aspect-[3/4] place-items-center bg-reading p-6 text-sm">{error || 'Loading weekly poster…'}</span>}
    </button>
    <figcaption className="mt-3 flex items-center justify-between gap-3"><span className="min-w-0 truncate text-[11px] text-muted-foreground">Weekly poster</span><button onClick={() => setOpen(true)} className="inline-flex shrink-0 items-center gap-1.5 border-b border-primary pb-0.5 text-sm font-medium text-primary"><Expand size={14} />View poster</button></figcaption>
    {open && <StudioDialog title={`Weekly poster — ${poster.title}`} onClose={() => setOpen(false)}>
      <div className="p-3">{image && <img src={image} alt={poster.title} className="max-h-[85vh] w-full object-contain" />}<a className="block p-3 text-sm underline" href={poster.url} target="_blank" rel="noopener noreferrer">Open original poster</a></div>
    </StudioDialog>}
  </figure>;
}
