/** Synthetic UI fixtures only. No learner, employee, call or source-system records. */
import type { AssessmentKind, HubDefinition, Rag } from './contracts';
import definitions from './definitions.json';

export const PREVIEW_TODAY = '2026-12-16';
export const coaches = ['Alex Morgan', 'Jamie Taylor', 'Sam Wilson', 'Casey Brooks'];
export const reviewers = ['Jordan Ellis', 'Robin Hayes', 'Taylor Reed'];
export const programmes = ['Business Administration', 'Team Leadership', 'Digital Marketing'];
export const rubrics = { PR: definitions.PR as HubDefinition, MCM: definitions.MCM as HubDefinition };
export const teachingDefinition = definitions.teaching;
export interface PreviewSession {
  id: string;
  learner: string;
  programme: string;
  coach: string;
  reviewer: string;
  date: string;
  kind: AssessmentKind;
  rag: Rag;
  score: number;
  state: 'Completed' | 'Queued' | 'Failed';
  review: 'Not started' | 'In progress' | 'Signed';
  duration: number;
  sampleCriteria: Rag[];
}

export const sessions: PreviewSession[] = Array.from({ length: 48 }, (_, index) => ({
  id: `sample-session-${index + 1}`,
  learner: `Sample Learner ${String(index + 1).padStart(2, '0')}`,
  programme: programmes[index % programmes.length],
  coach: coaches[index % coaches.length],
  reviewer: reviewers[index % reviewers.length],
  date: new Date(Date.UTC(2026, 11, 16 - Math.floor(index ** 1.18) * 3)).toISOString().slice(0, 10),
  sampleCriteria: Array.from({ length: 18 }, (_, criterion) => {
    const value = (index * 7 + criterion * 13 + index * criterion) % 37;
    return value < 2 ? 'red' : value < 9 ? 'amber' : 'green';
  }),
  kind: index % 3 === 0 ? 'PR' : 'MCM',
  rag: index % 11 === 0 ? 'red' : index % 4 === 0 ? 'amber' : 'green',
  score: index % 11 === 0 ? 1 : index % 4 === 0 ? 3 : 5,
  state: index !== 0 && index % 17 === 0 ? 'Queued' : index % 23 === 0 ? 'Failed' : 'Completed',
  review: index % 5 === 0 ? 'Signed' : index % 7 === 0 ? 'In progress' : 'Not started',
  duration: 35 + (index % 7) * 5,
}));

export interface PreviewCall {
  id: string;
  time?: string;
  employee: string;
  date: string;
  line: string;
  answered: boolean;
  transcript: boolean;
  duration: string;
  rating: 'Excellent' | 'Good' | 'Bad' | 'Not rated';
  review: 'Not started' | 'Signed';
}
const callAgent = (index: number) =>
  index < 4 ? index : index % 12 < 5 ? 0 : index % 12 < 11 ? 1 : (index % 2) + 2;
export const calls: PreviewCall[] = Array.from({ length: 32 }, (_, index) => ({
  id: `sample-call-${index + 1}`,
  employee: coaches[callAgent(index)],
  date: new Date(Date.UTC(2026, 11, 16 - index * 2 - (index > 24 ? (index - 24) * 6 : 0)))
    .toISOString()
    .slice(0, 10),
  transcript: index % 7 !== 0 && index % 8 !== 0,
  line: `Line ${String(callAgent(index) + 1).padStart(2, '0')}`,
  answered: index % 7 !== 0,
  duration: index % 7 === 0 ? '0:00' : `${(index % 5) + 1}:${String((index % 6) * 9).padStart(2, '0')}`,
  rating:
    index % 7 === 0 || index % 4 === 0 || index % 5 === 0
      ? 'Not rated'
      : index % 13 === 0
        ? 'Bad'
        : index % 3 === 0
          ? 'Good'
          : 'Excellent',
  review: index % 7 !== 0 && index % 5 === 0 ? 'Signed' : 'Not started',
}));

export const feedbackTypes = [
  'Lecture feedback',
  'MCM review feedback',
  'Mid-module feedback',
  'Progress review (employer)',
  'Event feedback',
];
export const responses = Array.from({ length: 39 }, (_, index) => ({
  id: `sample-feedback-${index + 1}`,
  name: `Sample Respondent ${String(index + 1).padStart(2, '0')}`,
  type: feedbackTypes[index < 20 ? 0 : index % 5],
  tForm: index >= 35,
  date: new Date(Date.UTC(2026, 11, 16 - Math.floor(Math.min(34, index) * 1.45))).toISOString().slice(0, 10),
  sentiment: index % 9 === 0 ? 'Negative' : index % 5 === 0 ? 'Neutral' : 'Positive',
  score: index % 9 === 0 ? 35 : index % 5 === 0 ? 65 : 90,
  text:
    index % 9 === 0
      ? 'I would value more time to practise the topic and ask questions.'
      : 'The discussion helped me understand the next steps in my learning.',
}));

