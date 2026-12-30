import { formatSystemTimestamp } from '@/lib/format';

/** Formatting a date is slow, and the same ones are asked for again and again. */
function remembered(format: (value: string) => string) {
  const known = new Map<string, string>();
  return (value: string) => {
    let text = known.get(value);
    if (text === undefined) {
      if (known.size > 5000) known.clear();
      known.set(value, text = format(value));
    }
    return text;
  };
}

const date = remembered(value => formatSystemTimestamp(value, { dateStyle: 'short' }));
export const timeOf = remembered(value => formatSystemTimestamp(value, { hour: '2-digit', minute: '2-digit' }));
const fullDay = remembered(value => formatSystemTimestamp(value, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' }));
/** To the minute, so that it is remembered too. */
const minutesAgo = (minutes: number) => new Date(Math.floor(Date.now() / 60_000 - minutes) * 60_000).toISOString();

function near(value: string) {
  if (date(value) === date(minutesAgo(0))) return 'Today';
  return date(value) === date(minutesAgo(24 * 60)) ? 'Yesterday' : null;
}

/** The heading above a day's messages. */
export const dayOf = (value: string) => near(value) ?? fullDay(value);

/** Beside a conversation in the list. */
export function whenOf(value: string) {
  const label = near(value);
  return label === 'Today' ? timeOf(value) : label ?? formatSystemTimestamp(value, { day: 'numeric', month: 'short' });
}

/** Seconds as 1:05. */
export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
