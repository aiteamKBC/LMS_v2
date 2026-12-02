export type UnsubscribeOutcome = 'success' | 'invalid';

const endpoint = '/login_api/public/monthly-learner-resources/unsubscribe/';

export async function confirmMonthlyLearnerUnsubscribe(token: string): Promise<UnsubscribeOutcome> {
  const response = await fetch(endpoint, {
    method: 'POST',
    credentials: 'omit',
    cache: 'no-store',
    referrerPolicy: 'no-referrer',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ token }),
  });
  const result = await response.json().catch(() => null);
  if (response.status === 200 && result?.status === 'success') return 'success';
  if (response.status === 400 && result?.status === 'invalid') return 'invalid';
  throw new Error('The unsubscribe service is unavailable.');
}
