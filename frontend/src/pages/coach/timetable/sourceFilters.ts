/**
 * Coach calendar filters and meeting type presentation. Curriculum review
 * types use the same buckets as the learner calendar. Outlook-only rows
 * use the feed's display category for filtering, colours and icons.
 * Scheduling and review actions use the original event and its identity.
 */
import {
  buildReviewTypeLookup,
  isReviewFilterKey,
  reviewBucketFor,
  reviewClassification,
  reviewTypeBuckets,
  SYSTEM_REVIEW_TYPE_IDS,
  type ReviewFilterKey,
  type ReviewTypeClassifiedEvent,
  type ReviewTypeLookup,
} from '@/lib/reviewTypeFilters';
import { getMeetingTypeKey, meetingTypeLabelForEvent } from './calendarColors';

/** Fixed event-domain sources. */
export type NonReviewSourceFilter = 'all' | 'live-session' | 'catch-up' | 'student-support' | 'first-session' | 'lms-introduction' | 'gateway' | 'eligibility-review' | 'other';
export type SourceFilter = NonReviewSourceFilter | ReviewFilterKey;

/** What this module needs off a timetable event. The page's `TimetableEvent`
 *  satisfies it structurally, so there is no import cycle. */
export interface CoachFilterableEvent extends ReviewTypeClassifiedEvent {
  type?: string;
  outlook?: { category: string };
}

export const NON_REVIEW_SOURCE_FILTER_ORDER: NonReviewSourceFilter[] = [
  'all', 'live-session', 'catch-up', 'student-support', 'first-session', 'lms-introduction', 'gateway', 'eligibility-review', 'other',
];

export const NON_REVIEW_SOURCE_FILTER_LABELS: Record<NonReviewSourceFilter, string> = {
  all: 'All Sources',
  'live-session': 'Live Sessions',
  'catch-up': 'Catch-up',
  'student-support': 'Support',
  'first-session': 'First Session',
  'lms-introduction': 'LMS Introduction',
  gateway: 'Gateway Session',
  'eligibility-review': 'Eligibility Review',
  other: 'Other',
};

export const NON_REVIEW_SOURCE_FILTER_DOTS: Record<NonReviewSourceFilter, string> = {
  all: 'bg-foreground-400',
  'live-session': 'bg-violet-500',
  'catch-up': 'bg-red-500',
  'student-support': 'bg-blue-500',
  'first-session': 'bg-indigo-500',
  'lms-introduction': 'bg-emerald-500',
  gateway: 'bg-violet-500',
  'eligibility-review': 'bg-teal-500',
  other: 'bg-slate-500',
};

/** Display names for the routing `source` values -- used by the schedule
 *  modal, the "Upcoming events" list and the session labels. These are the
 *  SCHEDULING vocabulary, not filters: a coach schedules an "MCR" slot, and
 *  that stays true however many Review Types exist. */
export const EVENT_SOURCE_LABELS: Record<string, string> = {
  outlook: 'Outlook',
  'live-session': 'Live Sessions',
  mcr: 'MCR',
  'progress-review': 'Progress Reviews',
  review: 'Reviews',
  'catch-up': 'Catch-up',
  'student-support': 'Support',
  'lms-introduction': 'LMS Introduction',
  other: 'Other',
};

export function eventSourceLabel(source?: string): string {
  return EVENT_SOURCE_LABELS[source || ''] || 'Session';
}

/**
 * Translate a legacy schedule deep-link (`?source=mcr`) into a filter value.
 *
 * The intent arrives as a routing source because that is what the scheduler
 * and its links have always spoken. Review sources have no single filter any
 * more, so this finds the bucket the matching events actually landed in;
 * `all` when none are loaded. The only place a legacy source is read to pick
 * a filter, and it is unavoidable for backward compatibility.
 */
export function filterForScheduleIntent(
  intentSource: string,
  events: CoachFilterableEvent[],
): SourceFilter {
  if (isSourceFilterValue(intentSource)) return intentSource;
  const match = events.find((event) => event.source === intentSource);
  return (match && reviewBucketFor(match, buildReviewTypeLookup(events))) || 'all';
}

export interface CoachSourceChip {
  value: SourceFilter;
  /** Chip text. */
  label: string;
  /** Longer form, for the tooltip and the active-filter summary. */
  longLabel: string;
  dot: string;
}

export function isSourceFilterValue(value?: string): value is SourceFilter {
  if (!value) return false;
  if (isReviewFilterKey(value)) return true;
  return NON_REVIEW_SOURCE_FILTER_ORDER.includes(value as NonReviewSourceFilter);
}

