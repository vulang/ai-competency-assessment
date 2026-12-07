import { CvSection, CvStatus } from './cv.model';

export type AnnotationState = 'unannotated' | 'needs_adjudication' | 'needs_review' | 'complete';

export interface AnnotationSpan {
  start: number;
  end: number;
  section?: string;
  indicator: string | null;
}

/** One annotator's label for a group, as cv-analyzer returned it. */
export interface AnnotatorLabel {
  group: string;
  level: number | null;
  spans: AnnotationSpan[];
  rationale: string;
  issues: string[];
}

export interface AnnotatorRecord {
  annotatorId: string;
  model: string;
  promptVersion: string;
  temperature: number;
  createdAt: string;
  labels: AnnotatorLabel[];
}

export interface GroupResolution {
  group: string;
  level: number | null;
  spans: AnnotationSpan[];
  resolution: 'agreed' | 'lower_of_adjacent' | 'adjudicated' | 'pending';
  needsAdjudication: string | null;
  pending: boolean;
}

export interface AnnotationIndicator {
  code: string;
  level: number;
  textVi: string;
  textEn: string;
}

export interface AnnotationGroup {
  code: string;
  nameVi: string;
  nameEn: string;
  indicators: AnnotationIndicator[];
  resolution: GroupResolution;
  adjudication: { level: number; spans: AnnotationSpan[]; reason: string; note: string | null; updatedAt: string } | null;
}

export interface AnnotationDocument {
  id: string;
  pseudoId: string;
  source: string;
  isSynthetic: boolean;
  status: CvStatus;
  preprocessingVersion: string;
  frameworkVersion: string;
  guidelineVersion: string;
  text: string;
  sections: CvSection[] | null;
  qualityFlags: string[] | null;
  state: AnnotationState;
  reviewRequested: boolean;
  humanReviewed: boolean;
  groups: AnnotationGroup[];
  annotations: { a: AnnotatorRecord | null; b: AnnotatorRecord | null };
}

export interface AnnotationTaskView {
  annotator: string;
  status: 'Pending' | 'Processing' | 'Done' | 'Failed';
  errorCode: string | null;
  attempts: number;
}

export interface AnnotationRow {
  id: string;
  pseudoId: string;
  source: string;
  isSynthetic: boolean;
  status: CvStatus;
  preprocessingVersion: string;
  state: AnnotationState;
  reviewRequested: boolean;
  humanReviewed: boolean;
  pending: { group: string; reason: string }[];
  adjudicated: number;
  tasks: AnnotationTaskView[];
}

export interface AnnotationSummary {
  framework: string;
  guidelineVersion: string;
  documents: number;
  byState: Record<string, number>;
  bySourceAndState: Record<string, Record<string, number>>;
  needsReviewQuality: number;
  awaitingPiiVerification: number;
  tasks: Record<string, number>;
  taskErrors: Record<string, number>;
  groups: number;
  resolutions: Record<string, number>;
  models: { annotatorId: string; model: string; promptVersion: string; documents: number }[];
  piiVerification: { required: boolean; minVerifiedDocuments: number; minRecall: number; verifiedVersions: string[] };
}

export interface PiiTypeResult {
  total: number;
  removed: number;
  recall: number;
}

export interface PiiVerification {
  preprocessingVersion: string;
  documents: number;
  byType: Record<string, PiiTypeResult>;
  passed: boolean;
  notes: string | null;
  recordedAt: string;
}

export interface RunResult {
  queued: number;
  alreadyAnnotated: number;
  awaitingPiiVerification: number;
  notEligible: number;
}

export interface AdjudicationRequest {
  level: number;
  spans: { start: number; end: number; indicator: string | null }[];
  reason: string;
  note: string;
}
