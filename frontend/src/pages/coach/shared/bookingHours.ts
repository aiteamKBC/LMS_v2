export const COACH_SESSION_MIN_TIME = '09:00';
export const COACH_SESSION_TIME_HINT = 'Catch-up and Student Support sessions start from 09:00 UK time (Europe/London).';

export function coachSessionTimeError(source: string, time: string): string | null {
  if ((source === 'catch-up' || source === 'student-support') && time && time < COACH_SESSION_MIN_TIME) {
    return COACH_SESSION_TIME_HINT;
  }
  return null;
}
