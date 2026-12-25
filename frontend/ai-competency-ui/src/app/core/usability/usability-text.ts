/** The System Usability Scale (Brooke, 1996), version sus-v1. Item order decides the score, so it must not change. */
export const USABILITY_TEXT = {
  vi: {
    title: 'Khảo sát tính khả dụng',
    lead: 'Hãy cho biết cảm nhận của bạn sau khi dùng hệ thống. Khảo sát là tự nguyện, gồm 10 câu và mất khoảng hai phút.',
    privacy: 'Nhóm nghiên cứu chỉ xem điểm và góp ý, không thấy ai đã trả lời. Bạn có thể sửa hoặc xóa câu trả lời bất cứ lúc nào.',
    notEligible: 'Khảo sát mở sau khi bạn hoàn thành một bài trắc nghiệm hoặc có một CV đã được phân tích.',
    scale: 'Chọn từ 1 (hoàn toàn không đồng ý) đến 5 (hoàn toàn đồng ý).',
    low: 'Hoàn toàn không đồng ý',
    high: 'Hoàn toàn đồng ý',
    items: [
      'Tôi nghĩ rằng tôi muốn sử dụng hệ thống này thường xuyên.',
      'Tôi thấy hệ thống này phức tạp một cách không cần thiết.',
      'Tôi thấy hệ thống này dễ sử dụng.',
      'Tôi nghĩ rằng tôi cần có người am hiểu kỹ thuật hỗ trợ mới dùng được hệ thống này.',
      'Tôi thấy các chức năng trong hệ thống này được kết hợp tốt với nhau.',
      'Tôi thấy hệ thống này có quá nhiều điểm không nhất quán.',
      'Tôi cho rằng hầu hết mọi người sẽ học cách dùng hệ thống này rất nhanh.',
      'Tôi thấy hệ thống này rất rườm rà khi sử dụng.',
      'Tôi cảm thấy rất tự tin khi sử dụng hệ thống này.',
      'Tôi phải học nhiều thứ trước khi có thể bắt đầu dùng hệ thống này.'
    ],
    comment: 'Góp ý thêm (không bắt buộc)',
    commentHelp: 'Điều gì giúp ích, điều gì gây khó khăn? Xin đừng ghi tên, thông tin liên hệ hay chi tiết giúp nhận ra bạn.',
    missing: 'Câu chưa trả lời:',
    save: 'Gửi câu trả lời',
    update: 'Cập nhật câu trả lời',
    remove: 'Xóa câu trả lời',
    saved: 'Đã lưu câu trả lời. Cảm ơn bạn!',
    removed: 'Đã xóa câu trả lời.',
    failed: 'Chưa thực hiện được. Vui lòng thử lại.',
    loadFailed: 'Không tải được khảo sát. Vui lòng tải lại trang.',
    back: 'Về trang chính'
  },
  en: {
    title: 'Usability survey',
    lead: 'Tell us how you found the system. The survey is voluntary, has 10 statements and takes about two minutes.',
    privacy: 'The research team sees scores and comments only, not who gave them. You can change or delete your answers at any time.',
    notEligible: 'The survey opens after you complete a test or have an analysed CV.',
    scale: 'Choose from 1 (strongly disagree) to 5 (strongly agree).',
    low: 'Strongly disagree',
    high: 'Strongly agree',
    items: [
      'I think that I would like to use this system frequently.',
      'I found the system unnecessarily complex.',
      'I thought the system was easy to use.',
      'I think that I would need the support of a technical person to be able to use this system.',
      'I found the various functions in this system were well integrated.',
      'I thought there was too much inconsistency in this system.',
      'I would imagine that most people would learn to use this system very quickly.',
      'I found the system very cumbersome to use.',
      'I felt very confident using the system.',
      'I needed to learn a lot of things before I could get going with this system.'
    ],
    comment: 'Comments (optional)',
    commentHelp: 'What helped, and what got in the way? Please leave out names, contact details and anything that identifies you.',
    missing: 'Not answered yet:',
    save: 'Send answers',
    update: 'Update answers',
    remove: 'Delete answers',
    saved: 'Your answers are saved. Thank you!',
    removed: 'Your answers are deleted.',
    failed: 'That did not work. Please try again.',
    loadFailed: 'The survey could not be loaded. Please reload the page.',
    back: 'Back to home'
  }
} as const;

export const ITEM_COUNT = USABILITY_TEXT.en.items.length;
