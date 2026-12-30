export const clock = (n:number) => new Date(n).toISOString().slice(11,23);
export const categories = {
  excellence: 'Excellence', safeguarding: 'Safeguarding', wellbeing: 'Wellbeing',
  inclusiveness: 'Inclusiveness', reasonable_adjustments: 'Reasonable adjustments',
};
export type Category = keyof typeof categories;
export const filters: (Category | '')[] = ['', ...Object.keys(categories) as Category[]];
export const reasons = {
  learner_impact: 'Learner impact', explicit_praise: 'Explicit praise', positive_practice: 'Positive practice',
};
export type Passage = {
  kind: keyof typeof reasons;
  categories: Category[];
  start: number;
  end: number;
  quote: string;
  speaker: string;
  quoteKey: string;
};
