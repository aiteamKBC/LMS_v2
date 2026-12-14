import type { AuthUser } from '@/api/auth';
import { ASSIGNED_FEEDBACK_PREFIX, assignedFeedbackType } from './assignedFeedback';

const key = 'kbc_feedback_signin';
const maxAge = 10 * 60_000;
const formRoute = /^\/learner\/feedback\/[1-9]\d{0,18}$/;
const deliveryRoute = /^\/learner\/feedback\/(review|delivery)\/[1-9]\d{0,18}$/;
const employerRoute = /^\/employers\/([1-9]\d{0,18})\/feedback\/[1-9]\d{0,18}$/;
const recipientQuery = /^\?eventRecipientId=[1-9]\d{0,18}$/;

function sharedAssignmentType(path: string) {
  return path.startsWith(`${ASSIGNED_FEEDBACK_PREFIX}/`)
    ? assignedFeedbackType(path.slice(ASSIGNED_FEEDBACK_PREFIX.length + 1).replace(/\/open$/, '')) : null;
}

function feedbackTarget(value: unknown): string | null {
  if (typeof value !== 'string' || value !== value.trim()) return null;
  const queryStart = value.indexOf('?');
  const path = queryStart === -1 ? value : value.slice(0, queryStart);
  const query = queryStart === -1 ? '' : value.slice(queryStart);
  if (formRoute.test(path) && (!query || recipientQuery.test(query))) return value;
  return !query && (deliveryRoute.test(path) || employerRoute.test(path) || sharedAssignmentType(path)) ? value : null;
}

export function feedbackSignInQuery(value: string): string {
  const target = feedbackTarget(value);
  return target ? `?${new URLSearchParams({ feedbackForm: target })}` : '';
}

export function explicitFeedbackTarget(search: string): string | null {
  const params = new URLSearchParams(search).getAll('feedbackForm');
  return params.length === 1 ? feedbackTarget(params[0]) : null;
}

export function clearFeedbackTarget(): void {
  try { sessionStorage.removeItem(key); } catch { /* Browser storage can be unavailable. */ }
}

export function rememberFeedbackTarget(value: string | null, email?: string): void {
  clearFeedbackTarget();
  const target = feedbackTarget(value);
  if (!target) return;
  try { sessionStorage.setItem(key, JSON.stringify({ target, email, expires: Date.now() + maxAge })); }
  catch { /* The sign-in page still has the validated query. */ }
}

export function pendingFeedbackIntent(): { target: string; email?: string } | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) || 'null');
    if (!saved || typeof saved.expires !== 'number' || saved.expires <= Date.now()
        || saved.expires > Date.now() + maxAge) return null;
    const target = feedbackTarget(saved.target);
    if (!target) return null;
    const email = sharedAssignmentType(target) && typeof saved.email === 'string' && saved.email.length <= 320
      ? saved.email : undefined;
    return { target, email };
  } catch { return null; }
}

export function feedbackTargetFor(account: AuthUser, target: string | null): string | null {
  if (!target) return null;
  const employer = employerRoute.exec(target);
  if (employer) {
    return account.role === 'employer' && account.subjectType === 'employer'
      && String(account.subjectId) === employer[1] ? target : null;
  }
  // A type-only link can explain which account is needed. Form routes still require their own role.
  if (sharedAssignmentType(target)) return target;
  return account.role === 'learner' && account.subjectType === 'learner' ? target : null;
}
