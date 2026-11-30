"""Paragraph-level language labels for Vietnamese/English CVs (thesis §2.5).

CVs here are Vietnamese, English or a mix, so a transparent rule is used instead of a general
language identifier: Vietnamese letters and tone marks signal Vietnamese, English function words
signal English. Labels: vi, en, mixed, und (too short or no signal, e.g. a list of tool names).
"""
import re
import unicodedata

_WORD = re.compile(r"[^\W\d_]+")
_VI_MARKS = {"̀", "́", "̃", "̉", "̣", "̂", "̆", "̛"}
_EN_FUNCTION = frozenset("""
a an and are as at be been by for from has have i in into is it its my of on or our that the their this to
using used was we were which while with within developed built designed implemented managed led worked
responsible improved created analyzed applied achieved
""".split())
_VI_PLAIN = frozenset("va cua cac nhung trong cho voi duoc la mot nhieu toi chung cung da dang se khi tai".split())


def _is_vietnamese_word(word: str) -> bool:
    if "đ" in word or "Đ" in word:
        return True
    return any(m in _VI_MARKS for m in unicodedata.normalize("NFD", word))


def label(text: str) -> str:
    words = _WORD.findall(text)
    if len(words) < 3:
        return "und"
    vi = sum(_is_vietnamese_word(w) for w in words) / len(words)
    lower = [w.lower() for w in words]
    en = sum(w in _EN_FUNCTION for w in lower) / len(words)
    if vi < 0.1:
        vi = max(vi, 0.5 * sum(w in _VI_PLAIN for w in lower) / len(words))
    if vi >= 0.1 and en >= 0.08:
        return "mixed"
    if vi >= 0.1:
        return "vi"
    if en >= 0.08:
        return "en"
    return "und"


def summarize(paragraphs: list[str]) -> dict:
    """Character share per label and whether the document is bilingual."""
    chars = {"vi": 0, "en": 0, "mixed": 0, "und": 0}
    for paragraph in paragraphs:
        chars[label(paragraph)] += len(paragraph)
    labelled = chars["vi"] + chars["en"] + chars["mixed"]
    share = {k: round(v / labelled, 4) if labelled else 0.0 for k, v in chars.items() if k != "und"}
    bilingual = labelled > 0 and (share["mixed"] >= 0.1 or (share["vi"] >= 0.1 and share["en"] >= 0.1))
    primary = max(("vi", "en", "mixed"), key=lambda k: chars[k]) if labelled else "und"
    return {"primary": primary, "bilingual": bilingual, "share": share, "chars": chars}
