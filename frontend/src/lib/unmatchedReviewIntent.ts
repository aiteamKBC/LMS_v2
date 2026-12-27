import type { AuthUser } from '@/api/auth';

const PATH = '/coach/attendance/unmatched';
const KEY = 'kbc_unmatched_review_signin';
const MAX_AGE = 10 * 60_000;
const identifier = /^[A-Za-z0-9_-]{1,128}$/;

// This is one fixed review destination, not a general-purpose return URL.
export function unmatchedReviewPath(search: string): string | null {
  const params = new URLSearchParams(search);
  const keys = ['seriesId', 'sessionNumber', 'moduleId'];
  if (keys.every(key => !params.has(key))) return PATH;
  if (keys.some(key => params.getAll(key).length !== 1)) return null;
  const seriesId = params.get('seriesId') || '';
  const sessionNumber = params.get('sessionNumber') || '';
  const moduleId = params.get('moduleId') || '';
  if (!identifier.test(seriesId) || !identifier.test(moduleId) || !/^[1-9]\d{0,5}$/.test(sessionNumber)) return null;
  return `${PATH}?${new URLSearchParams({ seriesId, sessionNumber, moduleId })}`;
}

export function unmatchedReviewLoginPath(location: { pathname: string; search: string }): string {
  if (location.pathname !== PATH) return '/login';
  const target = unmatchedReviewPath(location.search);
  if (!target) return '/login';
  const query = target.split('?')[1];
  return `/login?attendanceReview=1${query ? `&${query}` : ''}`;
}

export function rememberUnmatchedReview(target: string | null): void {
  clearUnmatchedReview();
  if (!target) return;
  try { sessionStorage.setItem(KEY, JSON.stringify({ target, expires: Date.now() + MAX_AGE })); } catch { /* URL intent still supports password sign-in. */ }
}

export function clearUnmatchedReview(): void {
  try { sessionStorage.removeItem(KEY); } catch { /* Storage can be disabled by the browser. */ }
}

export function pendingUnmatchedReview(): string | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(KEY) || 'null');
    if (!value || typeof value.target !== 'string' || typeof value.expires !== 'number'
        || value.expires <= Date.now() || value.expires > Date.now() + MAX_AGE) return null;
    const [pathname, search = ''] = value.target.split('?');
    return pathname === PATH ? unmatchedReviewPath(search) : null;
  } catch { return null; }
}

export function unmatchedReviewFor(account: AuthUser, target: string | null): string | null {
  return account.role === 'staff' && account.subjectType === 'staff'
    && (account.access === 'coach' || account.accesses?.includes('coach')) ? target : null;
}
