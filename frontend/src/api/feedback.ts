import { createCachedResource, DEFAULT_TTL_MS } from './cachedRequest';
import { withCallerSignal } from './learnerRead';

export type FeedbackFormStatus = 'draft' | 'published' | 'closed';
export type FeedbackFormType = 'general' | 'attendee_feedback' | 'post_lecture' | 'post_event' | 'event_rsvp' | 'post_mcm_review' | 'post_progress_review' | 'post_progress_review_employer' | 'post_epa_review' | 'mid_module' | 'end_module';
export type FeedbackDeliveryScope = 'manual' | 'all_modules' | 'module';
export type FeedbackQuestionType = 'short_text' | 'long_text' | 'yes_no' | 'yes_no_link' | 'single_choice' | 'multiple_choice' | 'dropdown' | 'rating' | 'likert' | 'number' | 'date' | 'name' | 'email' | 'photo_upload';
export interface FeedbackNameAnswer { firstName: string; lastName: string }
export interface FeedbackPhotoAnswer { uploadId: string; filename: string }
export type FeedbackAnswerValue = string | number | boolean | string[] | FeedbackNameAnswer | FeedbackPhotoAnswer | null;
export type FeedbackImportance = 'critical' | 'high' | 'medium' | 'low';
export interface FeedbackQuestionAnalyticsSettings {
  importance?: FeedbackImportance;
  scoring?: 'higher' | 'lower' | 'options' | 'none';
  includeInOverall?: boolean;
  optionScores?: Record<string, number>;
  scoreMin?: number;
  scoreMax?: number;
}

export interface FeedbackQuestion {
  id?: number;
  type: FeedbackQuestionType;
  text: string;
  required: boolean;
  helpText: string;
  config: {
    linkLabel?: string;
    linkUrl?: string;
    options?: string[];
    min?: number;
    max?: number;
    minLabel?: string;
    maxLabel?: string;
    display?: 'stars' | 'numbers';
    labels?: string[];
    analytics?: FeedbackQuestionAnalyticsSettings;
  };
  sortOrder?: number;
  answer?: FeedbackAnswerValue;
}

export interface FeedbackSection {
  id?: number;
  title: string;
  icon?: string;
  description: string;
  questionsPerDelivery?: number | null;
  sortOrder?: number;
  questions: FeedbackQuestion[];
}

export interface FeedbackForm {
  id: number;
  title: string;
  formType: FeedbackFormType;
  deliveryScope: FeedbackDeliveryScope;
  templateKey: string;
  version: number;
  isCurrent: boolean;
  previousVersionId: number | null;
  curriculumScope: FeedbackCurriculumScope;
  description: string;
  instructions: string;
  status: FeedbackFormStatus;
  startDate: string | null;
  dueDate: string | null;
  anonymousResponses: boolean;
  allowSaveContinue: boolean;
  allowEditAfterSubmission: boolean;
  createdBy: string;
  createdAt: string;
  updatedAt: string;
  publishedAt: string | null;
  assignedCount: number;
  responseCount: number;
  startedCount: number;
  structureLocked: boolean;
  willCreateVersion: boolean;
  sections?: FeedbackSection[];
  response?: { id: number | null; status: LearnerFeedbackStatus; answers: Record<string, FeedbackAnswerValue>; submittedAt: string | null };
  delivery?: { id: number; occurrenceKey: string; sessionTitle: string; startsAt: string | null; endsAt: string | null } | null;
  reviewDelivery?: { id: number; reviewType: string; reviewName: string; completedAt: string } | null;
}

export interface FeedbackFormVersion {
  id: number;
  title: string;
  version: number;
  isCurrent: boolean;
  previousVersionId: number | null;
  status: FeedbackFormStatus;
  createdAt: string;
  updatedAt: string;
  publishedAt: string | null;
  deliveryCount: number;
  assignedCount: number;
  startedCount: number;
  responseCount: number;
}

export interface FeedbackFormInput {
  title: string;
  formType: FeedbackFormType;
  deliveryScope: FeedbackDeliveryScope;
  programmeId: string;
  cohortId: string;
  groupId: string;
  moduleCatalogueId: string;
  description: string;
  instructions: string;
  startDate: string | null;
  dueDate: string | null;
  anonymousResponses: boolean;
  allowSaveContinue: boolean;
  allowEditAfterSubmission: boolean;
  sections: FeedbackSection[];
}

export interface FeedbackCurriculumScope {
  programmeId: string; programmeName: string;
  cohortId: string; cohortName: string;
  groupId: string; groupName: string;
  moduleCatalogueId: string; moduleName: string;
}

