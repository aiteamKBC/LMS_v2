import { formatSystemTimestamp } from '@/lib/format';

const date = (value: string | Date) => formatSystemTimestamp(value, { dateStyle: 'short' });
export const timeOf = (value: string) => formatSystemTimestamp(value, { hour: '2-digit', minute: '2-digit' });

function near(value: string) {
  if (date(value) === date(new Date())) return 'Today';
  return date(value) === date(new Date(Date.now() - 864e5)) ? 'Yesterday' : null;
}

/** The heading above a day's messages. */
export const dayOf = (value: string) => near(value) ?? formatSystemTimestamp(value, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' });

/** Beside a conversation in the list. */
export function whenOf(value: string) {
  const label = near(value);
  return label === 'Today' ? timeOf(value) : label ?? formatSystemTimestamp(value, { day: 'numeric', month: 'short' });
}

/** Seconds as 1:05. */
export const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
