"""Reading the annotation export (GET /api/admin/annotation/export) shared by the Phase 4 scripts.

Each line is one document in snake_case JSON: de-identified text and sections, both LLM annotators'
labels, adjudications, and the resolved gold label per group (null while the document is
unannotated). The export holds CV text: keep it in data/cv-private/ (git-ignored), never in the
repository.
"""
import hashlib
import json
from pathlib import Path

GROUPS = ("FOUNDATION", "DATA", "CRITICAL_THINKING", "APPLICATION", "ETHICS", "TOOLS", "FUTURE_OF_WORK")
GROUP_NAMES_VI = {"FOUNDATION": "Nền tảng", "DATA": "Dữ liệu", "CRITICAL_THINKING": "Tư duy phản biện",
                  "APPLICATION": "Ứng dụng AI", "ETHICS": "Đạo đức", "TOOLS": "Công cụ",
                  "FUTURE_OF_WORK": "Tương lai việc làm"}
LEVEL_NAMES = ("Mức 0", "Basic", "Intermediate", "Advanced")
ANNOTATORS = ("llm:A", "llm:B")


def load(path: Path | str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def text_sha256(record: dict) -> str:
    return hashlib.sha256((record.get("text") or "").encode("utf-8")).hexdigest()


def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def annotation(record: dict, annotator_id: str) -> dict | None:
    return next((a for a in record.get("annotations") or [] if a["annotator_id"] == annotator_id), None)


def labels_by_group(annotation_record: dict | None) -> dict[str, dict]:
    return {label["group"]: label for label in (annotation_record or {}).get("labels") or []}


def is_complete(record: dict) -> bool:
    """Every group has a gold level (agreed, lower of adjacent, or adjudicated)."""
    gold = record.get("gold")
    return record.get("state") in ("complete", "needs_review") and bool(gold) and all(
        (gold.get(g) or {}).get("level") is not None for g in GROUPS)


def gold_levels(record: dict) -> dict[str, int]:
    return {g: record["gold"][g]["level"] for g in GROUPS}