export interface FeedbackCurriculumOptions {
  programmes: Array<{ id: string; name: string }>;
  cohorts: Array<{ id: string; name: string; programmeId: string }>;
  groups: Array<{ id: string; name: string; programmeId: string; cohortId: string }>;
  modules: Array<{ id: string; name: string; programmeId: string; cohortId: string; groupId: string }>;
}

export type LearnerFeedbackStatus = 'not_started' | 'in_progress' | 'completed';
export interface LearnerFeedbackListItem {
  id: number; title: string; description: string; assignedAt: string | null;
  dueDate: string | null; status: LearnerFeedbackStatus; responseId: number | null;
  deliveryId: number | null; sessionTitle: string; sessionStartsAt: string | null;
  formType: FeedbackFormType; moduleName: string;
  eventRecipientId?: number | null;
  eventAssignment?: { assignedAt: string; confirmed: boolean };
  reviewDeliveryId?: number | null;
}

export interface FeedbackResponse {
  id: number; formId: number; formTitle: string; templateKey: string; learnerId: string | null;
  formType: FeedbackFormType; deliveryId: number | null; sessionTitle: string; sessionStartsAt: string | null; tutorName: string;
  learnerName: string; programme: string; status: 'in_progress' | 'completed';
  startedAt: string; updatedAt: string; submittedAt: string | null;
  sections?: FeedbackSection[];
  activity?: FeedbackResponseActivity;
  assignedAt?: string | null;
}

export interface FeedbackResponseEmail {
  id: string; subject: string; body: string; to: string; from: string; sentBy: string;
  status: 'sending' | 'sent' | 'failed' | 'unknown'; error: string;
  createdAt: string; sentAt: string | null;
  qualityTicket?: { status: 'not_required' | 'pending' | 'closed' | 'failed'; error: string };
}

export interface FeedbackQrLayout {
  title: string;
  description: string;
  instructions: string;
  sections: FeedbackSection[];
}

export interface FeedbackQrPublication { formId: number; title: string; available: boolean }

export interface FeedbackQrResponse {
  id: string;
  formType: FeedbackFormType;
  title: string;
  email: string;
  respondentName?: string | null;
  submittedAt: string;
  formId?: number | null;
  templateKey?: string | null;
}

export interface FeedbackQrResponseDetail extends FeedbackQrResponse {
  layout: FeedbackQrLayout;
  answers: Record<string, FeedbackAnswerValue>;
}

export interface FeedbackResponseEmailContext {
  recipient: { name: string; email: string } | null;
  sender: string; replyTo: string; canSend: boolean; reason: string;
  emails: FeedbackResponseEmail[];
}

export interface FeedbackResponseActivity {
  kind: 'lecture' | 'review' | 'module' | 'event' | 'general';
  title: string;
  date: string | null;
  dateText?: string;
  tutorName: string;
  coachName?: string;
  relatedLearnerName?: string;
}

export interface FeedbackAnalyticsData {
  totalAssigned: number; notStarted: number; inProgress: number; completed: number;
  completionRate: number;
  ratingAverages: { questionId: number; question: string; average: number; responses: number; min?: number; max?: number }[];
  questionMetrics?: FeedbackQuestionMetric[];
  overallScore?: { score: number | null; scoredQuestions: number; includedQuestions: number };
  lectures?: FeedbackAnalyticsLecture[];
  insights?: FeedbackReportInsights;
}

export interface FeedbackReportInsights {
  classification?: FeedbackClassificationReport;
  stars: { average: number | null; answers: number; distribution: { stars: number; count: number }[] };
  categories: { formId: number; formTitle: string; version: number; category: string; score: number | null; scoredQuestions: number; includedQuestions: number; scoredAnswers: number }[];
  trend: { month: string; score: number | null; scoredQuestions: number; includedQuestions: number; scoredAnswers: number }[];
  undatedScoredAnswers: number;
}

export type FeedbackScoreClass = 'positive' | 'neutral' | 'negative' | 'unscored';
export interface FeedbackQualityTicket {
  id: string; publicId: string; status: string; assignedTo: string; assignedAccountId: number | null;
  notesCount: number; lastUpdate: string | null; version: string; syncPending: boolean;
  automationPending?: boolean; automationError?: string;
  /** Set when this one ticket's Ticketing-system copy is missing or not Quality-owned. */
  unavailable?: boolean; error?: string;
  replies?: { id: string | null; sender: string; senderRole: string; body: string; timestamp: string | null; attachments: number }[];
  localStatus?: string; statusMismatch?: boolean; responseNowPositive?: boolean;
  notes?: { id: string; body: string; author: string; createdAt: string }[];
  /** Quality review tickets only: evidence files the assignee attached to the ticket. */
  files?: { id: string; filename: string; size: number; author: string; createdAt: string }[];
  filesCount?: number;
}
export interface FeedbackQualityTicketCollection {
  tickets: Record<string, FeedbackQualityTicket>;
  automationReady: boolean | null;
}
export type FeedbackQualityTicketStatus = 'Open' | 'Pending' | 'Closed';
export type FeedbackQualityTicketAction =
  | { action: 'status'; status: FeedbackQualityTicketStatus }
  | { action: 'assign'; accountId: number | null }
  | { action: 'note'; body: string }
  | { action: 'sync' };
