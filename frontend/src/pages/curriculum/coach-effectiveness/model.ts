import type { CoachEffectivenessReview } from '@/api/coachingQualityReviews';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';

type Rating = CoachEffectivenessReview['criteria'][number]['rating'];
type Criterion = { key: string; id: string; label: string; formTitle: string; rating: Rating; reviewId: string };
type TransitionCounts = { resolved: number; improving: number; repeated: number; worsened: number };
const businessMonthFormatter = new Intl.DateTimeFormat('en-GB', {
  timeZone: BUSINESS_TIME_ZONE, year: 'numeric', month: '2-digit',
});
// Every filter change asks for the month of each review again; Intl formatting is slow,
// so remember the result per instant (bounded so a long session cannot grow it forever).
const businessMonthCache = new Map<string, string>();
export function businessMonth(instant: string) {
  const cached = businessMonthCache.get(instant);
  if (cached !== undefined) return cached;
  const parts = businessMonthFormatter.formatToParts(new Date(instant));
  const month = `${parts.find((part) => part.type === 'year')?.value}-${parts.find((part) => part.type === 'month')?.value}`;
  if (businessMonthCache.size >= 50000) businessMonthCache.clear();
  businessMonthCache.set(instant, month);
  return month;
}
const businessDateFormatter = new Intl.DateTimeFormat('en-GB', {
  timeZone: BUSINESS_TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit',
});
export function businessDate(instant: string) {
  const parts = businessDateFormatter.formatToParts(new Date(instant));
  return `${parts.find((part) => part.type === 'year')?.value}-${parts.find((part) => part.type === 'month')?.value}-${parts.find((part) => part.type === 'day')?.value}`;
}
export type QualityPeriod = { month?: string; start?: string; end?: string };
export function inQualityPeriod(instant: string, period: QualityPeriod) {
  if (period.month && businessMonth(instant) !== period.month) return false;
  if (!period.start && !period.end) return true;
  const date = businessDate(instant);
  return (!period.start || date >= period.start) && (!period.end || date <= period.end);
}
export type MeetingTrend = {
  key: string; coachEmail: string; coachName: string; startsAt: string; reviewIds: string[];
  red: number; amber: number; green: number; gold: number;
  resolved: number; improving: number; repeated: number; worsened: number;
  transitionsByOrigin: Record<'red' | 'amber', TransitionCounts>;
};
export type RepeatedCriterion = {
  key: string; coachEmail: string; coachName: string; formTitle: string; label: string; rating: Rating;
  occurrences: number; redOccurrences: number; amberOccurrences: number;
  lastReviewId: string; lastStartsAt: string;
};

export type MonthlyRatings = {
  month: string; red: number; amber: number; green: number; gold: number; assessed: number;
};
export function ratingsByMonth(meetings: MeetingTrend[]): MonthlyRatings[] {
  const months = new Map<string, MonthlyRatings>();
  for (const meeting of meetings) {
    const month = businessMonth(meeting.startsAt);
    const row = months.get(month) ?? { month, red: 0, amber: 0, green: 0, gold: 0, assessed: 0 };
    for (const rating of ['red', 'amber', 'green', 'gold'] as const) {
      row[rating] += meeting[rating];
      row.assessed += meeting[rating];
    }
    months.set(month, row);
  }
  return [...months.values()].sort((left, right) => left.month.localeCompare(right.month));
}

export function coachSummaryRows(meetings: MeetingTrend[], recurringCriteria: RepeatedCriterion[]) {
  const rows = new Map<string, {
    email: string; name: string; meetings: number; red: number; amber: number;
    recurring: number; compared: number; improved: number; declined: number;
  }>();
  for (const meeting of meetings) {
    const email = meeting.coachEmail.toLowerCase();
    const row = rows.get(email) ?? { email, name: meeting.coachName, meetings: 0, red: 0, amber: 0,
      recurring: 0, compared: 0, improved: 0, declined: 0 };
    row.meetings += 1;
    row.red += meeting.red;
    row.amber += meeting.amber;
    row.compared += meeting.resolved + meeting.improving + meeting.repeated + meeting.worsened;
    row.improved += meeting.resolved + meeting.improving;
    row.declined += meeting.worsened;
    rows.set(email, row);
  }
  for (const issue of recurringCriteria) {
    const row = rows.get(issue.coachEmail.toLowerCase());
    if (row) row.recurring += 1;
  }
  return [...rows.values()].map((row) => ({ ...row,
    improvedPercent: row.compared ? Math.round(row.improved / row.compared * 100) : null,
    declinedPercent: row.compared ? Math.round(row.declined / row.compared * 100) : null,
  }));
}

