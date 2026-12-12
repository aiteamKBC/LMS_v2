export interface CommunityProfile { id: string; displayName: string; photoUrl: string | null }
export interface CommunityBootstrap {
  csrfToken: string; joined: boolean; profile: CommunityProfile;
  community: { id: string | null; programmeId: string; cohortId: string; groupId: string; programme: string; cohort: string; group: string };
}
export interface Conversation { id: string; kind: 'group' | 'private'; peer: CommunityProfile | null; unread: number }
export interface CommunityMessage { id: string; senderId: string; senderName: string; body: string; hidden: boolean; createdAt: string; clientId: string }
export interface MessagePage { messages: CommunityMessage[]; nextBefore: string | null; nextAfter?: string | null }
export class CommunityError extends Error {
  status: number;
  constructor(message: string, status: number) { super(message); this.status = status; }
}
export async function communityRequest<T>(path = '', options: { signal?: AbortSignal; data?: unknown; csrf?: string; photo?: File } = {}): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  if (options.signal?.aborted) controller.abort();
  const timer = window.setTimeout(abort, 20_000);
  try {
    const headers = new Headers();
    let body: globalThis.BodyInit | undefined;
    if (options.photo) { const form = new FormData(); form.append('photo', options.photo); body = form; }
    else if (options.data !== undefined) { headers.set('Content-Type', 'application/json'); body = JSON.stringify(options.data); }
    if (body) headers.set('X-CSRFToken', options.csrf || '');
    const response = await fetch(`/learner_api/community/${path}`, { method: body ? 'POST' : 'GET', body, headers, credentials: 'include', signal: controller.signal });
    if (!response.ok) {
      const error: unknown = await response.json().catch(() => null);
      throw new CommunityError(error && typeof error === 'object' && 'error' in error && typeof error.error === 'string' ? error.error : 'Community could not load. Please try again.', response.status);
    }
    if (options.photo) return undefined as T;
    return await response.json() as T;
  } catch (error) {
    if (controller.signal.aborted && !options.signal?.aborted) throw new CommunityError('The request took too long. Please try again; your draft is preserved.', 408);
    throw error;
  } finally { window.clearTimeout(timer); options.signal?.removeEventListener('abort', abort); }
}
