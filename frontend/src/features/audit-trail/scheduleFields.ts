/**
 * A live session's schedule, as the audit trail shows it.
 *
 * One save of a session's time writes six settings: the date, the weekday, the
 * UK clock time, the length, and the same start instant twice more in UTC --
 * once for the calendar and once for Teams. Shown raw, a reader got the start
 * three times, two of them as `2028-05-24T08:00:00+00:00` beside a "09:00" that
 * looked like it contradicted them (it does not: 09:00 BST is 08:00 UTC).
 *
 * So the two UTC copies are left out whenever the date or UK time that they
 * repeat is in the same save, and every schedule value that is shown reads in
 * UK time and plain words. Nothing is dropped from the record itself: a save
 * that moved only a UTC value still shows it, converted to UK time.
 */

import type { CurriculumAuditChange } from '@/lib/curriculumApi';
import { formatSystemTimestamp } from '@/lib/format';

const UTC_START_FIELDS = new Set(['settings.sessionDateTimeUtc', 'settings.teamsStartDateTimeUtc']);
const LOCAL_START_FIELDS = new Set(['settings.sessionDate', 'settings.sessionTime']);
const SCHEDULE_FIELDS = new Set([
  ...UTC_START_FIELDS,
  ...LOCAL_START_FIELDS,
  'settings.sessionDay',
  'settings.teamsDurationMinutes',
]);

/** The changes worth a card of their own, without the UTC repeats. */
export function visibleAuditChanges<T extends Pick<CurriculumAuditChange, 'field'>>(changes: T[]): T[] {
  if (!changes.some(change => LOCAL_START_FIELDS.has(change.field))) return changes;
  return changes.filter(change => !UTC_START_FIELDS.has(change.field));
}

const DAY_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

function calendarDayLabel(text: string): string {
  const match = DAY_ONLY.exec(text);
  if (!match) return text;
  // A calendar day, not an instant: read at UTC noon and printed in UTC, so no
  // time zone can move it to the day before or after.
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 12));
  if (Number.isNaN(date.getTime())) return text;
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
  }).format(date);
}

function lengthLabel(text: string): string {
  const minutes = Number(text);
  if (!Number.isFinite(minutes) || minutes <= 0 || !/^\d+$/.test(text)) return text;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const hourText = hours ? `${hours} ${hours === 1 ? 'hour' : 'hours'}` : '';
  const minuteText = rest ? `${rest} ${rest === 1 ? 'minute' : 'minutes'}` : '';
  return [hourText, minuteText].filter(Boolean).join(' ');
}

/**
 * A schedule value in words, or `null` when the field is not a schedule field
 * and the caller's general wording applies.
 */
export function scheduleValueLabel(field: string, value: unknown): string | null {
  if (!SCHEDULE_FIELDS.has(field)) return null;
  const text = typeof value === 'string' ? value.trim() : value === null || value === undefined ? '' : String(value);
  if (!text) return 'Not set';
  if (field === 'settings.sessionDate') return calendarDayLabel(text);
  if (field === 'settings.teamsDurationMinutes') return lengthLabel(text);
  if (UTC_START_FIELDS.has(field)) {
    const label = formatSystemTimestamp(text, {
      weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
    });
    return label ? `${label} UK time` : text;
  }
  return text;
}
