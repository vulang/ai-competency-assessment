"""Evaluate preprocessing on a labelled CV corpus: PII recall, kept terms, sections, quality flags.

The corpus is a directory of PDF/DOCX files plus gold.jsonl, one JSON object per file:

    {"file": "cv-001.pdf",
     "sections": ["SUMMARY", "EXPERIENCE", ...],          # optional, reading order, HEADER omitted
     "pii": [{"type": "NAME", "value": "Nguyễn Văn An",
              "probes": ["Nguyễn Văn An", "An Nguyen"]}],  # strings that must not survive
     "keep": ["PyTorch", "Trường Đại học Tôn Đức Thắng"]} # optional, strings that must survive

An entity counts as removed when none of its probes occurs in the de-identified text. Probes are
compared without diacritics or case; number-like probes (phones, IDs, dates) are compared on
their last nine digits so a leak in another format is still found. Precision counts replaced
values that overlap some gold value or probe; it is meaningful only when the gold file lists all
PII in the CV.

A must-keep term that is missing counts against keep_rate only when a replaced value overlaps it,
i.e. it was redacted; one missing for another reason (an OCR misreading such as "Power Bl") is
listed under keep_misread instead.

Real CVs and their gold files hold PII: keep them outside the repository (data/cv-private/ is
git-ignored) and never commit the report's leak list for them.

Usage: python -m cv_analyzer.research.evaluate CORPUS [--url http://localhost:8002] [--min-recall 0.98]
"""
import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from ..preprocessing import preprocess_bytes
from ..preprocessing.normalize import fold

GATED_TYPES = ("EMAIL", "PHONE", "NAME")
_NUMBERISH = re.compile(r"^[\d\s.+()/\-]+$")
_DIGIT_RUN = re.compile(r"\+?\d[\d\s.()/\-]*\d")


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", fold(text)).strip()


def leaked(probe: str, folded_output: str, digit_runs: list[str]) -> bool:
    if _NUMBERISH.match(probe):
        digits = re.sub(r"\D", "", probe)
        if len(digits) >= 6:
            tail = digits[-9:]
            return any(tail in run for run in digit_runs)
    return _squash(probe) in folded_output


def _lcs(a: list[str], b: list[str]) -> int:
    table = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            table[i + 1][j + 1] = table[i][j] + 1 if x == y else max(table[i][j + 1], table[i + 1][j])
    return table[-1][-1]


def _run_local(path: Path) -> dict:
    result = preprocess_bytes(path.read_bytes())
    return {"document": result.document(), "vault": result.vault()}


def _run_remote(url: str, path: Path) -> dict:
    import httpx
    with path.open("rb") as handle:
        response = httpx.post(f"{url.rstrip('/')}/preprocess", files={"file": (path.name, handle)}, timeout=300)
    response.raise_for_status()
    return response.json()


