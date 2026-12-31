import { Check, ChevronDown, Play } from "lucide-react";
import { Cover, Rings, Topo, Waveform } from "./Art";
import { ActivityVideoArtwork } from './ActivityVideoArtwork';
import type { Activity, Point } from "./model";
import { isReadingRoomAudio } from './model';
import { tutorConversationMapping } from './tutorConversationMapping';
import { QuizCard } from "./QuizCard";
import { PointGuidance } from "./PointGuidance";
import { useState, type ReactNode } from "react";
import { StudioRequiredBadge } from "../shared/StudioRequiredBadge";
import { studioStatusLabel } from "../learning/model";

import cn from "clsx";
import { activityMeta, fmtClock } from "./activityPresentation";
import { Duration, ProgressBar, StatusPill } from "./common";

export interface ActivityHandlers {
  onVideo: (a: Activity) => void;
  onAudio: (a: Activity) => void;
  onOther: (a: Activity) => void;
  onReading: (a: Activity, pointId: string) => void;
  onQuiz: (a: Activity) => void;
  onReflection: (a: Activity) => void;
  renderAudio?: (a: Activity) => ReactNode;
}

const groups: { key: string; title: string; types: Activity["type"][] }[] = [
  { key: "video", title: "Videos", types: ["video"] },
  { key: "audio", title: "Audio", types: ["podcast", "narrated"] },
  { key: "reading", title: "Readings", types: ["reading"] },
  { key: "slides", title: "PowerPoint presentations", types: ["slides"] },
  { key: "quiz", title: "Quizzes", types: ["quiz"] },
  { key: "reflection", title: "Reflections", types: ["reflection"] },
  { key: "other", title: "Other assigned activities", types: ["other"] },
];

const accents = ["bg-sage", "bg-info", "bg-reading", "bg-audio"];
const patterns = ["pattern-grid", "pattern-dots", "pattern-lines", "pattern-paper"];

