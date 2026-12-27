import { reviewDisplayTopic, type ReviewDisplaySource } from '@/lib/reviewDisplay';

export function ReviewTopic({ review, className = 'mt-1 text-xs font-normal text-foreground-500' }: {
  review?: ReviewDisplaySource | null;
  className?: string;
}) {
  const topic = reviewDisplayTopic(review);
  return topic ? <p className={className}>{topic}</p> : null;
}
