/** Native Quality Hub contracts. Definitions and capabilities come from the server. */
export type HubMode = 'executive' | 'manager' | 'team';
export type AssessmentKind = 'PR' | 'MCM';
export type Rag = 'green' | 'amber' | 'red';

export interface HubCapabilities {
  modes: HubMode[];
  canAllocate: boolean;
  canRequestAnalysis: boolean;
  canReview: boolean;
}

export interface HubCriterion {
  id: string;
  label: string;
  descriptors: Partial<Record<'gold' | Rag, string>>;
  evidenceInstructions: string;
  scores: number[];
  deterministic?: 'duration' | 'timeframe';
}

export interface HubDefinition {
  kind: AssessmentKind;
  version: string;
  title: string;
  rulesVersion: string;
  evidenceInstructions: string;
  criteria: HubCriterion[];
}

export interface HubEvidence {
  id: string;
  sessionId: string;
  sourceReference: string;
  text: string;
  speaker?: string | null;
  timestamp?: string | null;
}

export interface HubAnswer {
  id: string;
  label: string;
  score: number;
  rag: Rag;
  status: string;
  explanation: string;
  evidence: HubEvidence[];
  reviewedForm?: HubEvidence;
  limitations: string[];
  origin: 'ai-suggestion';
  deterministic: boolean;
}

export interface HubAssessment {
  sessionId: string;
  sourceVersion: string;
  formVersion: string;
  inputFingerprint: string;
  origin: 'ai-suggestion';
  answers: HubAnswer[];
}

export interface HumanAnswer {
  score: number | null;
  explanation: string;
  adoptedFrom?: { inputFingerprint: string; criterionId: string; sourceVersion: string; formVersion: string };
}

export type SourceState<T> =
  | { state: 'loading' }
  | { state: 'unavailable'; message: string }
  | { state: 'available'; data: T; readAt: string };
