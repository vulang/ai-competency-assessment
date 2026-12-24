import { AnalysisStatus } from './prediction.model';

export type CvStatus = 'Pending' | 'Processing' | 'Ready' | 'NeedsReview' | 'Failed';

export interface CvConsentConfirmation {
  code: string;
  textVi: string;
  textEn: string;
}

export interface CvConsentForm {
  version: string;
  status: 'Draft' | 'Published';
  isActive: boolean;
  title: string;
  bodyVi: string;
  bodyEn: string;
  retentionMonths: number;
  confirmations: CvConsentConfirmation[];
  approvedBy: string | null;
  approvalNotes: string | null;
  publishedAt: string | null;
}

export interface CvConsentState {
  form: CvConsentForm | null;
  consent: { formVersion: string; acceptedAt: string } | null;
  consentCurrent: boolean;
  maxUploadBytes: number;
}

export interface CvStatusView {
  id: string;
  status: CvStatus;
  qualityFlags: string[] | null;
  autoInferenceAllowed: boolean;
  preprocessingVersion: string | null;
  errorCode: string | null;
  processedAt: string | null;
  analysisStatus: AnalysisStatus | null;
}

export interface CvSummary extends CvStatusView {
  fileName: string | null;
  format: string;
  createdAt: string;
  purgeAfter: string | null;
  originalDeleted: boolean;
}

/** Stored as produced by cv-analyzer, hence snake_case. Offsets index the de-identified text. */
export interface CvSection {
  label: string;
  heading: string;
  start: number;
  body_start: number;
  end: number;
  language: string;
}

export interface CvDetail extends CvSummary {
  text: string | null;
  sections: CvSection[] | null;
  languages: { primary: string; bilingual: boolean; share?: Record<string, number> } | null;
  institutions: { type: string; start: number; end: number }[] | null;
  extraction: Record<string, unknown> | null;
  piiCounts: Record<string, number> | null;
  qualityMetrics: Record<string, number> | null;
}

export interface CvAdminDocument {
  id: string;
  pseudoId: string;
  source: string;
  isSynthetic: boolean;
  status: CvStatus;
  format: string;
  preprocessingVersion: string | null;
  qualityFlags: string[] | null;
  autoInferenceAllowed: boolean;
  piiCounts: Record<string, number> | null;
  errorCode: string | null;
  attempts: number;
  createdAt: string;
  processedAt: string | null;
  characters: number;
}

export interface CvAdminDetail extends Omit<CvDetail, 'fileName'> {
  pseudoId: string;
  source: string;
  isSynthetic: boolean;
  attempts: number;
}

export interface CvAdminSummary {
  documents: number;
  byStatus: Record<string, number>;
  bySource: Record<string, number>;
  byPreprocessingVersion: Record<string, number>;
  flags: Record<string, number>;
  activeConsents: number;
  participants: number;
}

export interface CvAuditEntry {
  id: number;
  occurredAt: string;
  actor: string;
  actorRole: string;
  action: string;
  purpose: string;
  pseudoId: string | null;
  documentId: string | null;
  detail: string | null;
}

export interface SaveConsentForm {
  version: string;
  title: string;
  bodyVi: string;
  bodyEn: string;
  retentionMonths: number;
}