export interface FeedbackClassCounts { positive: number; neutral: number; negative: number; unscored: number }
export interface FeedbackClassificationReport extends FeedbackClassCounts {
  total: number;
  byType: (FeedbackClassCounts & { formType: FeedbackFormType })[];
  trend: (FeedbackClassCounts & { month: string })[];
  responses: { responseId: number; formId: number; formTitle: string; formType: FeedbackFormType; version: number; respondent: string; score: number | null; classification: FeedbackScoreClass; scoredQuestions: number; submittedAt: string | null; contextTitle?: string; groupName?: string }[];
}

export interface FeedbackDashboardReport extends FeedbackQuestionReport {
  forms?: { id: number; title: string; formType: string }[];
  groups: { id: string; name: string }[];
  modules?: { id: string; name: string }[];
  coverage: { assigned: number | null; submitted: number; rate: number | null };
}
export type FeedbackTicketReport = Pick<FeedbackDashboardReport, 'forms' | 'groups'> & {
  insights: { classification: FeedbackClassificationReport };
};
export interface FeedbackDashboardFilters {
  formId?: number; includeForms?: boolean; classificationsOnly?: boolean; formType?: string; groupId?: string; moduleId?: string; classification?: FeedbackScoreClass;
  submittedFrom?: string; submittedTo?: string;
}

export interface FeedbackAnalyticsLecture {
  deliveryId: number; moduleId: string; moduleName: string; sessionTitle: string;
  occurrenceKey: string; startsAt: string; cohortName: string; groupName: string;
  formTitle: string; version: number;
}
export interface FeedbackQuestionReport {
  questionMetrics: FeedbackQuestionMetric[];
  overallScore: NonNullable<FeedbackAnalyticsData['overallScore']>;
  selectionPending?: boolean;
  insights?: FeedbackReportInsights;
}
export interface FeedbackAnalyticsFilters { formId?: number; formType?: FeedbackFormType }

export interface FeedbackQuestionMetric {
  classification?: FeedbackClassCounts;
  questionId: number; question: string; type: FeedbackQuestionType;
  formId: number; formTitle: string; version: number; category: string;
  importance: FeedbackImportance; weight: number; includedInOverall: boolean;
  assignedCount: number | null; answeredCount: number; answerRate: number | null;
  score: number | null; scoredResponses: number;
  status: 'good' | 'watch' | 'needs_attention' | 'no_data' | 'not_scored';
  averageRating: number | null; scaleMax: number | null;
  distribution: { label: string; count: number }[];
}

export interface FeedbackLearnerOption { id: string; name: string; email: string; programme: string; cohort: string }
export interface FeedbackRecipient {
  key: string; learnerId: string; learnerName: string; email: string; programme: string;
  source: 'manual' | 'attendance' | 'module_assignment' | 'event_attendance' | 'event_rsvp' | 'completed_review'; deliveryId: number | null; occurrenceKey: string;
  sourceKey: string; sourceType: 'manual' | 'lecture' | 'event' | string;
  sourceLabel: string; sourceTitle: string; sourceSubtitle: string; sourceStartsAt: string | null;
  sessionTitle: string; sessionStartsAt: string | null; moduleName: string;
  assignedAt: string | null; dueDate: string | null;
  responseStatus: LearnerFeedbackStatus | 'pending_link'; formVersion: number; recipientType?: 'learner' | 'guest' | 'employer';
  relatedLearnerName?: string; pendingReason?: string;
  assignmentEmail?: {
    status: 'not_sent' | 'pending' | 'retry' | 'sending' | 'sent' | 'skipped' | 'failed' | 'uncertain' | 'unavailable';
    sentAt: string | null;
  };
}
export interface FeedbackAssignmentSource {
  key: string; type: 'manual' | 'lecture' | 'event' | string; label: string;
  title: string; subtitle: string; startsAt: string | null;
  assignedCount: number; responseCount: number;
  programmeId?: string; programmeName?: string; cohortId?: string; cohortName?: string;
  groupId?: string; groupName?: string; moduleCatalogueId?: string;
}
export interface FeedbackCoachGroup {
  key: string; name: string; email: string; learnerCount: number;
  reviewCount: number; completedCount: number; remainingCount: number;
}
export interface FeedbackCoachLearner {
  learnerId: string; learnerName: string; email: string; programme: string; coachName: string;
  reviewCount: number; completedCount: number; remainingCount: number; reviews: FeedbackRecipient[];
}
export interface FeedbackCoachRecipients {
  coaches: FeedbackCoachGroup[]; coachKey: string; learners: FeedbackCoachLearner[];
  totalLearners: number; totalReviews: number; totalCompleted: number;
  page: number; pageSize: number; pages: number;
}
export interface FeedbackDailyFilters {
  period: 'today' | 'yesterday' | '7days' | 'custom';
  from: string; to: string; search: string; coach: string; day: string; dayPage: number; page: number;
}
export interface FeedbackDailyRecipients {
  from: string; to: string; timeZone: string;
  coaches: { key: string; name: string; email: string }[];
  days: { date: string; learnerCount: number; assignmentCount: number }[];
  day: string; dayPage: number; dayPages: number; totalDays: number;
  totalLearners: number; totalAssignments: number; undatedCount: number;
  assignments: (FeedbackRecipient & { coachName: string; coachEmail: string })[];
  selectedTotal: number; page: number; pageSize: number; pages: number;
}
export interface FeedbackLectureOption {
  deliveryId: number; occurrenceKey: string; sessionTitle: string; moduleName: string;
  startsAt: string | null; assignedCount: number; responseCount: number;
}

