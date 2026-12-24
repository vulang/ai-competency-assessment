import { ComparedLevels, IntegrationCase, IntegrationState } from '../../models/integration.model';
import { Language, PROFILE_TEXT } from '../cv/profile-display';

export const STATES: readonly IntegrationState[] = ['CONSISTENT', 'CV_HIGHER', 'TEST_HIGHER', 'CV_NO_EVIDENCE'];

export const INTEGRATION_TEXT = {
  vi: {
    title: 'So sánh hồ sơ CV và bài trắc nghiệm',
    lead: 'CV cho biết kinh nghiệm bạn đã trình bày; bài trắc nghiệm cho biết kết quả trong điều kiện kiểm tra. Hai kết quả được đặt cạnh nhau theo từng nhóm và không gộp thành một điểm chung. Đây là kết quả tự động phục vụ nghiên cứu.',
    incomplete: 'Cần có cả hai hồ sơ để so sánh.',
    needCv: 'Chưa có CV nào được phân tích xong.',
    openCv: 'Mở CV của tôi',
    needTest: 'Bạn chưa hoàn thành bài trắc nghiệm chuẩn.',
    openTest: 'Đến trang bài trắc nghiệm',
    chart: 'Mức theo bảy nhóm năng lực',
    chartHelp: '1 = Cơ bản, 2 = Trung cấp, 3 = Nâng cao. Ở CV, 0 nghĩa là không đủ bằng chứng, không phải năng lực thấp. Nhóm chưa có mức thì không có điểm trên biểu đồ.',
    group: 'Nhóm năng lực',
    cv: 'CV',
    test: 'Trắc nghiệm',
    comparison: 'So sánh',
    correct: 'đúng',
    noTestLevel: 'Chưa có mức',
    states: {
      CONSISTENT: 'Nhất quán',
      CV_HIGHER: 'CV cao hơn',
      TEST_HIGHER: 'Trắc nghiệm cao hơn',
      CV_NO_EVIDENCE: 'CV chưa có bằng chứng'
    },
    notCompared: 'Chưa so sánh được',
    recommendations: 'Khuyến nghị',
    noRecommendations: 'Không có khuyến nghị nào cho các nhóm đã so sánh.',
    advice: {
      UPDATE_CV: 'Bài trắc nghiệm cho kết quả tốt hơn những gì CV thể hiện. Nếu bạn đã có kinh nghiệm này, hãy bổ sung bằng chứng cụ thể vào CV: việc đã làm, công cụ và kết quả.',
      PRACTICAL_ASSESSMENT: 'CV thể hiện mức cao hơn kết quả trắc nghiệm. Một bài đánh giá thực hành sẽ giúp làm rõ nhóm này.',
      LEARN: 'Cả hai nguồn đều chưa cho thấy mức trên Cơ bản. Các nội dung dưới đây là bước học tiếp theo.'
    },
    openProfile: 'Xem bằng chứng trong CV',
    openResult: 'Xem kết quả trắc nghiệm'
  },
  en: {
    title: 'Your CV and test profiles compared',
    lead: 'The CV shows the experience you described; the test shows results under test conditions. They are placed side by side for each group and never merged into one score. This is an automatic result for research.',
    incomplete: 'Both profiles are needed for a comparison.',
    needCv: 'No CV of yours has a finished analysis yet.',
    openCv: 'Open My CV',
    needTest: 'You have not completed the standard test yet.',
    openTest: 'Go to the tests',
    chart: 'Levels in the seven competency groups',
    chartHelp: '1 = Basic, 2 = Intermediate, 3 = Advanced. For the CV, 0 means insufficient evidence, not low competency. A group without a level has no point on the chart.',
    group: 'Competency group',
    cv: 'CV',
    test: 'Test',
    comparison: 'Comparison',
    correct: 'correct',
    noTestLevel: 'No level yet',
    states: {
      CONSISTENT: 'Consistent',
      CV_HIGHER: 'CV higher',
      TEST_HIGHER: 'Test higher',
      CV_NO_EVIDENCE: 'No evidence in the CV'
    },
    notCompared: 'Not comparable yet',
    recommendations: 'Recommendations',
    noRecommendations: 'There are no recommendations for the groups compared.',
    advice: {
      UPDATE_CV: 'Your test result is stronger than what the CV shows. If you have this experience, add specific evidence to your CV: what you did, with which tools and with what result.',
      PRACTICAL_ASSESSMENT: 'Your CV shows a higher level than the test. A practical assessment would help to clarify this group.',
      LEARN: 'Neither source shows more than a Basic level yet. The topics below are a good next step for learning.'
    },
    openProfile: 'See the evidence in your CV',
    openResult: 'See your test result'
  }
};

export function cvOutcome(group: ComparedLevels, language: Language): string {
  const text = PROFILE_TEXT[language];
  return group.cvLevel === null ? text.needsReview : text.levels[group.cvLevel];
}

export function testOutcome(group: ComparedLevels, language: Language): string {
  return group.testLevel === null ? INTEGRATION_TEXT[language].noTestLevel : PROFILE_TEXT[language].levels[group.testLevel];
}

export function stateLabel(state: IntegrationState | null, language: Language): string {
  const text = INTEGRATION_TEXT[language];
  return state ? text.states[state] : text.notCompared;
}

export interface CaseRow extends ComparedLevels {
  pseudoId: string;
  group: string;
}

/** Compared groups of all reports, largest difference first, for choosing typical cases (thesis §3.9). */
export function caseRows(cases: IntegrationCase[], state: string, group: string): CaseRow[] {
  const difference = (row: CaseRow) => Math.abs((row.cvLevel ?? 0) - (row.testLevel ?? 0));
  return cases.flatMap(c => c.groups.map(g => ({ ...g, pseudoId: c.pseudoId })))
    .filter(row => row.state && (!state || row.state === state) && (!group || row.group === group))
    .sort((a, b) => difference(b) - difference(a));
}
