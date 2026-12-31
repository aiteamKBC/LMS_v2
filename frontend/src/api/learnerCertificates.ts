import { learningFetch } from '@/lib/personalLearning';
import { readLearnerJson, peekLearnerJson } from './learnerRead';
import type { CertificateTemplate } from './platformAdmin';

export type CertificateTemplateSummary = Pick<CertificateTemplate,
  'id' | 'version' | 'title' | 'minimumProgress' | 'requireFinalTest'> & { issuedModuleRefs?: string[] };

export interface LearnerCertificateEligibility {
  eligible: boolean;
  missing: string[];
  progressPercent: number;
  minimumProgress: number;
  trackableDone: number;
  trackableTotal: number;
  finalTestPassed: boolean;
  learner: {
    id: string;
    kind: string;
    name: string;
    email: string;
    programme: string;
    cohort: string;
    group: string;
    employer: string;
  };
}

export interface LearnerCertificate {
  id: number;
  certificateNumber: string;
  templateId: number;
  templateVersion: number;
  progressPercent: number;
  progressAtIssue?: number;
  otjHours?: number | null;
  displayTemplateId?: number;
  displayTemplateVersion?: number;
  refreshWarnings?: string[];
  snapshot: {
    certificateTitle?: string;
    bodyText?: string;
    layoutConfig?: CertificateTemplate['layoutConfig'];
    learner?: LearnerCertificateEligibility['learner'];
    programme?: string;
    moduleRef?: string;
    moduleTitle?: string;
    progressPercent?: number;
    otjHours?: number | null;
    minimumProgress?: number;
    finalTestPassed?: boolean;
  };
  issuedAt: string | null;
  pdfBlobUrl: string;
  verificationToken: string;
  verificationUrl: string;
  moduleRef?: string;
  moduleTitle?: string;
  revision?: number;
  correctedAt?: string | null;
}

export interface LearnerCertificateStatus {
  configured: boolean;
  template: CertificateTemplate | CertificateTemplateSummary | null;
  certificate: LearnerCertificate | null;
  eligibility?: LearnerCertificateEligibility;
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text();
  const data = text ? JSON.parse(text) : null;
  if (!response.ok) {
    throw new Error((data && data.error) || `Request failed (${response.status})`);
  }
  return data as T;
}

export async function fetchLearnerCertificateTemplate(kind: string, id: number | string, signal?: AbortSignal, revalidate = false) {
  return readLearnerJson<{ configured: boolean; template: CertificateTemplateSummary | null; csrfToken?: string }>(
    `/learner_api/certificates/${kind}/${id}/template/?summary=1`, { ttlMs: 30_000, signal, revalidate },
  );
}

export async function issueLearnerProgrammeCertificate(kind: string, id: string, csrfToken: string) {
  if (!csrfToken) throw new Error('Request verification is unavailable. Please reload the page.');
  return readJson<LearnerCertificateStatus & { issued: boolean }>(await learningFetch(`${statusUrl(kind, id)}issue/`, {
    method: 'POST', credentials: 'include',
    headers: { 'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest' },
  }));
}

export async function issueLearnerModuleCertificate(kind: string, id: number | string, subjectRef: string, csrfToken: string) {
  if (!csrfToken) throw new Error('Request verification is unavailable. Please reload the page.');
  const response = await learningFetch(`/learner_api/certificates/${kind}/${id}/modules/${encodeURIComponent(subjectRef)}/issue/`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'X-CSRFToken': csrfToken, 'X-Requested-With': 'XMLHttpRequest' },
  });
  return readJson<LearnerCertificateStatus & { issued: boolean }>(response);
}

const statusUrl = (kind: string, id: string, moduleRef?: string) =>
  `/learner_api/certificates/${kind}/${encodeURIComponent(id)}/${moduleRef ? `modules/${encodeURIComponent(moduleRef)}/` : ''}`;

/** Existing ownership-checked GET; never calls the idempotent issuance endpoint. */
export function fetchLearnerCertificateStatus(kind: string, id: string, moduleRef?: string, signal?: AbortSignal, revalidate = false) {
  return readLearnerJson<LearnerCertificateStatus>(statusUrl(kind, id, moduleRef), { signal, revalidate, ttlMs: 30_000 });
}

export function peekLearnerCertificateStatus(kind: string, id: string, moduleRef?: string) {
  return peekLearnerJson<LearnerCertificateStatus>(statusUrl(kind, id, moduleRef));
}
