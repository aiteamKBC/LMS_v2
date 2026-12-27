export const COACH_SESSION_MIN_TIME = '09:00';
export const COACH_SESSION_TIME_HINT = 'Catch-up and Student Support sessions start from 09:00 UK time (Europe/London).';
export const COACH_SUPPORT_INTERVAL_HINT = 'Student Support starts on 15-minute intervals (for example 09:00 or 09:15 UK time). Coach availability is checked when booking.';

export function coachSessionTimeError(source: string, time: string): string | null {
  if ((source === 'catch-up' || source === 'student-support') && time && time < COACH_SESSION_MIN_TIME) {
    return COACH_SESSION_TIME_HINT;
  }
  return null;
}

export function coachSupportIntervalError(source: string, time: string): string | null {
  if (source === 'student-support' && time && !/^\d{2}:(00|15|30|45)$/.test(time)) {
    return COACH_SUPPORT_INTERVAL_HINT;
  }
  return null;
}
