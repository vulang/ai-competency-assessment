"""Unicode and whitespace normalization for Vietnamese/English CV text (thesis §1.4.2, §2.5).

Case is preserved and tool names are never translated or stemmed; lower-casing belongs to feature
extraction, not to the stored text.
"""
import re
import unicodedata

# Look-alike letters produced by some PDF fonts and keyboards.
_LOOKALIKES = str.maketrans({
    "Ð": "Đ",  # Icelandic Eth used for Đ
    "ð": "đ",
    "Ɖ": "Đ",  # African D
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
})
_INVISIBLE = re.compile("[­​‌‍⁠﻿]")
_SPACES = re.compile("[   -   　\t\v]")
# Bullet glyphs, including Wingdings/Symbol private-use bullets exported by Word.
_BULLETS = re.compile("^[ ]*[•●▪■◦‣∙·◆►➢⁃–]+[ ]*", re.M)
_CONTROL = re.compile("[\x00-\x08\x0b\x0e-\x1f\x7f]")

_TONES = {"̀", "́", "̃", "̉", "̣"}
# Syllable-final oa/oe/uy carrying the tone on the second vowel ("new style": hoà, thuỷ).
# Not after q, where u belongs to the consonant (quý is the same in both styles).
_NEW_STYLE = re.compile(r"(?<![qQ])([oOuU])([àáảãạÀÁẢÃẠèéẻẽẹÈÉẺẼẸỳýỷỹỵỲÝỶỸỴ])(?![^\W\d_])")
_PAIRS = {"o": "ae", "u": "y"}


def _to_old_style(match: re.Match) -> str:
    first, second = match.group(1), match.group(2)
    decomposed = unicodedata.normalize("NFD", second)
    base, marks = decomposed[0], decomposed[1:]
    if base.lower() not in _PAIRS[first.lower()]:
        return match.group(0)
    tone = "".join(m for m in marks if m in _TONES)
    rest = "".join(m for m in marks if m not in _TONES)
    return unicodedata.normalize("NFC", first + tone) + unicodedata.normalize("NFC", base + rest)


def normalize_text(text: str) -> str:
    """Return NFC text with one tone-placement convention and canonical whitespace.

    Tone marks on syllable-final oa/oe/uy are moved to the first vowel (hoà → hòa, thuỷ → thủy),
    the convention of most Vietnamese news text, so the same word has one spelling.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    text = _INVISIBLE.sub("", text.translate(_LOOKALIKES))
    text = _CONTROL.sub("", _SPACES.sub(" ", text))
    text = unicodedata.normalize("NFC", text)
    text = _NEW_STYLE.sub(_to_old_style, text)
    text = _BULLETS.sub("• ", text)
    lines = [re.sub(" {2,}", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub("\n{3,}", "\n\n", text).strip()


def fold(text: str) -> str:
    """Lower-case and strip Vietnamese diacritics character by character.

    The result has the same length as the input, so offsets found in folded text index the original.
    """
    out = []
    for ch in text:
        if ch in "đĐ":
            out.append("d")
            continue
        base = unicodedata.normalize("NFD", ch)[0] if ord(ch) > 127 else ch
        out.append(base.lower() if len(base.lower()) == 1 else ch)
    return "".join(out)