function learnerPreviewQuery(learnerId?: string | number | null): string {
  return learnerId == null || learnerId === '' ? '' : `?learnerId=${encodeURIComponent(String(learnerId))}`;
}

function learnerFormsPath(learnerId?: string | number | null) {
  return `/my-forms/${learnerPreviewQuery(learnerId)}`;
}

const BASE = '/engagement_api/feedback';
export interface AttendeeRecipient {
  id: number; name: string; email: string; organization: string; learnerId: string | null;
  inviteStatus: 'pending' | 'sent' | 'failed' | 'uncertain'; error: string;
}
export interface AttendeePreview {
  attendeeCount: number; learnerCount: number; guestCount: number;
  errors: Array<{ row: number; error: string }>;
  attendees: Array<{ row: number; name: string; email: string; organization: string; learnerId: string | null }>;
  attendeePreviewTruncated: boolean;
}
export interface AttendeeDistribution { sent: number; failed: number; uncertain?: number; remaining: number; pending: number }
export interface AttendeeEmailCopy { subject: string; body: string }
export interface AttendeeEmailContext {
  setting: AttendeeEmailCopy;
  templates: Array<AttendeeEmailCopy & { key: string; name: string }>;
  sender: string; replyTo: string;
}
const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
let csrfPromise: Promise<string> | null = null;

async function csrfToken(): Promise<string> {
  if (!csrfPromise) {
    csrfPromise = fetch(`${BASE}/csrf/`, { credentials: 'include' })
      .then(async response => {
        const payload = await response.json().catch(() => ({})) as { csrfToken?: string; error?: string };
        if (!response.ok || !payload.csrfToken) throw new Error(payload.error || 'Unable to initialise request verification.');
        return payload.csrfToken;
      })
      .catch(error => { csrfPromise = null; throw error; });
  }
  return csrfPromise;
}

async function request<T>(path: string, init?: globalThis.RequestInit, timeoutMs?: number): Promise<T> {
  const method = (init?.method || 'GET').toUpperCase();
  const csrf = UNSAFE_METHODS.has(method) ? await csrfToken() : null;
  const controller = timeoutMs ? new AbortController() : null;
  const timeout = controller ? globalThis.setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const response = await fetch(`${BASE}${path}`, {
      credentials: 'include', ...init,
      signal: controller?.signal || init?.signal,
      headers: {
        'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest',
        ...(csrf ? { 'X-CSRFToken': csrf } : {}), ...(init?.headers || {}),
      },
    });
    const body = await response.json().catch(() => ({})) as { error?: string };
    if (!response.ok) throw Object.assign(new Error(body.error || `Request failed (${response.status})`), { status: response.status });
    if (UNSAFE_METHODS.has(method)) {
      reportingReads.invalidate();
      dashboardReads.invalidate();
    }
    return body as T;
  } catch (error) {
    if (controller?.signal.aborted) throw new Error('Curriculum options took too long to load. Please try again.');
    throw error;
  } finally {
    if (timeout !== null) globalThis.clearTimeout(timeout);
  }
}

