import { createContext } from 'react';
import type { HubAnswer, AssessmentKind, HubEvidence } from './contracts';
import type { PreviewCall, responses, teaching } from './previewData';

export const PR_MCM_START_DAY = '2026-12-14';

export interface Booking {
  id: string;
  kind: AssessmentKind;
  learner: string;
  date: string;
  coach: string;
  programme: string;
}
export interface Session extends Booking {
  detailAvailable?: boolean;
  callSummary?: { count: number; recorded: number };
  endedLms?: boolean;
  nativeLms?: boolean;
  detail?: SessionDetailData;
  state: string;
  matched: boolean;
  transcript: boolean;
  active: boolean;
  version: string;
  programmeVersion?: string;
  answers: HubAnswer[];
  ksbs?: { id: string; code: string; status: string; explanation: string; evidence: HubEvidence[] }[];
  old: null | { score: number | null; rag: string | null; version: string; metrics: [string, string][] };
}
// Only evidence explicitly associated with this session can populate the detail tabs.
export type SessionAssessment = Pick<Session, 'state' | 'version' | 'answers' | 'programmeVersion' | 'ksbs'>;
export interface SessionDetailData {
  sessionId: string;
  assessment?: SessionAssessment;
  manager?: string;
  managerEmail?: string;
  learnerEmail?: string;
  cohort?: string;
  subject?: string;
  status?: string;
  planned?: string;
  completed?: string;
  actualStart?: string;
  actualEnd?: string;
  assigned?: boolean;
  reviewer?: string;
  attendance?: {
    name: string;
    sessionRole?: 'Learner' | 'Manager' | 'Coach';
    meetingRole?: string;
    attended?: boolean;
    seconds?: number;
    status: string;
  }[];
  calls?: {
    id: string;
    employee: string;
    date: string;
    time?: string;
    duration: string;
    answered: boolean;
    recordings: string[];
  }[];
  transcript?: HubEvidence[];
  satisfaction?: { question: string; answer: string }[];
  feedback?: { question: string; answer: string }[];
  history?: { type: 'assignment' | 'review' | 'signed'; text: string; date: string }[];
}
export type Call = PreviewCall & {
  agent: string;
  recordings: { rating: string | null; score: number | null; transcript?: string; duration?: string }[];
};
export type LectureCall = Pick<Call, 'id' | 'employee' | 'date' | 'time' | 'answered' | 'duration'> & {
  lectures: { id: string; title: string; group: string | null; date: string }[];
};
export type LectureLinks = {
  byLecture: Map<string, LectureCall[]>;
  byCall: Map<string, LectureCall['lectures']>;
};
export type Action = {
  id: string;
  title: string;
  status: string;
  priority?: string;
  severity?: string;
  due?: string;
  owner?: string;
};
export interface LiveData {
  sessions: Session[];
  start: string;
  unmatched: Booking[];
  history: {
    id: string;
    date: string;
    kind: AssessmentKind;
    coach: string;
    metrics: [string, string][];
    status: string;
  }[];
  calls: Call[];
  callsUnavailable?: boolean;
  lectureLinks?: LectureLinks | null;
  teaching: (typeof teaching[number] & {
    tutorKey?: string | null;
    unified?: boolean;
    analysisStatus?: string;
    heldSeconds?: number | null;
    actualStart?: string | null;
    recordingLinked?: boolean;
  })[];
  responses: typeof responses;
  tickets: Action[];
  plans: Action[];
  findings: Action[];
  signed: { source_type: string; source_id: string }[];
}
export const LiveContext = createContext<LiveData | null>(null);
export const distinct = (values: string[]) => [...new Set(values.filter(Boolean))].sort();
