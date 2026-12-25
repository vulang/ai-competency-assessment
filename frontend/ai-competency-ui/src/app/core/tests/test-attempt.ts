/** Pure rules for a candidate's attempt: time left, question states, local draft and submit payload. */

export interface CandidateQuestion {
  id: number;
  type: string;
  content: string;
  metadata?: { options?: string[] };
}

export interface CandidateSession {
  sessionId: string;
  exam: { id: number; title: string; durationMinutes: number };
  startTime: string;
  questions: CandidateQuestion[];
}

/** mcq_multi answers are arrays of options; every other type is a string. */
export type Answer = string | string[];

export interface Attempt {
  answers: Record<number, Answer>;
  flagged: number[];
  currentIndex: number;
}

export type AnswerKind = 'single' | 'multi' | 'text';
export type TimerState = 'normal' | 'warning' | 'critical' | 'expired';

const TRUE_FALSE_TYPES = ['true_false', 'tf'];

export function answerKind(type: string): AnswerKind {
  if (type === 'mcq_multi') return 'multi';
  return type === 'mcq_single' || TRUE_FALSE_TYPES.includes(type) ? 'single' : 'text';
}

export function answerOptions(question: CandidateQuestion): string[] {
  return TRUE_FALSE_TYPES.includes(question.type) ? ['True', 'False'] : question.metadata?.options ?? [];
}

// ── Time ─────────────────────────────────────────────────────────────────────

export function remainingSeconds(startTime: string, durationMinutes: number, now: number): number {
  const deadline = new Date(startTime).getTime() + durationMinutes * 60_000;
  return Math.max(0, Math.ceil((deadline - now) / 1000));
}

export function timerState(seconds: number): TimerState {
  if (seconds <= 0) return 'expired';
  if (seconds <= 60) return 'critical';
  return seconds <= 300 ? 'warning' : 'normal';
}

export function formatTime(seconds: number): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  return hours ? `${hours}:${pad(minutes)}:${pad(seconds % 60)}` : `${minutes}:${pad(seconds % 60)}`;
}

// ── Question states ──────────────────────────────────────────────────────────

export function isAnswered(answer: Answer | undefined): boolean {
  return Array.isArray(answer) ? answer.length > 0 : !!answer?.trim();
}

/** Question positions (zero-based) by state; a flagged question also counts as answered or unanswered. */
export function summarize(questions: CandidateQuestion[], attempt: Attempt) {
  const positions = questions.map((_, index) => index);
  const answered = (index: number) => isAnswered(attempt.answers[questions[index].id]);
  return {
    answered: positions.filter(answered),
    unanswered: positions.filter(index => !answered(index)),
    flagged: positions.filter(index => attempt.flagged.includes(questions[index].id))
  };
}

// ── Draft ────────────────────────────────────────────────────────────────────

const draftKey = (sessionId: string) => `test-draft:${sessionId}`;

/** Restores the saved draft, ignoring anything that does not fit the session's questions. */
export function loadDraft(storage: Storage, sessionId: string, questions: CandidateQuestion[]): Attempt {
  const saved = readDraft(storage, sessionId);
  const answers: Record<number, Answer> = {};
  for (const { id, type } of questions) {
    const value = saved?.answers?.[id];
    answers[id] = answerKind(type) === 'multi'
      ? (Array.isArray(value) ? value : [])
      : (typeof value === 'string' ? value : '');
  }
  const index = saved?.currentIndex ?? 0;
  return {
    answers,
    flagged: questions.map(q => q.id).filter(id => Array.isArray(saved?.flagged) && saved.flagged.includes(id)),
    currentIndex: Number.isInteger(index) && index >= 0 && index < questions.length ? index : 0
  };
}

function readDraft(storage: Storage, sessionId: string): Partial<Attempt> | null {
  try {
    return JSON.parse(storage.getItem(draftKey(sessionId)) ?? 'null');
  } catch {
    return null;
  }
}

/** Returns false when the browser refuses to store the draft, for example when storage is full. */
export function saveDraft(storage: Storage, sessionId: string, attempt: Attempt): boolean {
  try {
    storage.setItem(draftKey(sessionId), JSON.stringify(attempt));
    return true;
  } catch {
    return false;
  }
}

export function clearDraft(storage: Storage, sessionId: string): void {
  try {
    storage.removeItem(draftKey(sessionId));
  } catch { /* A leftover draft must not stop the candidate from reaching the results. */ }
}

// ── Submit ───────────────────────────────────────────────────────────────────

/** Sends every question, including blank ones; mcq_multi answers are JSON array strings. */
export function buildSubmitPayload(questions: CandidateQuestion[], answers: Attempt['answers']) {
  return {
    responses: questions.map(({ id, type }) => ({
      questionId: id,
      answer: type === 'mcq_multi' ? JSON.stringify(answers[id] ?? []) : (answers[id] as string) ?? ''
    }))
  };
}