export function improvementTrend(meetings: MeetingTrend[], coachEmail: string, ratingFilter: 'red' | 'amber' | null = null) {
  const months = new Map<string, { month: string; compared: number; improved: number; declined: number }>();
  for (const meeting of meetings) {
    if (coachEmail && meeting.coachEmail.toLowerCase() !== coachEmail.toLowerCase()) continue;
    const movement = ratingFilter ? meeting.transitionsByOrigin[ratingFilter] : meeting;
    const compared = movement.resolved + movement.improving + movement.repeated + movement.worsened;
    if (!compared) continue;
    const month = businessMonth(meeting.startsAt);
    const current = months.get(month) ?? { month, compared: 0, improved: 0, declined: 0 };
    current.compared += compared;
    current.improved += movement.resolved + movement.improving;
    current.declined += movement.worsened;
    months.set(month, current);
  }
  return [...months.values()].sort((left, right) => left.month.localeCompare(right.month))
    .map((point) => ({ ...point,
      performance: Math.round(point.improved / point.compared * 100),
      declination: Math.round(point.declined / point.compared * 100),
    }));
}

const rank: Record<Rating, number> = { red: 0, amber: 1, green: 2, gold: 3 };

export function ratingsReport(reviews: CoachEffectivenessReview[], ratingFilter: 'red' | 'amber' | null = null) {
  const forms = new Map<string, {
    key: string; title: string; meetings: Set<string>; assessed: number; flagged: number;
    criteria: Map<string, { key: string; label: string; assessed: number; flagged: number }>;
  }>();
  const assessed = new Map<string, { formKey: string; criterionId: string; label: string; rating: Rating }>();
  for (const review of reviews) {
    const meetingKey = `${review.coachEmail.toLowerCase()}\u0000${review.meetingKey}`;
    if (!forms.has(review.formKey)) forms.set(review.formKey, {
      key: review.formKey, title: review.formTitle, meetings: new Set(), assessed: 0, flagged: 0, criteria: new Map(),
    });
    forms.get(review.formKey)?.meetings.add(meetingKey);
    for (const criterion of review.criteria) {
      const key = `${meetingKey}\u0000${review.formKey}\u0000${criterion.id}`;
      const existing = assessed.get(key);
      if (!existing || rank[criterion.rating] < rank[existing.rating]) assessed.set(key, {
        formKey: review.formKey, criterionId: criterion.id,
        label: criterion.label, rating: criterion.rating,
      });
    }
  }
  for (const item of assessed.values()) {
    const form = forms.get(item.formKey);
    if (!form) continue;
    const flagged = ratingFilter ? item.rating === ratingFilter : item.rating === 'red' || item.rating === 'amber';
    form.assessed += 1;
    if (flagged) form.flagged += 1;
    const criterion = form.criteria.get(item.criterionId) ?? {
      key: item.criterionId, label: item.label, assessed: 0, flagged: 0,
    };
    criterion.assessed += 1;
    if (flagged) criterion.flagged += 1;
    form.criteria.set(item.criterionId, criterion);
  }
  const rows = [...forms.values()].sort((left, right) => left.title.localeCompare(right.title))
    .map((form) => ({
      key: form.key, title: form.title, meetings: form.meetings.size,
      assessed: form.assessed, flagged: form.flagged,
      criteria: [...form.criteria.values()].sort((left, right) => right.flagged - left.flagged || left.label.localeCompare(right.label)),
    }));
  return {
    forms: rows,
    meetings: new Set(reviews.map((review) => `${review.coachEmail.toLowerCase()}\u0000${review.meetingKey}`)).size,
    assessed: rows.reduce((sum, form) => sum + form.assessed, 0),
    flagged: rows.reduce((sum, form) => sum + form.flagged, 0),
  };
}

