const qualityAssurancePath = '/curriculum/quality-demo';
export const qualityTicketsPath = `${qualityAssurancePath}?view=tickets`;

export function qualityTicketsFormHref(formType: string) {
  return `${qualityAssurancePath}?${new URLSearchParams({ view: 'tickets', form: formType })}`;
}

/** The saved Quality review (audit) itself, opened in Quality Checks. */
export function qualityReviewHref(reviewId: string) {
  return `/curriculum/coaching-recordings/reviews?${new URLSearchParams({ review: reviewId })}`;
}

export function qualityTicketHref(reviewId: string) {
  return `${qualityAssurancePath}?${new URLSearchParams({ view: 'tickets', review: reviewId })}`;
}
