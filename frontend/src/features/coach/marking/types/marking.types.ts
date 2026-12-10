import type { MarkingKind } from '@/lib/markingKind';

export type MarkingQueueFilter = 'all' | 'pending' | 'overdue' | 'accepted' | 'referred';
export type MarkingScope = 'official' | 'personal';
export type MarkingQueueKind = MarkingKind | 'all';

/** One answer within a step. ``text`` is always present; list formats also carry ``items``. */
export interface MarkingSectionEntry {
  label: string;
  text: string;
  format?: 'text' | 'value' | 'checks' | 'time' | 'ksbs' | 'evidence' | 'slides';
  items?: Array<{
    label?: string; passed?: boolean;
    date?: string; topic?: string; hours?: string;
    code?: string; explanation?: string;
    name?: string; url?: string; points?: string;
    title?: string; body?: string;
  }>;
}

export interface MarkingSection {
  step: number;
  title: string;
  entries: MarkingSectionEntry[];
}

/** A monthly report's answers for the two review tabs: steps 2-4 and steps 5-8. */
export interface MonthlySections {
  /** The report month (YYYY-MM); scopes step 5's activity table. */
  month: string;
  assignment: MarkingSection[];
  reflection: MarkingSection[];
}

export interface MarkingSubmission {
  version?: number;
  id: string;
  learnerId?: string;
  learner: string;
  initials?: string;
  programme: string;
  group?: string;
  activityType: string;
  activityTitle: string;
  module: string;
  week: string;
  status: string;
  learningReflection: string;
  ksbCodes: string[];
  applicationText: string;
  benefitExplanation: string;
  qualityScore: number;
  coachFeedback: string | null;
  reviewedBy: string | null;
  submittedDisplay: string;
  submittedAt?: string | null;
  elapsedDays: number;
  isOverdue: boolean;
}

export interface MarkingQueueSummary {
  totalItems: number;
  activeLearners: number;
  pendingItems: number;
  acceptedItems: number;
  referredItems: number;
  overdueItems: number;
  assignmentItems: number;
  reflectionItems: number;
}

export interface MarkingQueuePagination {
  page: number;
  pageSize: number;
  totalItems: number;
  totalPages: number;
  hasNext: boolean;
  hasPrevious: boolean;
}

export interface MarkingQueueRequest {
  scope: MarkingScope;
  status: MarkingQueueFilter;
  kind: MarkingQueueKind;
  /** Canonical learner profile ID; independent of enrolment/evidence route IDs. */
  learnerId?: string;
  page: number;
  pageSize?: number;
}

export interface MarkingQueueResponse<T = MarkingSubmission> {
  items?: T[];
  summary?: MarkingQueueSummary;
  pagination?: MarkingQueuePagination;
  detail?: string;
  message?: string;
}

