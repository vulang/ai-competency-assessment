import { CvSection } from './cv.model';

export type AnalysisStatus = 'Queued' | 'Processing' | 'Done' | 'Failed';
export type GroupStatus = 'SCORED' | 'NO_EVIDENCE' | 'NEEDS_REVIEW';

export interface ProfileIndicator {
  code: string;
  level: number;
  textVi: string;
  textEn: string;
}

/** Offsets count Unicode code points of the de-identified text; see `evidenceSegments`. */
export interface ProfileEvidence {
  start: number;
  end: number;
  section: string | null;
  source: string;
  indicator: ProfileIndicator | null;
}

export interface ProfileGroup {
  code: string;
  nameVi: string;
  nameEn: string;
  status: GroupStatus;
  /** Null when the group needs review: there is no level to show then. */
  level: number | null;
  evidence: ProfileEvidence[];
  missingIndicators: ProfileIndicator[];
  /** Staff only. */
  details: {
    predictedLevel: number;
    confidence: number;
    abstainReasons: string[];
    thresholdProbabilities: number[] | null;
  } | null;
}

export interface CvProfile {
  status: AnalysisStatus;
  errorCode: string | null;
  modelVersion: string;
  frameworkVersion: string;
  tierUsed: string | null;
  fallback: boolean;
  completedAt: string | null;
  groups: ProfileGroup[];
}

export interface PredictionRow {
  id: string;
  cvId: string;
  pseudoId: string;
  source: string;
  status: AnalysisStatus;
  trigger: string;
  modelVersion: string;
  tierUsed: string | null;
  fallback: boolean;
  fallbackReason: string | null;
  needsReview: boolean;
  latencyMs: number | null;
  llmCost: number | null;
  errorCode: string | null;
  requestedAt: string;
  completedAt: string | null;
  feedback: number;
}

export interface PredictionFeedback {
  group: string;
  level: number;
  note: string | null;
  updatedAt: string;
}

export interface PredictionDetail extends Omit<PredictionRow, 'feedback'> {
  dictionaryVersion: string | null;
  preprocessingVersion: string;
  frameworkVersion: string;
  tierAttempts: { tier: string; error: string | null; latencyMs: number }[] | null;
  llmModel: string | null;
  attempts: number;
  /** Null when the CV was processed again after this prediction. */
  text: string | null;
  sections: CvSection[] | null;
  groups: ProfileGroup[];
  feedback: PredictionFeedback[];
}

export interface Percentiles {
  p50: number | null;
  p95: number | null;
}

export interface PredictionSummary {
  preprocessing: { processed: number; failed: number; failureRate: number | null; errors: Record<string, number> };
  total: number;
  byStatus: Record<string, number>;
  byTier: Record<string, number>;
  fallbackReasons: Record<string, number>;
  fallbackRate: number | null;
  needsReviewRate: number | null;
  analysisMs: Percentiles;
  requestToResultMs: Percentiles;
  llmCostUsd: number;
}

export interface ModelBundle {
  version: string;
  manifestSha256: string;
  frameworkVersion: string;
  preprocessingVersion: string;
  dictionaryVersion: string;
  isActive: boolean;
  registeredAt: string;
  activatedAt: string | null;
  predictions: number;
}

export interface ModelSyncResult {
  registered: string[];
  changed: string[];
  invalid: string[];
}

export interface PredictionFilter {
  status: string;
  tier: string;
  needsReview: string;
}
