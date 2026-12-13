import { ArrowUpRight, Music, Play } from 'lucide-react';
import { BookArt, DocsArt, MicArt, Waves } from './Art';
import { StatusPill } from './common';
import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import type { Activity } from './model';
export type Resource = Activity & { kind: 'song' | 'podcast' | 'book' | 'pdf' | 'slides'; subtitle: string };
export function EssentialTile({ r, done, onOpen, weeklyLayout = false }: { r: Resource; done: boolean; onOpen: () => void; weeklyLayout?: boolean }) {
  const meta = r.minutes ? `${r.minutes} min` : "";
  const doneTag = <><StudioRequiredBadge hours={r.canonical.expectedHours} />{done && <StatusPill done label="Done" />}{!r.canonical.contentAvailable && <span className="text-xs">Content unavailable</span>}</>;
  if (r.kind === "song")
    return (
      <article data-component-id={r.id} aria-label="Song of the Week" className="lift group relative overflow-hidden bg-audio p-6 md:col-span-4 md:row-span-1">
        <Waves className="absolute inset-x-0 bottom-0 h-32 w-full transition duration-700 group-hover:scale-y-125" />
        <div className="relative flex h-full flex-col">
          <p className="flex items-center gap-2 text-xs font-semibold text-audio-ink"><Music className="h-4 w-4" />Song of the Week</p>
          <h3 className="mt-3 max-w-md font-display text-2xl leading-tight sm:text-3xl">{r.title}</h3>
          <p className="mt-1 text-sm text-muted-foreground">{r.subtitle}</p>
          <div className="mt-auto flex items-center gap-3 pt-6">
            <button disabled={!r.canonical.contentAvailable} onClick={onOpen} aria-label={`Play ${r.title}`} className="grid h-12 w-12 place-items-center rounded-full bg-forest text-primary-foreground transition group-hover:scale-105"><Play className="ml-0.5 h-5 w-5" /></button>
            <span className="text-sm font-semibold">Play</span><span className="text-xs text-muted-foreground">{meta}</span>{doneTag}
          </div>
        </div>
      </article>
    );
  if (r.kind === "podcast")
    return (
      <article data-component-id={r.id} aria-label="Podcast of the Week" className="lift group relative overflow-hidden bg-brand-deep p-6 text-primary-foreground md:col-span-2 md:row-span-2">
        <div className="pattern-grid-light absolute inset-0" aria-hidden />
        <div className={`${weeklyLayout ? 'hidden md:block ' : ''}absolute -right-10 bottom-0 h-64 w-48 rounded-t-full bg-info opacity-90`} aria-hidden />
        <MicArt className={`${weeklyLayout ? 'hidden md:block ' : ''}absolute -right-2 bottom-2 h-48 w-36 transition duration-700 group-hover:-translate-y-1`} />
        <div className="relative flex h-full flex-col">
          <p className="text-xs font-semibold text-quiz">Podcast of the Week</p>
          <h3 className="mt-3 font-display text-2xl leading-tight">{r.title}</h3>
          <p className="mt-2 max-w-[14rem] text-sm opacity-75">{r.subtitle}</p>
          <div className="mt-auto pt-8"><p className="text-xs opacity-70">{meta}</p>
            <button disabled={!r.canonical.contentAvailable} onClick={onOpen} className="mt-2 inline-flex items-center gap-2 bg-quiz px-4 py-2 text-sm font-semibold text-brand-deep transition hover:gap-3">Listen <ArrowUpRight className="h-4 w-4" /></button>
            <div className="mt-2">{doneTag}</div>
          </div>
        </div>
      </article>
    );
  if (r.kind === "book")
    return (
      <article data-component-id={r.id} aria-label="Book Chapter" className="lift group relative overflow-hidden bg-reading p-6 md:col-span-2">
        <div className="pattern-paper absolute inset-0" aria-hidden />
        <BookArt className="absolute -bottom-4 -right-6 w-40 transition duration-700 group-hover:-rotate-3" />
        <div className="relative flex h-full flex-col">
          <p className="text-xs font-semibold text-reading-ink">Book Chapter</p>
          <h3 className="mt-2 max-w-[13rem] font-display text-xl leading-snug">{r.title}</h3>
          <p className="mt-1 max-w-[13rem] text-xs text-muted-foreground">{r.subtitle} · {meta}</p>
          <div className="mt-auto flex items-center gap-2 pt-5"><button disabled={!r.canonical.contentAvailable} onClick={onOpen} className="border-b-2 border-reading-ink pb-0.5 text-sm font-semibold text-reading-ink">Read chapter</button>{doneTag}</div>
        </div>
      </article>
    );
  return (
    <article data-component-id={r.id} aria-label={r.kind === 'slides' ? 'PowerPoint of the Week' : 'Weekly PDF'} className="lift group relative overflow-hidden border border-quiz-ink/15 bg-quiz p-6 md:col-span-2">
      <div className="pattern-lines absolute inset-0 opacity-70" aria-hidden />
      <DocsArt className={`${r.kind === 'slides' ? 'md:hidden lg:block ' : ''}absolute -right-3 -top-2 w-28 transition duration-700 group-hover:rotate-3`} />
      <div className="relative flex h-full flex-col">
        <p className="text-xs font-semibold text-quiz-ink">{r.kind === 'slides' ? 'PowerPoint of the Week' : 'Weekly PDF'}</p>
        <h3 className="mt-2 max-w-[12rem] font-semibold leading-snug">{r.title}</h3>
        {(r.subtitle || meta) && <p className="mt-1 text-xs text-muted-foreground">{[r.subtitle, meta].filter(Boolean).join(' · ')}</p>}
        <div className="mt-auto flex items-center gap-2 pt-5"><button disabled={!r.canonical.contentAvailable} onClick={onOpen} className="bg-card px-3 py-1.5 text-sm font-semibold text-quiz-ink shadow-soft">{r.kind === 'slides' ? 'View slides' : 'View PDF'}</button>{doneTag}</div>
      </div>
    </article>
  );
}