const monthlyType = { source: 'mcr', reviewTypeId: SYSTEM_REVIEW_TYPE_IDS.MCM };
const progressType = { source: 'progress-review', reviewTypeId: SYSTEM_REVIEW_TYPE_IDS.PR };
const outlookTypes = new Map<string, CoachFilterableEvent>([
  ['MCM', monthlyType], ['PR', progressType], ['LECTURE', { source: 'live-session' }],
  ['SUPPORT', { source: 'student-support' }], ['CATCH_UP', { source: 'catch-up' }],
]);

/** Filter, colour and icon use this projection. Booking actions use the original row. */
function calendarDisplayType(event: CoachFilterableEvent): CoachFilterableEvent {
  if (event.source === 'outlook') return outlookTypes.get(event.outlook?.category) ?? { source: 'other' };
  const { reviewTypeId } = reviewClassification(event);
  if (reviewTypeId === monthlyType.reviewTypeId) return monthlyType;
  if (reviewTypeId === progressType.reviewTypeId) return progressType;
  return event;
}

export function coachMeetingTypeKey(event: CoachFilterableEvent) {
  return getMeetingTypeKey(calendarDisplayType(event));
}

export function coachMeetingTypeLabel(event: CoachFilterableEvent) {
  return meetingTypeLabelForEvent(calendarDisplayType(event));
}

export function eventMatchesSourceFilter(row: CoachFilterableEvent, source: SourceFilter, lookup?: ReviewTypeLookup): boolean {
  if (source === 'all') return true;
  const event = calendarDisplayType(row);
  if (isReviewFilterKey(source)) return reviewBucketFor(event, lookup) === source;
  if (source === 'live-session') return event.source === 'live-session' || event.type === 'live-session';
  // A review event never answers to a non-review chip, whatever its legacy
  // routing source says.
  if (reviewBucketFor(event)) return false;
  if (source === 'student-support') return event.source === 'student-support' || event.type === 'welfare';
  if (source === 'other') return event.type !== 'welfare' && event.type !== 'live-session'
    && !NON_REVIEW_SOURCE_FILTER_ORDER.some(value => value !== 'other' && value === event.source);
  return event.source === source;
}

/**
 * Every chip the Source row shows, in display order: the fixed non-review
 * sources in the order they have always been in, with the Review Type buckets
 * sitting exactly where the old mcr / progress-review / review trio sat.
 *
 * Built from the whole loaded dataset rather than the visible range, so a
 * bucket does not vanish and reappear as the coach pages between months -- it
 * stays on screen reading 0, which is how every fixed chip already behaves.
 */
export function buildCoachSourceChips(events: CoachFilterableEvent[], lookup = buildReviewTypeLookup(events)): CoachSourceChip[] {
  const fixed = (value: NonReviewSourceFilter): CoachSourceChip => ({
    value,
    label: NON_REVIEW_SOURCE_FILTER_LABELS[value],
    longLabel: NON_REVIEW_SOURCE_FILTER_LABELS[value],
    dot: NON_REVIEW_SOURCE_FILTER_DOTS[value],
  });
  const loadedBuckets = new Set(events.map(event => reviewBucketFor(calendarDisplayType(event), lookup)));
  const reviewChips = reviewTypeBuckets(events, lookup, loadedBuckets).map((bucket): CoachSourceChip => ({
    value: bucket.key,
    label: bucket.label,
    longLabel: bucket.label,
    dot: bucket.dot,
  }));
  return [
    fixed('all'),
    fixed('live-session'),
    ...reviewChips,
    fixed('catch-up'),
    fixed('student-support'),
    ...(['first-session', 'lms-introduction', 'gateway', 'eligibility-review'] as const)
      .filter(source => events.some(event => eventMatchesSourceFilter(event, source)))
      .map(fixed),
    fixed('other'),
  ];
}

/** Chips with a count over whichever events are currently in view. */
export function buildCoachSourceOptions<T extends CoachFilterableEvent>(
  loadedEvents: T[],
  visibleEvents: T[],
): Array<CoachSourceChip & { count: number }> {
  const lookup = buildReviewTypeLookup(loadedEvents);
  return buildCoachSourceChips(loadedEvents, lookup).map((chip) => ({
    ...chip,
    count: chip.value === 'all'
      ? visibleEvents.length
      : visibleEvents.filter((event) => eventMatchesSourceFilter(event, chip.value, lookup)).length,
  }));
}

/** Filter to one bucket. `all` keeps everything. */
export function filterBySource<T extends CoachFilterableEvent>(events: T[], source: SourceFilter, lookup = buildReviewTypeLookup(events)): T[] {
  if (source === 'all') return events;
  return events.filter((event) => eventMatchesSourceFilter(event, source, lookup));
}
