/**
 * Text offsets of cv-analyzer count Unicode code points, as Python does, while JavaScript strings are
 * indexed in UTF-16 units. The two differ after an emoji. Offsets are stored and exchanged as code points.
 */
export function sliceText(text: string, start: number, end?: number): string {
  return Array.from(text).slice(start, end).join('');
}

/** The code point offset of a UTF-16 index, such as one from a text selection. */
export function codePointOffset(text: string, index: number): number {
  return Array.from(text.slice(0, index)).length;
}
