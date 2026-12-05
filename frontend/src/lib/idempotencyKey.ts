/** Idempotency-Key on same-origin LMS writes (V2 step H5; server side:
 * backend/config/idempotency.py).
 *
 * Every POST/PUT/PATCH to an LMS API gets an `Idempotency-Key` header. The same
 * write (same method, URL and body) sent again while the first is still open,
 * or after it failed without an answer (network error, 5xx), reuses the key, so
 * the server replays the first result instead of saving twice. A write that got
 * a clear answer (2xx/4xx) forgets its key: doing the same thing again later is
 * a new action. When the server says the first copy is still running (409
 * `duplicate_in_progress`), this waits and asks again with the same key. */

const API_PATH = /^\/(?:curriculum_api|coach_api|learner_api|enrolment_api|quiz_api|engagement_api|audit_api|manual_audit_api|hours_test_api|progress_reviews_api|api)\//;
const WRITE_METHODS = new Set(['POST', 'PUT', 'PATCH']);
const HEADER = 'Idempotency-Key';
/** How long an unanswered write keeps its key for a repeat. */
export const REUSE_MS = 60_000;
const WAIT_MS = 2_000;
const MAX_WAIT_MS = 60_000;

interface Remembered { key: string; at: number; open: number }

const sleep = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms));

function newKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

/** A stable text for the body, or null when it can't be compared (streams). */
export function bodyFingerprint(body: BodyInit | null | undefined): string | null {
  if (body == null) return '';
  if (typeof body === 'string') return `s:${body}`;
  if (body instanceof URLSearchParams) return `u:${body.toString()}`;
  if (typeof FormData !== 'undefined' && body instanceof FormData) {
    const parts: string[] = [];
    body.forEach((value, name) => {
      parts.push(typeof value === 'string' ? `${name}=${value}` : `${name}=file:${value.name}:${value.size}:${value.lastModified}`);
    });
    return `f:${parts.join('&')}`;
  }
  if (typeof Blob !== 'undefined' && body instanceof Blob) return `b:${body.type}:${body.size}`;
  return null;
}

function resendable(body: BodyInit | null | undefined): boolean {
  return typeof ReadableStream === 'undefined' || !(body instanceof ReadableStream);
}

async function inProgress(response: Response): Promise<boolean> {
  if (response.status !== 409) return false;
  try {
    const data = await response.clone().json();
    return data?.code === 'duplicate_in_progress';
  } catch {
    return false;
  }
}

export function installIdempotencyKeys(now: () => number = Date.now): () => void {
  const original = globalThis.fetch;
  if (typeof original !== 'function' || typeof location === 'undefined') return () => {};
  const remembered = new Map<string, Remembered>();

  const prune = (time: number) => {
    for (const [id, entry] of remembered) {
      if (entry.open === 0 && time - entry.at > REUSE_MS) remembered.delete(id);
    }
  };

  const wrapped: typeof fetch = async (input, init) => {
    const request = input instanceof Request ? input : null;
    const method = (init?.method || request?.method || 'GET').toUpperCase();
    if (!WRITE_METHODS.has(method)) return original(input, init);
    const url = new URL(request?.url || String(input), location.href);
    if (url.origin !== location.origin || !API_PATH.test(url.pathname)) return original(input, init);
    const headers = new Headers(init?.headers ?? request?.headers);
    if (headers.has(HEADER)) return original(input, init); // the caller chose its own key

    const time = now();
    prune(time);
    // A Request object's body can't be read here without using it up: new key each time
    const fingerprint = request ? null : bodyFingerprint(init?.body);
    const id = fingerprint === null ? null : `${method} ${url.pathname}${url.search}\n${fingerprint}`;
    let entry = id ? remembered.get(id) : undefined;
    if (!entry) {
      entry = { key: newKey(), at: time, open: 0 };
      if (id) remembered.set(id, entry);
    }
    entry.open += 1;
    entry.at = time;
    headers.set(HEADER, entry.key);

    const canWait = !request && resendable(init?.body);
    const started = now();
    try {
      for (;;) {
        const response = await original(input, { ...init, headers });
        if (canWait && now() - started < MAX_WAIT_MS && await inProgress(response)) {
          await sleep(WAIT_MS);
          continue;
        }
        // A clear answer ends this write; a 5xx may have saved on the server, keep the key
        if (id && response.status < 500) remembered.delete(id);
        return response;
      }
    } finally {
      entry.open -= 1;
      entry.at = now();
    }
  };
  globalThis.fetch = wrapped;
  return () => { if (globalThis.fetch === wrapped) globalThis.fetch = original; };
}