export function PointSection({ point, label, handlers, index = 0, feature = false, readingScope, visibleActivityIds, progressActivityIds }: { point: Point; label?: string; handlers: ActivityHandlers; index?: number; feature?: boolean; readingScope?: Activity[]; visibleActivityIds?: ReadonlySet<string>; progressActivityIds?: ReadonlySet<string> }) {
  // An open optional activity stays mounted without entering required progress.
  const progressActivities = progressActivityIds ? point.activities.filter(a => progressActivityIds.has(a.id)) : point.activities;
  const total = progressActivities.length;
  const doneCount = progressActivities.filter((a) => a.canonical.status === "completed").length;
  const pct = total ? Math.round((doneCount / total) * 100) : 0;
  const [collapsed, setCollapsed] = useState(() => label == null && total > 0 && doneCount === total);
  const num = feature ? "CS" : point.number == null ? "—" : String(point.number).padStart(2, "0");
  const Deco = index % 2 ? Rings : Topo;
  // Group only verified Learning Points. Other assigned/case-study sections
  // retain their sequence; canonical activities and Reading Room links stay intact.
  const groupCategories = point.group.point != null && label == null;
  const sections: { group: typeof groups[number]; items: Activity[] }[] = [];
  for (const activity of point.activities) {
    if (visibleActivityIds && !visibleActivityIds.has(activity.id)) continue;
    if (isReadingRoomAudio(activity)) continue;
    const group = groups.find(item => item.types.includes(activity.type));
    if (!group) continue;
    const existing = groupCategories ? sections.find(section => section.group === group) : sections.at(-1);
    if (existing?.group === group) existing.items.push(activity);
    else sections.push({ group, items: [activity] });
  }
  // Keep category first appearance and each category's source order, with
  // quizzes after all learning materials regardless of stored display_order.
  const orderedSections = groupCategories
    ? [...sections.filter(section => section.group.key !== 'quiz'), ...sections.filter(section => section.group.key === 'quiz')]
    : sections;
  const { unresolved: allUnresolved } = tutorConversationMapping(point.activities, '', readingScope);
  const unresolved = allUnresolved.filter(a => !visibleActivityIds || visibleActivityIds.has(a.id));

  return (
    <section id={point.id} data-point-id={point.id} className="relative scroll-mt-24 pb-14 pl-0 md:pl-20">
      {/* journey thread */}
      <span className="absolute bottom-0 left-[1.65rem] top-16 hidden w-px bg-linear-to-b from-primary/40 to-primary/5 md:block" aria-hidden />
      <span className={cn("absolute left-0 top-2 hidden h-14 w-14 place-items-center rounded-full border-2 font-display text-lg md:grid", pct === 100 ? "border-primary bg-primary text-primary-foreground" : "border-primary/30 bg-background text-primary")} aria-hidden>
        {pct === 100 ? <Check className="h-5 w-5" /> : num}
      </span>

      <div className="overflow-hidden rounded-2xl border border-primary/20 bg-white">
      <header className={cn("relative overflow-hidden", feature ? "bg-brand-deep text-primary-foreground" : accents[index % accents.length])}>
        <div className={cn("absolute inset-0", feature ? "pattern-grid-light" : patterns[index % patterns.length], "[mask-image:linear-gradient(to_left,black,transparent_75%)]")} aria-hidden />
        <Deco className="absolute -right-24 -top-24 h-80 w-80" stroke={feature ? "var(--paper)" : "var(--forest)"} opacity={feature ? 0.2 : 0.22} />
        <div className="studio-point-heading relative grid grid-cols-[minmax(0,1fr)_auto] items-start gap-4 p-6 sm:p-8">
          <div className="min-w-0">
            <div className="flex items-baseline gap-4">
              <span className={cn("font-display text-6xl font-light leading-none sm:text-7xl", feature ? "text-quiz" : "text-primary/80")}>{num}</span>
              <p className={cn("text-xs font-semibold", feature ? "text-quiz" : "text-primary")}>{label ?? "Point"}</p>
            </div>
            <h2 className="mt-3 max-w-3xl font-display text-2xl font-medium leading-tight sm:text-[2rem]">{point.title}</h2>
            
            <div className="mt-5 flex max-w-md items-center gap-3">
              <ProgressBar value={pct} className={cn("h-1", feature ? "bg-primary-foreground/20" : "bg-card/70")} tone={feature ? "bg-quiz" : "bg-forest"} />
              <span className="shrink-0 text-sm font-semibold tabular-nums">{pct}%</span>
              <span className={cn("shrink-0 text-xs", feature ? "opacity-70" : "text-muted-foreground")}>{doneCount}/{total}</span>
            </div>
          </div>
          <button
            onClick={() => setCollapsed(value => !value)}
            aria-expanded={!collapsed}
            aria-label={collapsed ? `Expand ${point.title}` : `Collapse ${point.title}`}
            className={cn("grid h-10 w-10 shrink-0 place-items-center rounded-full transition", feature ? "bg-primary-foreground/10 hover:bg-primary-foreground/20" : "bg-card/70 hover:bg-card")}
          >
            <ChevronDown className={cn("h-5 w-5 transition duration-300", collapsed && "-rotate-90")} />
          </button>
        </div>
      </header>

      {!collapsed && (
        <div className="studio-point-content space-y-9 px-4 py-7 sm:px-8 sm:py-8">
          <PointGuidance point={point} />

          {orderedSections.map(({ group: g, items }) => {
            return (
              <div key={items[0].id}>
                <h3 className="mb-4 flex items-center gap-3 text-sm font-semibold text-muted-foreground">{g.title}<span className="font-display text-base text-primary/60">{items.length}</span><span className="h-px flex-1 bg-border" /></h3>
                <div className={cn("grid gap-4", g.key === "video" ? "sm:grid-cols-2 xl:grid-cols-3" : g.key === "audio" || g.key === "reading" ? "md:grid-cols-2 xl:grid-cols-3" : "")}>
                  {items.map((a) => <ActivityCard key={a.id} a={a} pointId={point.id} handlers={handlers} />)}
                </div>
              </div>
            );
          })}
          {!!unresolved.length && <details className="text-sm"><summary>Unmatched assigned conversations ({unresolved.length})</summary>
            <p className="mt-2">These recordings have no verified reading link in this section. You can still open the assigned recording.</p>
            <ul className="mt-2 space-y-2">{unresolved.map(a => <li key={a.id} data-component-id={a.id}>
              <button className="underline" disabled={!a.canonical.contentAvailable} onClick={() => handlers.onAudio(a)}>{a.title}</button>
              {!a.canonical.contentAvailable && <span> — Content unavailable</span>}
            </li>)}</ul>
          </details>}
        </div>
      )}
      </div>
    </section>
  );
}

