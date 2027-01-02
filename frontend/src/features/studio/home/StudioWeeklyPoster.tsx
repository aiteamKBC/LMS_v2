import { useEffect, useRef, useState } from 'react';
import type { WeeklyPoster } from './weeklyPoster';
import { posterPreview } from './posterPreview';
import { useAuth } from '@/hooks/useAuth';

/** Cover-only document rendering: never mount an activity lifecycle or timer. */
export default function StudioWeeklyPoster({ poster, scope }: { poster: WeeklyPoster; scope: string }) {
  const { auth } = useAuth();
  const accountId = auth.account?.id;
  const root = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const documentKey = `${accountId}:${scope}:${poster.url}:${poster.version}`;
  const [preview, setPreview] = useState({ key: '', image: '', failed: false });
  const image = preview.key === documentKey ? preview.image : '';
  const failed = preview.key === documentKey && preview.failed;
  useEffect(() => {
    if (!root.current) return;
    if (typeof IntersectionObserver === 'undefined') { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect(); }
    }, { rootMargin: '100px' });
    observer.observe(root.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (!visible || accountId == null) return;
    let active = true;
    posterPreview(`${accountId}:${scope}`, poster.url, poster.version).then(result => { if (active) setPreview({ key: documentKey, image: result, failed: false }); })
      .catch(() => { if (active) setPreview({ key: documentKey, image: '', failed: true }); });
    return () => { active = false; };
  }, [visible, accountId, scope, documentKey, poster.url, poster.version]);
  return <div ref={root} className="mx-auto w-full max-w-md self-center lg:mx-0">
    <a href={poster.url} target="_blank" rel="noopener noreferrer" aria-label={`View full weekly poster: ${poster.title}`}
      className="block rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--studio-focus)]">
      {image ? <img src={image} alt={`Weekly poster: ${poster.title}`} className="mx-auto h-auto max-h-96 w-full rounded-xl object-contain" />
        : <span className="flex min-h-24 items-center justify-center px-4 text-center text-sm text-[var(--studio-text-muted)]">{failed ? 'Preview unavailable · Open weekly poster' : 'Loading weekly poster…'}</span>}
    </a>
  </div>;
}
