/** Only the read performed by ReviewLinkedMeetingEvidence in an instance form. */
export async function noLinkedMeeting(input: RequestInfo | URL, init?: RequestInit) {
  if (typeof input !== 'string' || !input.startsWith('/coach_api/coach/review-meeting-evidence?instanceId=')
    || (init?.method ?? 'GET') !== 'GET') {
    throw new Error('Unexpected coach request in review form test');
  }
  return Response.json({ link: null });
}