export const tickets = [
  {
    id: 'sample-ticket-1',
    title: 'Review protected learning time',
    owner: reviewers[0],
    status: 'In progress',
    priority: 'High',
    due: '2026-12-14',
    source: 'Session IQA',
    description: 'Sample follow-up: discuss the learning-time arrangements and record an agreed action.',
  },
  {
    id: 'sample-ticket-2',
    title: 'Provide feedback on the revised submission',
    owner: reviewers[1],
    status: 'Awaiting verification',
    priority: 'Medium',
    due: '2026-12-18',
    source: 'Feedback',
    description: 'Sample follow-up: check the proposed response and supporting evidence before closure.',
  },
  {
    id: 'sample-ticket-3',
    title: 'Arrange a coaching calibration discussion',
    owner: reviewers[2],
    status: 'Open',
    priority: 'Low',
    due: '',
    source: 'Internal finding',
    description: 'Sample follow-up: review the assessment descriptors with the team.',
  },
];
export const plans = [
  {
    id: 'sample-plan-1',
    title: 'Strengthen learner reflection',
    owner: reviewers[0],
    due: '2026-12-22',
    steps: [
      'Review the current approach',
      'Agree coaching prompts',
      'Observe a follow-up session',
      'Verify impact',
    ],
    completed: 2,
  },
  {
    id: 'sample-plan-2',
    title: 'Improve feedback follow-up',
    owner: reviewers[1],
    due: '2027-01-08',
    steps: ['Review respondent feedback', 'Agree improvement actions', 'Check effectiveness'],
    completed: 1,
  },
];
export const teaching = [
  {
    id: 'sample-teaching-1',
    title: 'Communication in the workplace',
    tutor: coaches[0],
    programme: programmes[0],
    group: 'Sample group A',
    date: '2026-12-15',
    score: 'Green',
    learners: 18,
  },
  {
    id: 'sample-teaching-2',
    title: 'Leading an effective team',
    tutor: coaches[1],
    programme: programmes[1],
    group: 'Sample group B',
    date: '2026-12-12',
    score: 'Amber',
    learners: 14,
  },
  {
    id: 'sample-teaching-3',
    title: 'Understanding campaign performance',
    tutor: coaches[2],
    programme: programmes[2],
    group: 'Sample group C',
    date: '2026-12-10',
    score: 'Not analysed',
    learners: 20,
  },
];

const ukDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/London' });
export function inPeriod(date: string, params: URLSearchParams) {
  if (!date)
    return (
      !params.get('from') && !params.get('to') && (!params.get('period') || params.get('period') === 'all')
    );
  const period = params.get('period') ?? 'all';
  if (!params.has('from') && !params.has('to') && period === 'all') return true;
  const today = ukDay.format(new Date());
  const year = today.slice(0, 4);
  const quarter = String(1 + 3 * Math.floor((Number(today.slice(5, 7)) - 1) / 3)).padStart(2, '0');
  const starts: Record<string, string> = {
    month: today.slice(0, 7) + '-01',
    quarter: year + '-' + quarter + '-01',
    year: year + '-01-01',
  };
  const from = params.get('from') || starts[period] || '';
  const to = params.get('to') || '';
  return (!from || date >= from) && (!to || date <= to);
}
export function filteredSessions(params: URLSearchParams) {
  return sessions.filter(
    (row) =>
      inPeriod(row.date, params) &&
      (!params.get('kind') || row.kind === params.get('kind')) &&
      (!params.get('coach') || row.coach === params.get('coach')) &&
      (!params.get('reviewer') || row.reviewer === params.get('reviewer')) &&
      (!params.get('rag') || row.rag === params.get('rag')) &&
      (!params.get('review') || row.review === params.get('review')) &&
      (!params.get('q') ||
        `${row.learner} ${row.coach} ${row.programme}`
          .toLowerCase()
          .includes(params.get('q')!.toLowerCase())),
  );
}
export function filteredCalls(params: URLSearchParams, source = calls) {
  const rating = params.get('rating');
  return source.filter(
    (row) =>
      inPeriod(row.date, params) &&
      (!params.get('employee') || row.employee === params.get('employee')) &&
      (!params.get('line') || row.line === params.get('line')) &&
      (!params.get('answered') || String(row.answered) === params.get('answered')) &&
      (!rating || row.rating.split(', ').includes(rating)) &&
      (!params.get('transcript') || String(row.transcript) === params.get('transcript')) &&
      (!params.get('callReview') || row.review === params.get('callReview')),
  );
}
export function filteredFeedback(params: URLSearchParams, source = responses) {
  return source.filter(
    (row) =>
      (!row.tForm || params.get('includeT') === '1') &&
      inPeriod(row.date, params) &&
      (!params.get('form') || row.type === params.get('form')) &&
      (!params.get('sentiment') || row.sentiment === params.get('sentiment')),
  );
}
export const percent = (part: number, total: number) =>
  total ? `${((part / total) * 100).toFixed(1)}%` : '—';
export const dateLabel = (value: string) =>
  value
    ? new Intl.DateTimeFormat('en-GB', {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
        timeZone: 'Europe/London',
      }).format(new Date(`${value}T12:00:00Z`))
    : 'No deadline';
