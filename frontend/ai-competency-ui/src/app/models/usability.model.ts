import { Language } from '../core/cv/profile-display';

export interface UsabilityAnswers {
  answers: number[];
  comment: string | null;
  language: Language;
}

export interface UsabilityState {
  eligible: boolean;
  response: (UsabilityAnswers & { submittedAt: string }) | null;
}

export interface UsabilitySummary {
  instrumentVersion: string;
  scores: {
    responses: number;
    mean: number | null;
    standardDeviation: number | null;
    median: number | null;
    minimum: number | null;
    maximum: number | null;
    itemMeans: number[];
  };
  usedCv: number;
  usedTest: number;
  comments: string[];
}