// Reports survive the round trip from Analytics to a linked Quality ticket.
// Account changes clear registered resources, and explicit refresh bypasses the snapshot.
const dashboardReads = createCachedResource<unknown>('feedback-dashboard', path => request(path), 30000, 8);
// Other reporting requests share in-flight reads only.
const reportingReads = createCachedResource<unknown>('feedback-reporting', path => request(path), 0, 16);
function reportingRead<T>(path: string, signal?: AbortSignal): Promise<T> {
  return withCallerSignal(reportingReads.read(path) as Promise<T>, signal);
}

function dashboardParams(filters: FeedbackDashboardFilters) {
  const params = new URLSearchParams();
  if (filters.formId) params.set('formId', String(filters.formId));
  if (filters.includeForms) params.set('includeForms', '1');
  if (filters.classificationsOnly) params.set('classificationsOnly', '1');
  for (const key of ['formType', 'groupId', 'moduleId', 'classification', 'submittedFrom', 'submittedTo'] as const) {
    if (filters[key]) params.set(key, filters[key]);
  }
  return params;
}

export type LectureReviewQueue = {
  lectures: { id: number; session: string; startsAt: string | null; scheduled: string;
    group: string; reason: string; revision: number; speakersUnavailable?: boolean;
    speakers?: { key: string; name: string; displayName: string; visiting: boolean }[] }[];
  teachers: { id: number; name: string }[];
};

export type SatisfactionRow = {
  id: number; caseId: number; completedAt: string; viaCall: boolean; rating: number; percentage: number;
  classification: 'negative' | 'neutral' | 'positive'; status: 'open' | 'reviewed' | 'none';
};
export type SatisfactionDetail = SatisfactionRow & {
  answers: Record<string, number | string>; reviewedAt: string | null; version: number;
};
export type SatisfactionList = {
  total: number; open: number; negative: number; neutral: number; positive: number; pageSize: number;
  importedAt: string | null; items: SatisfactionRow[];
};

