import { AnnotationSpan, PiiTypeResult } from '../../models/annotation.model';

export const LEVELS = ['0 – No evidence', '1 – Basic', '2 – Intermediate', '3 – Advanced'];

export const STATE_TEXT: Record<string, string> = {
  unannotated: 'Waiting for both annotators',
  needs_adjudication: 'Needs adjudication',
  needs_review: 'Test-set review',
  complete: 'Complete'
};

export const REASON_TEXT: Record<string, string> = {
  missing_annotation: 'an annotator has not labelled it',
  invalid_label: 'an annotator gave no valid level',
  missing_span: 'a level 1–3 without located evidence',
  evidence_disagreement: 'one annotator found evidence, the other did not',
  level_gap: 'levels differ by two or more',
  agreed: 'annotators agree',
  lower_of_adjacent: 'adjacent levels: the lower one is kept',
  adjudicated: 'decided by a person',
  pending: 'needs a person'
};

export const ANNOTATION_ERRORS: Record<string, string> = {
  span_required: 'A level 1–3 needs at least one evidence span (thesis §2.3).',
  spans_need_level: 'Level 0 cannot have evidence spans; remove them or choose a level.',
  invalid_span: 'A span is outside the text.',
  invalid_indicator: 'Choose an indicator of this group for every span.',
  indicator_above_level: 'A span cites an indicator above the chosen level; raise the level or change the indicator.',
  indicator_at_level_required: 'At least one span must cite an indicator at the chosen level.',
  invalid_level: 'Choose a level from 0 to 3.',
  no_active_framework: 'No CV framework is active.',
  invalid_source: 'Only sources A, B and D are annotated.',
  pii_verification_required: 'PII recall on real CVs has not passed for this preprocessing version.',
  annotator_not_configured: 'The LLM annotator is not configured in cv-analyzer.',
  llm_unavailable: 'The LLM endpoint did not answer.',
  llm_invalid_output: 'The LLM reply could not be used.',
  pii_residue: 'Identifying details were found in the text; it was not sent.',
  document_not_ready: 'The CV is not ready for annotation.'
};

export interface MarkedSegment {
  start: number;
  end: number;
  text: string;
  a: boolean;
  b: boolean;
  draft: boolean;
}

/**
 * Splits text at every span boundary so each piece can show which spans cover it. Each piece keeps
 * its offset, so a text selection inside it maps back to offsets in the stored text.
 */
export function markSegments(text: string, a: AnnotationSpan[], b: AnnotationSpan[], draft: AnnotationSpan[]): MarkedSegment[] {
  const characters = Array.from(text);
  const cuts = new Set([0, characters.length]);
  for (const s of [...a, ...b, ...draft]) {
    cuts.add(Math.max(0, Math.min(characters.length, s.start)));
    cuts.add(Math.max(0, Math.min(characters.length, s.end)));
  }
  const points = [...cuts].sort((x, y) => x - y);
  const covers = (spans: AnnotationSpan[], start: number, end: number) => spans.some(s => s.start <= start && s.end >= end);
  const segments: MarkedSegment[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const [start, end] = [points[i], points[i + 1]];
    if (end > start) segments.push({ start, end, text: characters.slice(start, end).join(''), a: covers(a, start, end),
      b: covers(b, start, end), draft: covers(draft, start, end) });
  }
  return segments;
}

/** Trims whitespace from a selected range; null when nothing but whitespace was selected. */
export function trimRange(text: string, start: number, end: number): { start: number; end: number } | null {
  const characters = Array.from(text);
  let [s, e] = [Math.min(start, end), Math.max(start, end)];
  while (s < e && /\s/.test(characters[s])) s++;
  while (e > s && /\s/.test(characters[e - 1])) e--;
  return e > s ? { start: s, end: e } : null;
}

/**
 * Reads the aggregates of a research/evaluate.py report (its printed summary or --report file).
 * Only documents and per-type recall are kept; the report's leak list names people.
 */
export function parseEvaluationReport(json: string): { documents: number; byType: Record<string, PiiTypeResult> } | null {
  try {
    const report = JSON.parse(json) as { documents?: unknown; pii?: { by_type?: Record<string, PiiTypeResult> } };
    if (typeof report.documents !== 'number' || !report.pii?.by_type) return null;
    const byType: Record<string, PiiTypeResult> = {};
    for (const [type, r] of Object.entries(report.pii.by_type)) {
      byType[type] = { total: Number(r.total), removed: Number(r.removed), recall: Number(r.recall) };
    }
    return { documents: report.documents, byType };
  } catch {
    return null;
  }
}

/** Document IDs from review-request.json (splits.py) or a pasted list. */
export function parseDocumentIds(input: string): string[] {
  try {
    const parsed = JSON.parse(input) as { documentIds?: unknown } | unknown[];
    const list = Array.isArray(parsed) ? parsed : (parsed as { documentIds?: unknown }).documentIds;
    if (Array.isArray(list)) return list.filter((x): x is string => typeof x === 'string');
  } catch { /* a plain list */ }
  return input.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi) ?? [];
}

export function annotationError(error: { error?: unknown }, fallback: string): string {
  const code = (error.error as { error?: string } | null)?.error;
  return (code && ANNOTATION_ERRORS[code]) || fallback;
}
