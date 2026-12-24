import { ProfileEvidence, ProfileGroup } from '../../models/prediction.model';

export type Language = 'vi' | 'en';

export const ANALYSIS_IN_PROGRESS = ['Queued', 'Processing'];

export const PROFILE_TEXT = {
  vi: {
    title: 'Hồ sơ năng lực AI từ CV',
    lead: 'Hồ sơ cho biết CV của bạn thể hiện bằng chứng gì cho bảy nhóm năng lực AI. Đây là kết quả tự động phục vụ nghiên cứu, không phải là đánh giá con người bạn.',
    pending: 'CV đang được phân tích. Trang này tự cập nhật.',
    failed: 'Không phân tích được CV này.',
    retry: 'Phân tích lại',
    fallback: 'Mô hình dự phòng đã được dùng cho kết quả này, nên có thể có nhiều nhóm cần đánh giá bổ sung hơn.',
    noEvidence: 'Không đủ bằng chứng',
    noEvidenceHelp: 'CV chưa nêu bằng chứng cho nhóm này. Điều đó không có nghĩa là bạn thiếu năng lực.',
    needsReview: 'Cần đánh giá bổ sung',
    needsReviewHelp: 'Hệ thống chưa đủ chắc chắn để đưa ra mức cho nhóm này.',
    levels: ['Không đủ bằng chứng', 'Cơ bản', 'Trung cấp', 'Nâng cao'],
    evidence: 'Bằng chứng trong CV',
    evidenceCount: 'đoạn bằng chứng',
    chooseGroup: 'Chọn một nhóm để xem các đoạn bằng chứng được đánh dấu.',
    noSpans: 'Không có đoạn bằng chứng nào cho nhóm này.',
    recommendations: 'Gợi ý bước tiếp theo',
    recommendationHelp: 'Nếu bạn đã có kinh nghiệm này, hãy nêu cụ thể trong CV: việc đã làm, công cụ và kết quả. Nếu chưa, đây là nội dung nên học tiếp.',
    text: 'CV đã khử định danh'
  },
  en: {
    title: 'AI competency profile from your CV',
    lead: 'The profile shows what evidence your CV gives for seven groups of AI competency. It is an automatic result for research, not a judgement of you as a person.',
    pending: 'The CV is being analysed. This page updates by itself.',
    failed: 'This CV could not be analysed.',
    retry: 'Analyse again',
    fallback: 'A fallback model produced this result, so more groups may need further assessment.',
    noEvidence: 'Insufficient evidence',
    noEvidenceHelp: 'The CV does not show evidence for this group. That does not mean you lack the competency.',
    needsReview: 'Needs further assessment',
    needsReviewHelp: 'The system was not certain enough to give a level for this group.',
    levels: ['Insufficient evidence', 'Basic', 'Intermediate', 'Advanced'],
    evidence: 'Evidence in the CV',
    evidenceCount: 'evidence passage(s)',
    chooseGroup: 'Choose a group to see its evidence highlighted.',
    noSpans: 'There is no evidence passage for this group.',
    recommendations: 'Suggested next steps',
    recommendationHelp: 'If you already have this experience, describe it in your CV: what you did, with which tools and with what result. If not, it is a good topic to learn next.',
    text: 'De-identified CV'
  }
};

/** Outcome of a group in words. Level 0 and abstention are named, never shown as a low score. */
export function outcomeLabel(group: ProfileGroup, language: Language): string {
  const text = PROFILE_TEXT[language];
  if (group.status === 'NEEDS_REVIEW' || group.level === null) return text.needsReview;
  return text.levels[group.level];
}

export const PREDICTION_ERRORS: Record<string, string> = {
  not_analysed: 'This CV has not been analysed yet.',
  no_active_model: 'CV analysis is not open yet: no model has been activated.',
  document_not_ready: 'This CV cannot be analysed automatically.',
  already_analysed: 'This CV has already been analysed.',
  document_changed: 'The CV was processed again after the analysis was requested.',
  superseded: 'Replaced by a newer request.',
  analysis_timeout: 'The analysis took too long.',
  preprocessing_version_mismatch: 'The active model needs CVs of another preprocessing version. Reprocess the CV.',
  no_tier_available: 'No model tier could answer.',
  model_store_unavailable: 'The model storage could not be read.',
  framework_not_published: 'The bundle needs a competency framework version that is not published.',
  already_active: 'This version is already active.',
  unknown_version: 'This version is not registered.',
  invalid_feedback: 'Choose a level from 0 to 3.',
  prediction_not_done: 'Only finished analyses can be corrected.',
  purpose_required: 'Choose a purpose before reading CVs.'
};

export function predictionError(error: { error?: unknown }, fallback: string): string {
  const code = (error.error as { error?: string } | null)?.error;
  return (code && PREDICTION_ERRORS[code]) || fallback;
}

export interface EvidenceSegment {
  text: string;
  evidence: ProfileEvidence[];
}

/**
 * Splits text at evidence boundaries. The analyzer counts Unicode code points, while JavaScript strings
 * are indexed in UTF-16 units, so text is cut as an array of code points.
 */
export function evidenceSegments(text: string, evidence: ProfileEvidence[]): EvidenceSegment[] {
  const characters = Array.from(text);
  const clamp = (offset: number) => Math.max(0, Math.min(characters.length, offset));
  const points = [...new Set([0, characters.length, ...evidence.flatMap(e => [clamp(e.start), clamp(e.end)])])].sort((a, b) => a - b);
  return points.slice(1).map((end, i) => ({
    text: characters.slice(points[i], end).join(''),
    evidence: evidence.filter(e => e.start <= points[i] && e.end >= end)
  }));
}
