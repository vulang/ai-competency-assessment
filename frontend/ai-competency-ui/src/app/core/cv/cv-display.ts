import { CvSection } from '../../models/cv.model';
import { sliceText } from './text-offsets';

/** Quality flags from preprocessing (thesis §2.5). Blocking flags refuse automatic inference. */
export const FLAG_TEXT: Record<string, string> = {
  empty_text: 'No text could be extracted.',
  too_short: 'There is too little text to assess.',
  high_noise: 'The text contains many unreadable characters.',
  legacy_encoding: 'The file uses an old Vietnamese font encoding (TCVN3/VNI). Export it again with a Unicode font.',
  low_ocr_confidence: 'The scan is hard to read.',
  ocr_unavailable: 'Scanned pages could not be read.',
  ocr_used: 'Scanned pages were read with OCR.',
  multi_column: 'Two columns were read one after the other.',
  text_boxes: 'Text boxes were found; their reading order may differ from the page.',
  layout_tables: 'Layout tables were read cell by cell.',
  no_sections: 'No section headings were recognised.',
  truncated: 'Only the first 10 pages were read.'
};

export const BLOCKING_FLAGS = ['empty_text', 'too_short', 'high_noise', 'legacy_encoding', 'low_ocr_confidence', 'ocr_unavailable'];

const ERROR_TEXT: Record<string, string> = {
  consent_required: 'Please give your consent before uploading a CV.',
  consent_unavailable: 'CV collection is not open yet: no consent form has been approved.',
  consent_version_changed: 'The consent form has changed. Please read it again.',
  confirmations_incomplete: 'Please tick every statement to give your consent.',
  file_required: 'Choose a file to upload.',
  file_too_large: 'The file is larger than the upload limit.',
  unsupported_format: 'Only PDF and DOCX files are accepted.',
  unsupported_word_variant: 'This Word file type is not supported. Save it as a .docx document.',
  pdf_unreadable: 'The PDF could not be opened. It may be damaged or password-protected.',
  docx_unreadable: 'The DOCX file could not be opened.',
  docx_too_large: 'The DOCX file is too large when unpacked.',
  duplicate_file: 'You have already uploaded this file.',
  too_many_documents: 'You have reached the maximum number of CVs. Delete one first.',
  storage_unavailable: 'The file could not be stored. Please try again later.',
  analyzer_unavailable: 'The CV could not be processed because the analysis service is unavailable.',
  processing_timeout: 'Processing took too long.',
  original_missing: 'The original file is no longer available.',
  pii_residue: 'Identifying details could not be removed reliably, so no text was kept.',
  invalid_analyzer_output: 'Processing produced an invalid result.',
  purpose_required: 'Choose a purpose before reading CVs.',
  placeholders_remain: 'Fill in every bracketed placeholder before publishing.',
  approver_required: 'Record who approved the form.',
  published_forms_are_immutable: 'Published forms cannot be changed. Create a new version.',
  version_exists: 'That version already exists.',
  invalid_version: 'Use 3–64 lowercase letters, digits, dots, dashes or underscores for the version.',
  original_deleted: 'The original file has been deleted, so the CV cannot be processed again.',
  already_queued: 'The CV is already waiting to be processed.'
};

export function errorText(code: string | null | undefined, fallback = 'Something went wrong.'): string {
  return (code && ERROR_TEXT[code]) || fallback;
}

/** The message for an HTTP error whose body is { error: code }. */
export function cvError(error: { error?: unknown; status?: number }, fallback: string): string {
  const code = (error.error as { error?: string } | null)?.error;
  if (code) return errorText(code, fallback);
  return error.status === 413 ? errorText('file_too_large') : fallback;
}

export const TOKEN = /\[(NAME|EMAIL|PHONE|URL|ID_NUMBER|DOB|ADDRESS|DEMOGRAPHIC)\]/g;

/** Splits text so replacement tokens can be highlighted. */
export function tokenSegments(text: string): { text: string; token: boolean }[] {
  const parts: { text: string; token: boolean }[] = [];
  let cursor = 0;
  for (const match of text.matchAll(TOKEN)) {
    if (match.index! > cursor) parts.push({ text: text.slice(cursor, match.index), token: false });
    parts.push({ text: match[0], token: true });
    cursor = match.index! + match[0].length;
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), token: false });
  return parts;
}

export interface SectionBlock {
  label: string;
  heading: string;
  language: string;
  body: string;
}

export function sectionBlocks(text: string | null, sections: CvSection[] | null): SectionBlock[] {
  if (!text) return [];
  if (!sections?.length) return [{ label: 'HEADER', heading: '', language: 'und', body: text }];
  return sections.map(s => ({ label: s.label, heading: s.heading, language: s.language, body: sliceText(text, s.body_start, s.end).trim() }));
}

export function formatBytes(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(0)} MB` : `${Math.round(bytes / 1024)} KB`;
}

export const ACCEPTED_TYPES = '.pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document';

/** Client-side check before upload; the server checks the bytes again. */
export function uploadProblem(file: File, maxBytes: number): string | null {
  if (!/\.(pdf|docx)$/i.test(file.name)) return errorText('unsupported_format');
  if (file.size > maxBytes) return `${errorText('file_too_large')} (${formatBytes(maxBytes)})`;
  return null;
}

export const STAFF_PURPOSES = [
  { code: 'quality_review', label: 'Quality review of preprocessing' },
  { code: 'annotation', label: 'Annotation' },
  { code: 'research_analysis', label: 'Research analysis' },
  { code: 'data_management', label: 'Data management' }
];

export const IN_PROGRESS = ['Pending', 'Processing'];