export const feedbackApi = {
  satisfaction: (query: string) => request<SatisfactionList>('/satisfaction/?' + query),
  satisfactionDetail: (id: number) => request<SatisfactionDetail>('/satisfaction/' + id + '/'),
  reviewSatisfaction: (id: number, status: 'open' | 'reviewed', version: number) =>
    request<SatisfactionDetail>('/satisfaction/' + id + '/', { method: 'POST', body: JSON.stringify({ status, version }) }),
  lectureReviews: () => reportingRead<LectureReviewQueue>('/lecture-reviews/'),
  confirmLecturer: (deliveryId: number, revision: number, choice: number | { speakerKey: string }) =>
    request<{ confirmed: number; teacher: string }>('/lecture-reviews/', {
      method: 'POST', body: JSON.stringify({ deliveryId, revision,
        ...(typeof choice === 'number' ? { staffId: choice } : { speakerKey: choice.speakerKey }) }),
    }),
  attendeeEmail: (id: number) => request<AttendeeEmailContext>(`/forms/${id}/attendee-email/`),
  saveAttendeeEmail: (id: number, copy: AttendeeEmailCopy) => request<{ setting: AttendeeEmailCopy }>(`/forms/${id}/attendee-email/`, { method: 'PATCH', body: JSON.stringify(copy) }),
  previewAttendeeEmail: (id: number, copy: AttendeeEmailCopy) => request<{ subject: string; html: string }>(`/forms/${id}/attendee-email/`, { method: 'POST', body: JSON.stringify({ ...copy, action: 'preview' }) }),
  attendees: (id: number) => request<{ recipients: AttendeeRecipient[] }>(`/forms/${id}/attendees/`),
  retryAttendeeInvitations: (id: number, pendingOnly = false) => request<AttendeeDistribution>(`/forms/${id}/attendees/`, {
    method: 'POST', body: JSON.stringify({ action: pendingOnly ? 'continue' : 'retry' }),
  }),
  importAttendees: async (id: number, file: File, preview = true) => {
    const data = new FormData(); data.append('file', file); data.append('preview', String(preview));
    const response = await fetch(`${BASE}/forms/${id}/attendees/`, {
      method: 'POST', credentials: 'include', body: data,
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': await csrfToken() },
    });
    const body = await response.json().catch(() => ({})) as { preview: AttendeePreview; added?: number } & Partial<AttendeeDistribution> & { error?: string };
    if (!response.ok) throw new Error(body.error || `Import failed (${response.status})`);
    return body;
  },
  employerForms: (employerId: string) => request<{ forms: EmployerFeedbackListItem[] }>(`/employers/${encodeURIComponent(employerId)}/`),
  employerForm: (employerId: string, deliveryId: string) => request<{ form: FeedbackForm & { relatedLearnerName: string } }>(`/employers/${encodeURIComponent(employerId)}/${encodeURIComponent(deliveryId)}/`),
  saveEmployerResponse: (employerId: string, deliveryId: string, answers: Record<string, FeedbackAnswerValue>, submit = false) => request<{ response: { id: number; status: string } }>(`/employers/${encodeURIComponent(employerId)}/${encodeURIComponent(deliveryId)}/response/`, { method: 'POST', body: JSON.stringify({ answers, submit }) }),
  uploadEmployerPhoto: async (employerId: string, deliveryId: string, questionId: number, file: File): Promise<FeedbackPhotoAnswer> => {
    const data = new FormData();
    data.append('photo', file);
    const response = await fetch(`${BASE}/employers/${encodeURIComponent(employerId)}/${encodeURIComponent(deliveryId)}/questions/${questionId}/photo/`, {
      method: 'POST', credentials: 'include', body: data,
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': await csrfToken() },
    });
    const body = await response.json() as { answer?: FeedbackPhotoAnswer; error?: string };
    if (!response.ok || !body.answer) throw new Error(body.error || 'Photo upload failed.');
    return body.answer;
  },
  curriculumOptions: () => request<FeedbackCurriculumOptions>('/curriculum-options/', undefined, 15000),
  listForms: (signal?: AbortSignal) => reportingRead<{ forms: FeedbackForm[]; summary: { totalForms: number; publishedForms: number; draftForms: number; totalResponses: number } }>('/forms/', signal),
  getForm: (id: number, signal?: AbortSignal) => reportingRead<{ form: FeedbackForm }>(`/forms/${id}/`, signal),
  versions: (id: number) => request<{ versions: FeedbackFormVersion[] }>(`/forms/${id}/versions/`),
  createForm: (input: FeedbackFormInput) => request<{ form: FeedbackForm }>('/forms/', { method: 'POST', body: JSON.stringify(input) }),
  updateForm: (id: number, input: Partial<FeedbackFormInput>) => request<{ form: FeedbackForm }>(`/forms/${id}/`, { method: 'PATCH', body: JSON.stringify(input) }),
  qrPublication: (id: number) => request<{ publication: FeedbackQrPublication | null }>(`/forms/${id}/qr-publication/`),
  setQrPublication: (id: number, enabled: boolean) => request<{ publication: FeedbackQrPublication | null }>(`/forms/${id}/qr-publication/`, { method: 'PATCH', body: JSON.stringify({ enabled }) }),
  qrResponse: (id: string) => reportingRead<{ response: FeedbackQrResponseDetail }>(`/qr-responses/${encodeURIComponent(id)}/`),
  deleteForm: (id: number) => request<{ ok: true }>(`/forms/${id}/`, { method: 'DELETE' }),
  setStatus: (id: number, status: FeedbackFormStatus) => request<{ form: FeedbackForm }>(`/forms/${id}/status/`, { method: 'POST', body: JSON.stringify({ status }) }),
  duplicateForm: (id: number) => request<{ form: FeedbackForm }>(`/forms/${id}/duplicate/`, { method: 'POST' }),
  learners: (search = '') => request<{ learners: FeedbackLearnerOption[] }>(`/learners/?search=${encodeURIComponent(search)}`),
  assign: (id: number, targetType: 'all_learners' | 'learner', targetIds: string[], dueDate?: string | null) => request(`/forms/${id}/assignments/`, { method: 'POST', body: JSON.stringify({ targetType, targetIds, dueDate }) }),
  recipients: (id: number, search = '', page = 1, pageSize = 50, sourceKey?: string) => {
    const params = new URLSearchParams({ search, page: String(page), pageSize: String(pageSize) });
    if (sourceKey === undefined) params.set('defaultSource', 'first');
    else if (sourceKey) params.set('source', sourceKey);
    return reportingRead<{ recipients: FeedbackRecipient[]; selectedSource?: string; sources: FeedbackAssignmentSource[]; lectures: FeedbackLectureOption[]; total: number; page: number; pageSize: number }>(`/forms/${id}/recipients/?${params}`);
  },
  recipientsByCoach: (id: number, search = '', coach = '', page = 1) => {
    const params = new URLSearchParams({ groupBy: 'coach', search, coach, page: String(page), pageSize: '25' });
    return request<FeedbackCoachRecipients>(`/forms/${id}/recipients/?${params}`);
  },
  recipientsByDay: (id: number, filters: FeedbackDailyFilters) => {
    const params = new URLSearchParams({ groupBy: 'day', pageSize: '25' });
    Object.entries(filters).forEach(([key, value]) => params.set(key, String(value)));
    return request<FeedbackDailyRecipients>(`/forms/${id}/recipients/?${params}`);
  },
  responses: (filters?: { formId?: number; includeVersions?: boolean; status?: string; learner?: string; submittedFrom?: string; submittedTo?: string; includeQrResponses?: boolean }, signal?: AbortSignal) => {
    const params = new URLSearchParams();
    if (filters?.formId) params.set('formId', String(filters.formId));
    if (filters?.status) params.set('status', filters.status);
    if (filters?.learner) params.set('learner', filters.learner);
    if (filters?.submittedFrom) params.set('submittedFrom', filters.submittedFrom);
    if (filters?.submittedTo) params.set('submittedTo', filters.submittedTo);
    if (filters?.includeQrResponses) params.set('includeQrResponses', '1');
    if (filters?.formId && filters.includeVersions) params.set('includeVersions', '1');
    return reportingRead<{ responses: FeedbackResponse[]; qrResponses?: FeedbackQrResponse[]; qrResponsesError?: string }>(`/responses/?${params}`, signal);
  },
  response: (id: number) => reportingRead<{ response: FeedbackResponse }>(`/responses/${id}/`),
  responseEmails: (id: number) => request<FeedbackResponseEmailContext>(`/responses/${id}/emails/`),
  retryEmailTicketClose: (id: number, emailId: string) => request<{ email: FeedbackResponseEmail }>(`/responses/${id}/emails/${emailId}/close-quality-ticket/`, { method: 'POST', body: '{}' }),
  sendResponseEmail: (id: number, payload: { requestId: string; subject: string; body: string; expectedRecipient: string }) => request<{ email: FeedbackResponseEmail }>(`/responses/${id}/emails/`, { method: 'POST', body: JSON.stringify(payload) }),
  createQualityTicket: (id: number) => request<{ ticket: { id: string; assignedTeam: string; status: string } }>(`/responses/${id}/quality-ticket/`, { method: 'POST' }),
  qualityTicketStatus: (id: number) => request<{ ticket: { id: string; assignedTeam: string; status: string } }>(`/responses/${id}/quality-ticket/`),
  qualityTickets: async (ids: number[]) => {
    const tickets: Record<string, FeedbackQualityTicket> = {};
    let automationReady: boolean | null = null;
    // Batch requests and bound concurrency rather than issuing one call per response.
    for (let index = 0; index < ids.length; index += 200) {
      const page = await reportingRead<FeedbackQualityTicketCollection>(`/quality-tickets/?responses=${ids.slice(index, index + 200).join(',')}`);
      Object.assign(tickets, page.tickets);
      if (page.automationReady === false) automationReady = false;
      else if (automationReady !== false && page.automationReady === true) automationReady = true;
    }
    return { tickets, automationReady };
  },
  qualityTicketDetail: (id: number) => reportingRead<{ ticket: FeedbackQualityTicket | null; assignees: { id: number; name: string }[] }>(`/quality-tickets/${id}/`),
  updateQualityTicket: (id: number, payload: FeedbackQualityTicketAction & { requestId: string; expectedVersion: string }) =>
    request<{ ticket: FeedbackQualityTicket }>(`/quality-tickets/${id}/`, { method: 'POST', body: JSON.stringify(payload) }),
  analytics: (filters?: { formId?: number; formType?: FeedbackFormType }) => {
    const params = new URLSearchParams();
    if (filters?.formId) params.set('formId', String(filters.formId));
    if (filters?.formType) params.set('formType', filters.formType);
    const query = params.toString();
    return request<{ analytics: FeedbackAnalyticsData }>(`/analytics/${query ? `?${query}` : ''}`);
  },
  questionAnalytics: (filters: FeedbackAnalyticsFilters & { moduleId?: string; deliveryId?: number; submittedFrom?: string; submittedTo?: string }) => {
    const params = new URLSearchParams();
    if (filters.formId) params.set('formId', String(filters.formId));
    if (filters.formType) params.set('formType', filters.formType);
    if (filters.moduleId) params.set('moduleId', filters.moduleId);
    if (filters.deliveryId) params.set('deliveryId', String(filters.deliveryId));
    if (filters.submittedFrom) params.set('submittedFrom', filters.submittedFrom);
    if (filters.submittedTo) params.set('submittedTo', filters.submittedTo);
    return request<{ analytics: FeedbackQuestionReport }>(`/analytics/questions/?${params}`);
  },
  insightsDashboard: <T extends FeedbackDashboardFilters>(filters: T, refresh = false) => {
    type Report = T extends { classificationsOnly: true } ? FeedbackTicketReport : FeedbackDashboardReport;
    return dashboardReads.read(`/analytics/insights/?${dashboardParams(filters)}`, { revalidate: refresh }) as Promise<{ analytics: Report }>;
  },
  scoreClassifications: async (filters: FeedbackDashboardFilters, signal?: AbortSignal) => {
    const params = dashboardParams(filters);
    params.set('classificationsOnly', '1');
    const result = await reportingRead<{ analytics: { insights: { classification: FeedbackClassificationReport } } }>(`/analytics/insights/?${params}`, signal);
    return result.analytics.insights.classification;
  },
  // Home already fetched the list for the badge. Use it for the first paint
  // only. A normal myForms read still goes to the server on every visit.
  peekMyForms: (learnerId?: string | number | null) => {
    const snapshot = reportingReads.peek(learnerFormsPath(learnerId), DEFAULT_TTL_MS) as { forms?: LearnerFeedbackListItem[] } | undefined;
    return Array.isArray(snapshot?.forms) ? snapshot.forms : undefined;
  },
  myForms: async (learnerId?: string | number | null) => {
    const path = learnerFormsPath(learnerId);
    try {
      return await reportingRead<{ forms: LearnerFeedbackListItem[] }>(path);
    } catch (error) {
      if (error instanceof Error && 'status' in error && (error.status === 401 || error.status === 403)) {
        reportingReads.invalidate(path);
      }
      throw error;
    }
  },
  latestAssignedRsvp: () => request<{ token: string | null }>('/my-rsvp/latest/'),
  myForm: (id: number, learnerId?: string | number | null) => request<{ form: FeedbackForm }>(`/my-forms/${id}/${learnerPreviewQuery(learnerId)}`),
  myDelivery: (id: number, learnerId?: string | number | null) => request<{ form: FeedbackForm }>(`/my-deliveries/${id}/${learnerPreviewQuery(learnerId)}`),
  myReviewDelivery: (id: number, learnerId?: string | number | null) => request<{ form: FeedbackForm }>(`/my-review-deliveries/${id}/${learnerPreviewQuery(learnerId)}`),
  myEventForm: (recipientId: number, formId: number, learnerId?: string | number | null) => request<{ form: FeedbackForm }>(`/my-event-recipients/${recipientId}/forms/${formId}/${learnerPreviewQuery(learnerId)}`),
  saveResponse: (id: number, answers: Record<string, FeedbackAnswerValue>, submit = false) => request<{ response: { id: number; status: string; submittedAt: string | null; updatedAt: string } }>(`/my-forms/${id}/response/`, { method: 'POST', body: JSON.stringify({ answers, submit }) }),
  saveDeliveryResponse: (id: number, answers: Record<string, FeedbackAnswerValue>, submit = false) => request<{ response: { id: number; status: string; submittedAt: string | null; updatedAt: string } }>(`/my-deliveries/${id}/response/`, { method: 'POST', body: JSON.stringify({ answers, submit }) }),
  saveReviewDeliveryResponse: (id: number, answers: Record<string, FeedbackAnswerValue>, submit = false) => request<{ response: { id: number; status: string; submittedAt: string | null; updatedAt: string } }>(`/my-review-deliveries/${id}/response/`, { method: 'POST', body: JSON.stringify({ answers, submit }) }),
  saveEventResponse: (recipientId: number, formId: number, answers: Record<string, FeedbackAnswerValue>, submit = false) => request<{ response: { id: number; status: string; submittedAt: string | null; updatedAt: string } }>(`/my-event-recipients/${recipientId}/forms/${formId}/response/`, { method: 'POST', body: JSON.stringify({ answers, submit }) }),
  uploadPhoto: async (formId: number, questionId: number, file: File, deliveryId?: number, reviewDeliveryId?: number): Promise<FeedbackPhotoAnswer> => {
    const formData = new FormData();
    formData.append('photo', file);
    const path = reviewDeliveryId
      ? `/my-review-deliveries/${reviewDeliveryId}/questions/${questionId}/photo/`
      : deliveryId ? `/my-deliveries/${deliveryId}/questions/${questionId}/photo/` : `/my-forms/${formId}/questions/${questionId}/photo/`;
    const response = await fetch(`${BASE}${path}`, {
      method: 'POST', credentials: 'include', body: formData,
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': await csrfToken() },
    });
    const body = await response.json().catch(() => ({})) as { answer?: FeedbackPhotoAnswer; error?: string };
    if (!response.ok || !body.answer) throw new Error(body.error || `Upload failed (${response.status})`);
    return body.answer;
  },
};

export const feedbackUploadUrl = (uploadId: string) => `${BASE}/uploads/${encodeURIComponent(uploadId)}/`;

export interface EmployerFeedbackListItem {
  id: number; title: string; learnerName: string; reviewName: string;
  completedAt: string; assignedAt: string; status: LearnerFeedbackStatus;
}