export function coachEffectiveness(reviews: CoachEffectivenessReview[], coachEmail = '', month = '', range: Pick<QualityPeriod, 'start' | 'end'> = {}) {
  const meetings = new Map<string, { trend: MeetingTrend; criteria: Map<string, Criterion> }>();
  for (const review of reviews) {
    if (coachEmail && review.coachEmail.toLowerCase() !== coachEmail.toLowerCase()) continue;
    const key = `${review.coachEmail.toLowerCase()}\u0000${review.meetingKey}`;
    let meeting = meetings.get(key);
    if (!meeting) {
      meeting = { trend: { key, coachEmail: review.coachEmail, coachName: review.coachName,
        startsAt: review.startsAt, reviewIds: [], red: 0, amber: 0, green: 0, gold: 0,
        resolved: 0, improving: 0, repeated: 0, worsened: 0,
        transitionsByOrigin: {
          red: { resolved: 0, improving: 0, repeated: 0, worsened: 0 },
          amber: { resolved: 0, improving: 0, repeated: 0, worsened: 0 },
        } }, criteria: new Map() };
      meetings.set(key, meeting);
    }
    if (!meeting.trend.reviewIds.includes(review.id)) meeting.trend.reviewIds.push(review.id);
    for (const criterion of review.criteria) {
      const criterionKey = `${review.formKey}\u0000${criterion.id}`;
      const existing = meeting.criteria.get(criterionKey);
      if (!existing || rank[criterion.rating] < rank[existing.rating]) {
        meeting.criteria.set(criterionKey, { key: criterionKey, id: criterion.id,
          label: criterion.label, formTitle: review.formTitle, rating: criterion.rating, reviewId: review.id });
      }
    }
  }

  const ordered = [...meetings.values()].sort((left, right) =>
    left.trend.startsAt.localeCompare(right.trend.startsAt) || left.trend.key.localeCompare(right.trend.key));
  const previous = new Map<string, Rating>();
  const recurrence = new Map<string, RepeatedCriterion>();
  const transitionsByOrigin: Record<'red' | 'amber', TransitionCounts> = {
    red: { resolved: 0, improving: 0, repeated: 0, worsened: 0 },
    amber: { resolved: 0, improving: 0, repeated: 0, worsened: 0 },
  };
  for (const meeting of ordered) {
    const trend = meeting.trend;
    const inMonth = inQualityPeriod(trend.startsAt, { month, ...range });
    for (const criterion of meeting.criteria.values()) {
      trend[criterion.rating] += 1;
      const historyKey = `${trend.coachEmail.toLowerCase()}\u0000${criterion.key}`;
      const prior = previous.get(historyKey);
      if (prior === 'red' || prior === 'amber') {
        let movement: keyof TransitionCounts;
        if (rank[criterion.rating] > rank[prior]) {
          movement = rank[criterion.rating] >= rank.green ? 'resolved' : 'improving';
        } else movement = rank[criterion.rating] < rank[prior] ? 'worsened' : 'repeated';
        trend[movement] += 1;
        trend.transitionsByOrigin[prior][movement] += 1;
        if (inMonth) transitionsByOrigin[prior][movement] += 1;
        if (inMonth && (criterion.rating === 'red' || criterion.rating === 'amber')) {
          const existing = recurrence.get(historyKey);
          recurrence.set(historyKey, { key: historyKey, coachEmail: trend.coachEmail, coachName: trend.coachName,
            formTitle: criterion.formTitle, label: criterion.label, rating: criterion.rating,
            occurrences: (existing?.occurrences ?? 0) + 1,
            redOccurrences: (existing?.redOccurrences ?? 0) + (criterion.rating === 'red' ? 1 : 0),
            amberOccurrences: (existing?.amberOccurrences ?? 0) + (criterion.rating === 'amber' ? 1 : 0),
            lastReviewId: criterion.reviewId,
            lastStartsAt: trend.startsAt });
        }
      }
      const tracked = recurrence.get(historyKey);
      if (inMonth && tracked) recurrence.set(historyKey, { ...tracked, rating: criterion.rating,
        lastReviewId: criterion.reviewId, lastStartsAt: trend.startsAt });
      previous.set(historyKey, criterion.rating);
    }
  }

  const rows = ordered.map(({ trend }) => trend).filter((trend) => inQualityPeriod(trend.startsAt, { month, ...range }));
  return {
    meetings: rows,
    reviews: new Set(rows.flatMap((meeting) => meeting.reviewIds)).size,
    red: rows.reduce((sum, meeting) => sum + meeting.red, 0),
    amber: rows.reduce((sum, meeting) => sum + meeting.amber, 0),
    resolved: rows.reduce((sum, meeting) => sum + meeting.resolved, 0),
    improving: rows.reduce((sum, meeting) => sum + meeting.improving, 0),
    repeated: rows.reduce((sum, meeting) => sum + meeting.repeated, 0),
    worsened: rows.reduce((sum, meeting) => sum + meeting.worsened, 0),
    transitionsByOrigin,
    recurringCriteria: [...recurrence.values()].sort((left, right) =>
      right.occurrences - left.occurrences || right.lastStartsAt.localeCompare(left.lastStartsAt)),
  };
}
