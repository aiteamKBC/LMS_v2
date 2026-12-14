import { useEffect, useState } from 'react';
import { Expand } from 'lucide-react';
import { useAuth } from '@/hooks/useAuth';
import { posterPreview } from '../home/posterPreview';
import type { WeeklyPoster } from '../home/weeklyPoster';
import { useVisibleResource } from './useVisibleResource';
import { Rings } from './Art';
import { StudioDialog } from './StudioDialog';

export function ReferencePoster({ poster }: { poster: WeeklyPoster }) {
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
  return <figure ref={ref} data-component-id={poster.componentId} className="relative mx-auto w-full max-w-sm min-w-0 lg:max-w-none">
    <div className="absolute -right-6 -top-6 h-full w-full rounded-[2px] bg-forest pattern-grid-light" aria-hidden="true" />
    <Rings className="absolute -bottom-16 -left-16 h-48 w-48" count={7} opacity={0.3} /><div className="absolute -left-3 top-10 h-24 w-3 bg-quiz" aria-hidden="true" />
    <button onClick={() => setOpen(true)} className="group relative block w-full overflow-hidden rounded-[2px] shadow-[0_30px_60px_-30px_var(--brand-deep)]" aria-label="View full poster">
      {image ? <img src={image} alt={poster.title} className="block aspect-[3/4] h-auto w-full bg-card object-contain transition duration-700 group-hover:scale-[1.03]" />
        : <span className="grid aspect-[3/4] place-items-center bg-reading p-6 text-sm">{error || 'Loading weekly poster…'}</span>}
    </button>
    <figcaption className="relative mt-4 flex items-center justify-between gap-3"><span className="min-w-0 truncate text-xs text-muted-foreground">Weekly poster</span><button onClick={() => setOpen(true)} className="inline-flex shrink-0 items-center gap-1.5 border-b border-primary pb-0.5 text-sm font-semibold text-primary"><Expand size={16} />View poster</button></figcaption>
    {open && <StudioDialog title={`Weekly poster — ${poster.title}`} onClose={() => setOpen(false)}>
      <div className="p-3">{image && <img src={image} alt={poster.title} className="max-h-[85vh] w-full object-contain" />}<a className="block p-3 text-sm underline" href={poster.url} target="_blank" rel="noopener noreferrer">Open original poster</a></div>
    </StudioDialog>}
  </figure>;
}