def evaluate(corpus: Path, url: str | None = None) -> dict:
    gold = [json.loads(line) for line in (corpus / "gold.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    totals, removed = Counter(), Counter()
    replaced, matched, over_redacted = Counter(), Counter(), []
    leaks, documents = [], []
    keep_total = keep_found = 0
    keep_redacted, keep_misread = [], []
    section_exact, section_lcs, section_docs = 0, 0.0, 0
    flags, blocked, ocr_docs = Counter(), 0, 0
    for entry in gold:
        path = corpus / entry["file"]
        started = time.perf_counter()
        output = _run_remote(url, path) if url else _run_local(path)
        elapsed = time.perf_counter() - started
        document = output["document"]
        text = document["text"]
        folded = _squash(text)
        runs = [re.sub(r"\D", "", r) for r in _DIGIT_RUN.findall(text)]
        for entity in entry.get("pii", []):
            kind = entity["type"]
            totals[kind] += 1
            hits = [p for p in entity.get("probes") or [entity["value"]] if leaked(p, folded, runs)]
            if hits:
                leaks.append({"file": entry["file"], "type": kind, "probes": hits})
            else:
                removed[kind] += 1
        gold_strings = [_squash(p) for e in entry.get("pii", []) for p in [e["value"], *e.get("probes", [])]]
        for entity in output["vault"]["entities"]:
            replaced[entity["type"]] += 1
            value = _squash(entity["value"])
            if any(value in g or g in value for g in gold_strings if g):
                matched[entity["type"]] += 1
            else:
                over_redacted.append({"file": entry["file"], "type": entity["type"], "detector": entity["detector"]})
        values = [_squash(e["value"]) for e in output["vault"]["entities"]]
        for term in entry.get("keep", []):
            keep_total += 1
            squashed = _squash(term)
            if squashed in folded:
                keep_found += 1
            elif any(v and (v in squashed or squashed in v or set(v.split()) & set(squashed.split()))
                     for v in values):
                keep_redacted.append({"file": entry["file"], "term": term})
            else:
                keep_found += 1
                keep_misread.append({"file": entry["file"], "term": term})
        predicted = [s["label"] for s in document["sections"] if s["label"] != "HEADER"]
        if entry.get("sections") is not None:
            section_docs += 1
            section_exact += predicted == entry["sections"]
            section_lcs += _lcs(predicted, entry["sections"]) / max(1, len(entry["sections"]))
        quality = document["quality"]
        flags.update(quality["flags"])
        blocked += not quality["auto_inference_allowed"]
        ocr_docs += bool(document["extraction"].get("ocr_pages"))
        documents.append({"file": entry["file"], "seconds": round(elapsed, 3), "flags": quality["flags"],
                          "sections": predicted, "pii_counts": document["pii_counts"]})
    by_type = {k: {"total": totals[k], "removed": removed[k], "recall": round(removed[k] / totals[k], 4)}
               for k in sorted(totals)}
    total = sum(totals.values())
    gated = sum(removed[k] for k in GATED_TYPES), sum(totals[k] for k in GATED_TYPES)
    by_format = defaultdict(int)
    for entry in gold:
        by_format[entry.get("format", Path(entry["file"]).suffix.lstrip("."))] += 1
    return {
        "documents": len(gold),
        "formats": dict(sorted(by_format.items())),
        "pii": {
            "by_type": by_type,
            "overall_recall": round(sum(removed.values()) / total, 4) if total else None,
            "gated_types": list(GATED_TYPES),
            "gated_recall": round(gated[0] / gated[1], 4) if gated[1] else None,
            "precision_by_type": {k: round(matched[k] / replaced[k], 4) for k in sorted(replaced)},
            "replacements": sum(replaced.values()),
            "unmatched_replacements": len(over_redacted),
        },
        "keep_rate": round(keep_found / keep_total, 4) if keep_total else None,
        "keep_redacted": keep_redacted,
        "keep_misread": keep_misread,
        "sections": {"documents": section_docs,
                     "exact_sequence": round(section_exact / section_docs, 4) if section_docs else None,
                     "mean_lcs_recall": round(section_lcs / section_docs, 4) if section_docs else None},
        "quality": {"flags": dict(sorted(flags.items())), "auto_inference_refused": blocked, "ocr_documents": ocr_docs},
        "leaks": leaks,
        "unmatched": over_redacted,
        "per_document": documents,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--url", help="cv-analyzer base URL; default runs the pipeline in-process")
    parser.add_argument("--min-recall", type=float, default=None,
                        help="fail when recall for any of EMAIL/PHONE/NAME is below this value")
    parser.add_argument("--report", type=Path, help="write the full JSON report here")
    args = parser.parse_args()
    report = evaluate(args.corpus, args.url)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k not in ("per_document", "leaks", "unmatched")}
    summary["leak_count"] = len(report["leaks"])
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.min_recall is not None:
        failing = [k for k in GATED_TYPES if k in report["pii"]["by_type"]
                   and report["pii"]["by_type"][k]["recall"] < args.min_recall]
        if failing:
            print(f"PII recall below {args.min_recall} for: {', '.join(failing)}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
