import type { FeedbackAnswerValue, FeedbackFormType, FeedbackQrLayout } from './feedback';

const base = '/engagement_api/feedback/public-qr/';
const loadError = 'Could not open the feedback form. Please try again.';

async function json<T>(response: Response, fallback: string): Promise<T> {
  const body = await response.json().catch(() => null);
  if (!response.ok || !body) throw new Error(typeof body?.error === 'string' ? body.error : fallback);
  return body as T;
}

async function post<T>(payload: object, fallback = loadError): Promise<T> {
  const { csrfToken } = await json<{ csrfToken: string }>(await fetch(`${base}csrf/`, { credentials: 'same-origin' }), fallback);
  if (!csrfToken) throw new Error(fallback);
  return json<T>(await fetch(base, {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
    body: JSON.stringify(payload),
  }), fallback);
}

export const qrFeedbackApi = {
  open: (formType: FeedbackFormType, email: string) => post<{ form: FeedbackQrLayout; token: string }>({ action: 'open', formType, email }),
  submit: (formType: FeedbackFormType, email: string, token: string, answers: Record<string, FeedbackAnswerValue>) =>
    post<{ submitted: true }>({ action: 'submit', formType, email, token, answers }, 'Could not submit your feedback. Please try again.'),
};