export function ActivityCard({ a, pointId, handlers }: { a: Activity; pointId: string; handlers: ActivityHandlers }) {
  const done = a.canonical.status === "completed";
  const Icon = activityMeta[a.type].icon;

  if (a.type === "video") {
    const inProgress = a.canonical.status === "in-progress";
    return (
      <article data-component-id={a.id} className="lift group">
        <button disabled={!a.canonical.contentAvailable} onClick={() => handlers.onVideo(a)} className="relative block aspect-video w-full overflow-hidden text-left" aria-label={`Watch ${a.title}`}>
          <ActivityVideoArtwork id={a.id} source={a.canonical.videoUrl} />
          <span className="absolute bottom-3 left-3 grid h-11 w-11 place-items-center rounded-full bg-card/95 text-primary shadow-soft transition group-hover:scale-110"><Play className="ml-0.5 h-4 w-4 fill-current" /></span>
          {a.minutes != null && <span className="absolute right-3 top-3 bg-brand-deep/80 px-2 py-0.5 text-xs font-semibold text-primary-foreground tabular-nums">{fmtClock(a.minutes * 60)}</span>}
          {done && <span className="absolute left-3 top-3 grid h-7 w-7 place-items-center rounded-full bg-forest text-primary-foreground"><Check className="h-4 w-4" /></span>}

        </button>
        <div className="pt-3">
          <h4 className="font-semibold leading-snug">{a.title}</h4><StudioRequiredBadge hours={a.canonical.expectedHours} />
          <p className="mt-1 text-xs text-muted-foreground">{done ? "Watched" : inProgress ? "In progress" : "Not started"} · Video</p>
        </div>
      </article>
    );
  }

  if (a.type === "podcast" || a.type === "narrated") return handlers.renderAudio?.(a) || <AudioCard a={a} onOpen={() => handlers.onAudio(a)} />;

  if (a.type === "quiz") return <QuizCard activity={a} onOpen={() => handlers.onQuiz(a)} />;

  if (a.type === "reflection") {

    return (
      <article data-component-id={a.id} className="relative grid gap-4 overflow-hidden bg-reflect p-5 sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:items-center sm:p-6">
        <div className="pattern-lines absolute inset-0 opacity-50" aria-hidden />
        <span className="relative grid h-12 w-12 place-items-center rounded-full bg-card text-reflect-ink"><Icon className="h-5 w-5" /></span>
        <div className="relative min-w-0">
          <h4 className="font-semibold">{a.title}</h4>
          <StudioRequiredBadge hours={a.canonical.expectedHours} />
          <div className="mt-2"><StatusPill done={done} label={studioStatusLabel(a.canonical.status)} /></div>
        </div>
        <button disabled={!a.canonical.contentAvailable} onClick={() => handlers.onReflection(a)} className="relative border-b-2 border-reflect-ink pb-0.5 text-sm font-semibold text-reflect-ink">
          {a.canonical.contentAvailable ? "Open reflection" : "Content unavailable"}
        </button>
      </article>
    );
  }

  // Reuse the existing document card for readings, slides and other resources.
  return (
    <article data-component-id={a.id} className="lift group relative flex gap-4 overflow-hidden bg-reading p-4">
      <div className="pattern-paper absolute inset-0" aria-hidden />
      <Cover seed={a.id} kind="reading" className="relative h-24 w-[4.8rem] shrink-0 shadow-soft transition duration-500 group-hover:-rotate-2" />
      <div className="relative flex min-w-0 flex-1 flex-col">
        <p className="text-xs font-semibold text-reading-ink">{a.readingKind}</p>
        <h4 className="font-display leading-snug">{a.title}</h4><StudioRequiredBadge hours={a.canonical.expectedHours} />
        <div className="mt-auto flex items-center justify-between gap-2 pt-3">
          <span className="flex flex-wrap items-center gap-2"><Duration minutes={a.minutes} />{done && <StatusPill done label={a.type === 'reading' ? 'Read' : 'Completed'} />}</span>
          <button disabled={!a.canonical.contentAvailable} onClick={() => a.type === "reading" ? handlers.onReading(a, pointId) : handlers.onOther(a)} className="shrink-0 border-b-2 border-reading-ink pb-0.5 text-sm font-semibold text-reading-ink">{!a.canonical.contentAvailable ? "Unavailable" : a.type === "reading" ? "Read" : a.type === 'slides' ? 'View slides' : "Open"}</button>
        </div>
      </div>
    </article>
  );
}

function AudioCard({ a, onOpen }: { a: Activity; onOpen: () => void }) {
  const meta = activityMeta[a.type];
  return <article data-component-id={a.id} className={cn("lift relative overflow-hidden p-4", a.type === "podcast" ? "bg-info" : "bg-audio")}>
    <div className="flex items-center gap-3"><Cover seed={a.id} kind="audio" className="h-16 w-14 shrink-0" />
      <div className="min-w-0 flex-1"><p className="text-xs font-semibold text-audio-ink">{meta.label}</p><h4 className="line-clamp-2 font-semibold leading-snug">{a.title}</h4><StudioRequiredBadge hours={a.canonical.expectedHours} /></div>
      <button disabled={!a.canonical.contentAvailable} onClick={onOpen} aria-label={`Listen to ${a.title}`} className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-forest text-primary-foreground transition hover:scale-105"><Play className="ml-0.5 h-4 w-4 fill-current" /></button>
    </div><div className="relative mt-3"><Waveform seed={a.id} /></div>
    <div className="mt-2 flex items-center justify-between text-xs"><Duration minutes={a.minutes} /><StatusPill done={a.canonical.status === 'completed'} label={studioStatusLabel(a.canonical.status)} /></div>
    {!a.canonical.contentAvailable && <p className="mt-2 text-xs">Content unavailable</p>}
  </article>;
}
