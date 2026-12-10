import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { studioContentTone } from '../shared/contentTone';
import { Link } from 'react-router-dom';
import { ArrowRight, ClipboardCheck, Headphones, MessageSquareText, Play } from 'lucide-react';
import { componentContentKind } from '@/utils/learnerJourney';
import { studioStatusLabel } from '../learning/model';
import { pointResourceTitle } from './presentation';
import type { PointActivity } from './workspace';

export function PointActivityCard({ activity, topic, href }: { activity: PointActivity; topic: string; href: string }) {
  const kind = componentContentKind(activity.type);
  const video = !activity.isQuiz && kind === 'video';
  const audio = !activity.isQuiz && kind === 'audio';
  const reflection = !activity.isQuiz && kind === 'reflection';
  const Icon = activity.isQuiz ? ClipboardCheck : audio ? Headphones : reflection ? MessageSquareText : Play;
  const label = activity.isQuiz ? 'Start Quiz' : video ? 'Watch Video' : audio ? 'Listen' : reflection ? 'Start Reflection' : 'Open activity';
  const action = activity.contentAvailable ? <Link to={href} className={`!inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-[var(--studio-content-ink)] text-[var(--studio-on-accent)] px-4 py-2 text-sm font-semibold ${video ? 'mt-3' : 'shrink-0'}`}>{label}<ArrowRight size={15} aria-hidden="true" /></Link> : <p className="text-sm text-[var(--studio-text-muted)]">Content unavailable</p>;
  return <article data-studio-tone={studioContentTone(activity.type, activity.isQuiz)} data-component-id={activity.id} className={`overflow-hidden rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] ${video ? '' : 'flex flex-wrap items-center gap-4 p-4'}`}>
    {video ? <div className="relative grid aspect-[16/6] place-items-center bg-[var(--studio-content-surface)] text-[var(--studio-content-ink)]">
      <Play size={32} strokeWidth={1.3} aria-hidden="true" />
      <span className="absolute bottom-3 left-3 rounded-lg bg-[var(--studio-surface)] px-2 py-1 text-xs font-medium">Video</span>
    </div> : <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-[var(--studio-content-surface)]"><Icon size={21} aria-hidden="true" /></span>}
    <div className={video ? 'p-4' : 'min-w-0 flex-1 basis-48'}><h3 className="text-sm font-semibold leading-6">{pointResourceTitle(activity, topic)}</h3>
      <StudioRequiredBadge hours={activity.expectedHours} />
      <p className="mt-1 text-xs text-[var(--studio-text-muted)]">{studioStatusLabel(activity.status)}</p>
      {video && action}
    </div>
    {!video && action}
  </article>;
}
