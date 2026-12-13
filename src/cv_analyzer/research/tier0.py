"""Tier 0: lexicon and rules (thesis §2.6).

The lexicon (data/dictionary/cv-lexicon-*.yaml) lists cues by kind; the rules below turn the cues of
one sentence into a level per group, following annotation guide v4:

- A sentence is strong when it has an action verb and is not in a list section (header, skills,
  languages, certifications, education). Only strong sentences set a level, except that a course
  or competition line with AI content sets FUTURE_OF_WORK 1 in any section.
- Basic needs the group's subject in a strong sentence: AI work (an AI term or a named ML method,
  guide v4 "What counts as AI") for FOUNDATION and APPLICATION, data
  work for DATA, an AI tool or a prompt for TOOLS, a check on AI output for CRITICAL_THINKING, an
  ethics term next to AI or data work for ETHICS. Teaching an AI subject is FOUNDATION 1.
- Intermediate needs what guide v4 calls a technical choice or verification in the same sentence: a
  named method or an evaluation (FOUNDATION), deployment plus a method or evaluation (APPLICATION),
  a data-quality step (DATA), integration through an API or automation (TOOLS), a protection measure
  (ETHICS). CRITICAL_THINKING and FUTURE_OF_WORK stop at Basic.
- Advanced also needs a cue of responsibility, design or leadership in the same sentence (§2.6: Tier
  0 never gives Advanced without one).

A group's level is the highest any sentence reaches. Mentions that set no level, such as a tool in a
skills list, are kept as weak hits. Confidence is a heuristic, not a calibrated probability (that is
Phase 7): 0.55 for one supporting sentence, plus 0.1 for each further one up to 0.95; for level 0,
0.9 without any hit and 0.6 with weak hits only.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import yaml

from .dataset import GROUPS

_SENTENCE = re.compile(r"[^\n.!?;•]+(?:[.!?;]+|$)", re.MULTILINE)


@dataclass
class Lexicon:
    version: str
    list_sections: frozenset[str]
    cues: dict[str, re.Pattern]

    @classmethod
    def load(cls, path: Path | str) -> "Lexicon":
        spec = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        cues = {kind: re.compile(r"(?<!\w)(?:" + "|".join(f"(?:{p})" for p in patterns) + r")(?!\w)", re.IGNORECASE)
                for kind, patterns in spec["cues"].items()}
        return cls(spec["version"], frozenset(spec["sections"]["list"]), cues)

    def kinds(self, sentence: str) -> dict[str, list[str]]:
        found = {}
        for kind, pattern in self.cues.items():
            matches = [m.group(0) for m in pattern.finditer(sentence)]
            if matches:
                found[kind] = matches
        return found


@dataclass
class Hit:
    group: str
    level: int
    start: int
    end: int
    section: str
    cues: dict[str, list[str]] = field(default_factory=dict)


def sentences(record: dict) -> list[tuple[int, int, str]]:
    """(start, end, section label) of each sentence or list item, offsets in the stored text."""
    text = record.get("text") or ""
    sections = sorted(record.get("sections") or [], key=lambda s: s["start"])
    result = []
    for match in _SENTENCE.finditer(text):
        start, end = match.start(), match.end()
        while start < end and text[start].isspace():
            start += 1
        if end - start < 3:
            continue
        section = next((s["label"] for s in reversed(sections) if s["start"] <= start), "UNKNOWN")
        result.append((start, end, section))
    return result


def _levels(k: dict[str, list[str]], strong: bool) -> dict[str, int]:
    """The level each group reaches from the cue kinds of one sentence (0 when none)."""
    has = k.__contains__
    levels = dict.fromkeys(GROUPS, 0)
    if has("course_topic") and (has("course") or has("competition")):
        levels["FUTURE_OF_WORK"] = 1
    if not strong:
        return levels

    def climb(basic: bool, intermediate: bool) -> int:
        if not basic:
            return 0
        if not intermediate:
            return 1
        return 3 if has("scope") else 2

    ai = has("ai") or has("method")
    levels["FOUNDATION"] = max(climb(ai, has("method") or has("evaluation")),
                               1 if has("teaching") and has("course_topic") else 0)
    levels["APPLICATION"] = climb(ai, has("integration") and (has("method") or has("evaluation")))
    levels["DATA"] = climb(has("data_work"), has("data_quality") or has("data_advanced"))
    levels["TOOLS"] = climb(has("ai_tool") or has("prompt"), has("ai_tool") and has("integration"))
    levels["CRITICAL_THINKING"] = 1 if has("ai_check") and (ai or has("ai_tool")) else 0
    levels["ETHICS"] = climb(has("ethics") and (ai or has("data_work")), has("ethics_measure"))
    return levels


def _weak_groups(k: dict[str, list[str]]) -> set[str]:
    """Groups a sentence mentions without supporting a level."""
    weak = set()
    if "ai" in k or "method" in k:
        weak |= {"FOUNDATION", "APPLICATION"}
    if "data_work" in k:
        weak.add("DATA")
    if "ai_tool" in k or "prompt" in k:
        weak.add("TOOLS")
    if "ethics" in k:
        weak.add("ETHICS")
    if "course_topic" in k:
        weak.add("FUTURE_OF_WORK")
    return weak


def analyse(record: dict, lexicon: Lexicon) -> dict[str, dict]:
    """Per group: level, confidence, supporting hits and weak hits."""
    text = record.get("text") or ""
    result = {g: {"level": 0, "hits": [], "weak": []} for g in GROUPS}
    for start, end, section in sentences(record):
        found = lexicon.kinds(text[start:end])
        if not found:
            continue
        strong = "action" in found and section not in lexicon.list_sections
        levels = _levels(found, strong)
        for group in GROUPS:
            if levels[group]:
                result[group]["hits"].append(Hit(group, levels[group], start, end, section, found))
            elif group in _weak_groups(found):
                result[group]["weak"].append(Hit(group, 0, start, end, section, found))
    for group, entry in result.items():
        if entry["hits"]:
            level = max(h.level for h in entry["hits"])
            support = sum(h.level == level for h in entry["hits"])
            entry["level"], entry["confidence"] = level, min(0.95, 0.55 + 0.1 * (support - 1))
        else:
            entry["confidence"] = 0.6 if entry["weak"] else 0.9
    return result


def predict(records: list[dict], lexicon: Lexicon) -> tuple[np.ndarray, np.ndarray]:
    """Levels and confidences, shape (documents, 7)."""
    levels = np.zeros((len(records), len(GROUPS)), dtype=int)
    confidence = np.zeros((len(records), len(GROUPS)))
    for i, record in enumerate(records):
        for j, (group, entry) in enumerate(analyse(record, lexicon).items()):
            levels[i, j], confidence[i, j] = entry["level"], entry["confidence"]
    return levels, confidence
