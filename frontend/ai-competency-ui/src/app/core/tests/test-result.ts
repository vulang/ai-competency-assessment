/** Pure rules for showing a candidate's result. A percent of null means the test did not measure the group. */
import { LevelNumber } from '../../models/test.model';

export interface ResultGroup {
  groupName: string;
  rawScore: number | null;
  maxScore: number | null;
  percent: number | null;
  level: LevelNumber | null;
}

export interface ResultResponse {
  questionId: number;
  content: string;
  finalAnswer: string;
  scoreEarned: number;
  aiFeedback: string | null;
  metadata?: { group?: string };
}

export interface TestResult {
  examTitle: string;
  totalScore: number;
  passScore: number;
  passed: boolean;
  endTime: string;
  /** Absent for adaptive tests, which have no levels per group. */
  groupScores?: ResultGroup[];
  responses: ResultResponse[];
}

const ADAPTIVE_GROUPS = ['Fundamental', 'Data', 'Critical Thinking', 'AI Use Cases', 'AI Ethics', 'AI Tools', 'Future of Work'];
const LEVELS = { 1: 'Basic', 2: 'Intermediate', 3: 'Advanced' } as const;

export function levelLabel(group: ResultGroup): string {
  if (group.percent === null) return 'Not measured';
  return group.level ? LEVELS[group.level] : 'Pending';
}

/** Standard tests return group scores; adaptive ones are counted from the responses. */
export function resultGroups(result: TestResult): ResultGroup[] {
  if (result.groupScores?.length) return result.groupScores;
  return ADAPTIVE_GROUPS.map(groupName => {
    const items = result.responses.filter(r => r.metadata?.group === groupName);
    const correct = items.filter(r => r.scoreEarned > 0).length;
    const measured = items.length > 0;
    return {
      groupName, level: null,
      rawScore: measured ? correct : null,
      maxScore: measured ? items.length : null,
      percent: measured ? (correct / items.length) * 100 : null
    };
  });
}

export function formatAnswer(answer: string): string {
  let text = answer;
  try {
    const parsed: unknown = JSON.parse(answer);
    if (Array.isArray(parsed)) text = parsed.join(', ');
  } catch { /* Plain text answers are shown as they are. */ }
  return text?.trim() ? text : 'No answer provided.';
}
