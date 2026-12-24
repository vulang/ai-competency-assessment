import { GroupStatus, ProfileIndicator } from './prediction.model';
import { LevelNumber } from './test.model';

export type IntegrationState = 'CONSISTENT' | 'CV_HIGHER' | 'TEST_HIGHER' | 'CV_NO_EVIDENCE';
export type Recommendation = 'UPDATE_CV' | 'PRACTICAL_ASSESSMENT' | 'LEARN';

export interface ComparedLevels {
  cvStatus: GroupStatus;
  /** Null when the CV analysis was not certain enough; 0 means insufficient evidence. */
  cvLevel: number | null;
  testLevel: LevelNumber | null;
  testPercent: number | null;
  /** Null unless both sources gave a result. */
  state: IntegrationState | null;
  recommendation: Recommendation | null;
}

export interface IntegrationGroup extends ComparedLevels {
  code: string;
  nameVi: string;
  nameEn: string;
  indicators: ProfileIndicator[];
}

export interface IntegrationReport {
  rulesVersion: string;
  createdAt: string;
  cvId: string;
  cvAnalysedAt: string;
  modelVersion: string;
  testSessionId: string;
  testTitle: string;
  testCompletedAt: string;
  groups: IntegrationGroup[];
}

export interface IntegrationReportResponse {
  hasCvProfile: boolean;
  hasTestProfile: boolean;
  report: IntegrationReport | null;
}

export interface IntegrationStatistics {
  /** Null for the row over all groups. */
  group: string | null;
  compared: number;
  notCompared: number;
  bothLevels: number;
  spearman: number | null;
  pearson: number | null;
  exactAgreement: number | null;
  agreementWithinOne: number | null;
  states: Record<IntegrationState, number>;
  /** Counts by CV level 0–3 (rows) and test level 1–3 (columns). */
  matrix: number[][];
}

export interface IntegrationSummary {
  rulesVersion: string;
  maxConsistentDifference: number;
  participants: number;
  total: IntegrationStatistics;
  groups: IntegrationStatistics[];
}

export interface IntegrationCase {
  pseudoId: string;
  cvPredictionId: string;
  rulesVersion: string;
  groups: (ComparedLevels & { group: string })[];
}
