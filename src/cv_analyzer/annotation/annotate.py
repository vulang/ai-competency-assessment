"""Run one LLM annotator on one de-identified CV and turn its reply into checked labels.

The output keeps every problem visible instead of guessing: a group the model skipped or levelled
outside 0–3 gets level None, a quote that is not in the text is dropped, and a level 1–3 left
without any located quote is flagged `missing_span` (thesis §2.3: such a label goes to adjudication).
"""
import hashlib
import json
import re

from . import align, guard, prompts
from .llm import AnnotatorProfile, LlmUnavailable, complete

MAX_RATIONALE_CHARS = 500
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


class AnnotationError(Exception):
    """The CV cannot be annotated now; `code` is safe to return and log."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _parse(reply: str) -> list | None:
    try:
        data = json.loads(_FENCE.sub("", reply))
    except ValueError:
        return None
    groups = data.get("groups") if isinstance(data, dict) else None
    return groups if isinstance(groups, list) else None


def _level(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and 0 <= value <= 3 else None


def check(groups: list, framework: dict, text: str, sections: list[dict]) -> list[dict]:
    """One label per framework group, in framework order, with located spans and issues."""
    by_code: dict[str, dict] = {}
    duplicates = set()
    for item in groups:
        if isinstance(item, dict) and isinstance(item.get("group"), str):
            code = item["group"].strip().upper()
            if code in by_code:
                duplicates.add(code)
            else:
                by_code[code] = item
    labels = []
    for group in framework["groups"]:
        code = group["code"]
        indicators = {i["code"] for i in group["indicators"]}
        item = by_code.get(code)
        issues = ["duplicate_group"] if code in duplicates else []
        if item is None:
            labels.append({"group": code, "level": None, "spans": [], "rationale": "", "issues": ["missing_group"]})
            continue
        level = _level(item.get("level"))
        if level is None:
            issues.append("invalid_level")
        spans, seen = [], set()
        evidence = item.get("evidence") if isinstance(item.get("evidence"), list) else []
        for entry in evidence if level else []:
            if not isinstance(entry, dict) or not isinstance(entry.get("quote"), str):
                continue
            located = align.locate(text, entry["quote"])
            if located is None:
                issues.append("quote_not_found")
                continue
            indicator = entry.get("indicator") if isinstance(entry.get("indicator"), str) else None
            indicator = indicator.strip() if indicator else None
            if indicator not in indicators:
                issues.append("unknown_indicator")
                indicator = None
            if (located, indicator) in seen:
                continue
            seen.add((located, indicator))
            spans.append({"start": located[0], "end": located[1], "section": align.section_label(sections, located[0]),
                          "indicator": indicator})
        if level and not spans:
            issues.append("missing_span")
        rationale = item.get("rationale") if isinstance(item.get("rationale"), str) else ""
        labels.append({"group": code, "level": level, "spans": spans, "rationale": rationale[:MAX_RATIONALE_CHARS],
                       "issues": sorted(set(issues))})
    return labels


def annotate(document: dict, framework: dict, profile: AnnotatorProfile, guideline_version: str,
             complete_fn=complete) -> dict:
    text = document["text"]
    if guard.residual_identifiers(text):
        raise AnnotationError("pii_residue")
    conversation = prompts.messages(profile.prompt_version, guideline_version, framework, text)
    usage: dict = {}
    replies = []
    groups = None
    for attempt in range(2):
        try:
            reply, used = complete_fn(profile, conversation)
        except LlmUnavailable:
            raise AnnotationError("llm_unavailable") from None
        replies.append(reply)
        for key, value in used.items():
            if isinstance(value, int):
                usage[key] = usage.get(key, 0) + value
        groups = _parse(reply)
        if groups is not None:
            break
        conversation = conversation + [{"role": "assistant", "content": reply},
                                       prompts.repair_message("not a JSON object with a groups list")]
    if groups is None:
        raise AnnotationError("llm_invalid_output")
    labels = check(groups, framework, text, document.get("sections") or [])
    return {
        **profile.public(),
        "guideline_version": guideline_version,
        "framework_version": framework["version"],
        "labels": labels,
        "attempts": len(replies),
        "usage": usage,
        # The reply is not returned (it repeats CV text); its hash ties the record to a logged run.
        "reply_sha256": hashlib.sha256(replies[-1].encode()).hexdigest(),
    }
