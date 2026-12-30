import type { HubEvidence } from './contracts';

const instant = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const ukDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', dateStyle: 'medium' });
const ukTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', timeStyle: 'medium' });

/** Display only: keep source evidence and assessment values unchanged. */
export function reportEvidence(evidence: HubEvidence) {
  if (evidence.id === 'planned' && evidence.sourceReference?.startsWith('booking:')
      && /^\d{4}-\d{2}-\d{2}$/.test(evidence.text)) {
    const date = new Date(evidence.text + 'T12:00:00Z');
    if (!Number.isNaN(date.valueOf()) && date.toISOString().slice(0, 10) === evidence.text) {
      return { label: 'Planned review date', text: ukDate.format(date), meta: 'Scheduled date · UK' };
    }
  }
  if (evidence.id === 'actual' && evidence.sourceReference?.startsWith('attendance:')) {
    const [start, end, extra] = evidence.text.split(' to ');
    if (!extra && start && end && instant.test(start) && instant.test(end)) {
      const from = new Date(start), to = new Date(end);
      if (Number.isFinite(from.valueOf()) && Number.isFinite(to.valueOf()) && to >= from) {
        const sameDate = ukDate.format(from) === ukDate.format(to);
        return { label: 'Recorded session time',
          text: `${ukDate.format(from)}, ${ukTime.format(from)} – ${sameDate ? '' : ukDate.format(to) + ', '}${ukTime.format(to)}`,
          meta: 'UK time · Verified attendance record' };
      }
    }
  }
  const timestamp = evidence.timestamp?.replace(/^(\d{2,}:\d{2}:\d{2})\.\d+$/, '$1');
  return { label: evidence.timestamp ? 'Transcript excerpt' : 'Supporting evidence', text: evidence.text,
    meta: [evidence.speaker, timestamp ? `At ${timestamp}` : 'No transcript timestamp supplied'].filter(Boolean).join(' · ') };
}

export function reportExplanation(text: string) {
  const match = /^Verified actual duration: (\d+(?:\.\d+)?) minutes\.$/.exec(text);
  if (!match) return text;
  const seconds = Math.round(Number(match[1]) * 60);
  if (!Number.isSafeInteger(seconds)) return text;
  return `Verified duration: ${Math.floor(seconds / 60)} min ${seconds % 60} sec (rounded to the nearest second).`;
}

/** Separate saved sentences for reading; do not generate findings or rate individual statements. */
export function assessmentFindings(text: string) {
  if (typeof Intl.Segmenter !== 'function') return text.trim() ? [text.trim()] : [];
  return Array.from(new Intl.Segmenter('en', { granularity: 'sentence' }).segment(text), item => item.segment.trim()).filter(Boolean);
}
