"""Label quality for thesis Table 3.2 (§2.4.2, §2.13, §3.2) from the annotation export.

Agreement is measured between the two LLM annotators (A and B) on source-A CVs, before adjudication:
QWK per group, Krippendorff's alpha (ordinal) over all document × group units, agreement on the
decision "level 0 vs evidence", the share of groups that needed adjudication, and token-level F1
between the two annotators' spans. Because both annotators are LLMs, this is model–model agreement,
not the human inter-annotator agreement the thesis originally planned; report it as such.

The label distribution (7 × 4), level-0 rate and spans per label use the gold labels of complete CVs.
Confidence intervals come from a document-level bootstrap.

Usage: python -m cv_analyzer.research.iaa EXPORT.jsonl [--sources A] [--out DIR] [--bootstrap 1000]
"""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

import numpy as np

from .dataset import ANNOTATORS, GROUP_NAMES_VI, GROUPS, LEVEL_NAMES, annotation, gold_levels, is_complete, \
    labels_by_group, load

CATEGORIES = 4
_TOKEN = re.compile(r"\S+")


def quadratic_kappa(a: list[int], b: list[int]) -> float | None:
    if not a:
        return None
    observed = np.zeros((CATEGORIES, CATEGORIES))
    for x, y in zip(a, b):
        observed[x, y] += 1
    weights = np.array([[(i - j) ** 2 for j in range(CATEGORIES)] for i in range(CATEGORIES)]) / (CATEGORIES - 1) ** 2
    expected = np.outer(observed.sum(1), observed.sum(0)) / observed.sum()
    denominator = (weights * expected).sum()
    if denominator == 0:
        return 1.0 if (weights * observed).sum() == 0 else 0.0
    return float(1 - (weights * observed).sum() / denominator)


def cohen_kappa(a: list, b: list) -> float | None:
    if not a:
        return None
    categories = sorted(set(a) | set(b))
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    expected = sum((a.count(c) / n) * (b.count(c) / n) for c in categories)
    return 1.0 if expected == 1 else float((observed - expected) / (1 - expected))


def krippendorff_alpha_ordinal(units: list[tuple[int, ...]]) -> float | None:
    """Alpha with the ordinal metric; units are tuples of the values given by the coders."""
    coincidence = np.zeros((CATEGORIES, CATEGORIES))
    for values in units:
        m = len(values)
        if m < 2:
            continue
        for i, x in enumerate(values):
            for j, y in enumerate(values):
                if i != j:
                    coincidence[x, y] += 1 / (m - 1)
    totals = coincidence.sum(1)
    n = totals.sum()
    if n <= 1:
        return None
    delta = np.zeros((CATEGORIES, CATEGORIES))
    for c in range(CATEGORIES):
        for k in range(CATEGORIES):
            low, high = min(c, k), max(c, k)
            delta[c, k] = (totals[low:high + 1].sum() - (totals[c] + totals[k]) / 2) ** 2
    disagreement = (coincidence * delta).sum()
    expected = (np.outer(totals, totals) * delta).sum()
    if expected == 0:
        return 1.0
    return float(1 - (n - 1) * disagreement / expected)


def needs_adjudication(a: dict | None, b: dict | None) -> str | None:
    """The API's rule (CvAnnotationRules.Resolve) applied to the raw labels."""
    if a is None or b is None:
        return "missing_annotation"
    la, lb = a.get("level"), b.get("level")
    if la is None or lb is None:
        return "invalid_label"
    if "missing_span" in (a.get("issues") or []) or "missing_span" in (b.get("issues") or []):
        return "missing_span"
    if (la == 0) != (lb == 0):
        return "evidence_disagreement"
    if abs(la - lb) >= 2:
        return "level_gap"
    return None


def _tokens(text: str, spans: list[dict]) -> set[int]:
    covered = set()
    for index, match in enumerate(_TOKEN.finditer(text)):
        if any(match.start() < s["end"] and match.end() > s["start"] for s in spans):
            covered.add(index)
    return covered


def pairs(records: list[dict]) -> list[dict]:
    """One row per document × group with both annotators' labels."""
    rows = []
    for record in records:
        a = labels_by_group(annotation(record, ANNOTATORS[0]))
        b = labels_by_group(annotation(record, ANNOTATORS[1]))
        if not a or not b:
            continue
        for group in GROUPS:
            rows.append({"doc": record["id"], "group": group, "a": a.get(group), "b": b.get(group),
                         "text": record.get("text") or ""})
    return rows


def agreement(rows: list[dict]) -> dict:
    valid = [r for r in rows if r["a"] and r["b"] and r["a"]["level"] is not None and r["b"]["level"] is not None]
    by_group = {}
    for group in GROUPS:
        subset = [r for r in valid if r["group"] == group]
        by_group[group] = {
            "units": len(subset),
            "qwk": quadratic_kappa([r["a"]["level"] for r in subset], [r["b"]["level"] for r in subset]),
            "exact": round(sum(r["a"]["level"] == r["b"]["level"] for r in subset) / len(subset), 4) if subset else None,
        }
    zero_a = [r["a"]["level"] == 0 for r in valid]
    zero_b = [r["b"]["level"] == 0 for r in valid]
    flagged = Counter(needs_adjudication(r["a"], r["b"]) for r in rows)
    overlap = inter = 0
    for r in valid:
        if r["a"]["level"] > 0 and r["b"]["level"] > 0:
            ta, tb = _tokens(r["text"], r["a"]["spans"]), _tokens(r["text"], r["b"]["spans"])
            inter += len(ta & tb)
            overlap += len(ta) + len(tb)
    documents = {r["doc"] for r in rows}
    docs_flagged = {r["doc"] for r in rows if needs_adjudication(r["a"], r["b"])}
    return {
        "documents": len(documents),
        "units": len(rows),
        "valid_units": len(valid),
        "by_group": by_group,
        "alpha_ordinal": krippendorff_alpha_ordinal([(r["a"]["level"], r["b"]["level"]) for r in valid]),
        "zero_decision": {
            "agreement": round(sum(x == y for x, y in zip(zero_a, zero_b)) / len(valid), 4) if valid else None,
            "kappa": cohen_kappa(zero_a, zero_b),
        },
        "adjudication": {
            "group_rate": round(sum(v for k, v in flagged.items() if k) / len(rows), 4) if rows else None,
            "document_rate": round(len(docs_flagged) / len(documents), 4) if documents else None,
            "reasons": {k: v for k, v in sorted(flagged.items(), key=lambda kv: str(kv[0])) if k},
        },
        "span_token_f1": round(2 * inter / overlap, 4) if overlap else None,
    }


def bootstrap(rows: list[dict], iterations: int, seed: int) -> dict:
    """95% percentile intervals for per-group QWK and alpha, resampling documents."""
    if iterations <= 0 or not rows:
        return {}
    by_doc: dict[str, list[dict]] = {}
    for row in rows:
        by_doc.setdefault(row["doc"], []).append(row)
    docs = sorted(by_doc)
    rng = random.Random(seed)
    samples: dict[str, list[float]] = {}
    for _ in range(iterations):
        sample = [row for doc in rng.choices(docs, k=len(docs)) for row in by_doc[doc]]
        valid = [r for r in sample if r["a"] and r["b"] and r["a"]["level"] is not None and r["b"]["level"] is not None]
        for group in GROUPS:
            subset = [r for r in valid if r["group"] == group]
            value = quadratic_kappa([r["a"]["level"] for r in subset], [r["b"]["level"] for r in subset])
            if value is not None:
                samples.setdefault(f"qwk.{group}", []).append(value)
        value = krippendorff_alpha_ordinal([(r["a"]["level"], r["b"]["level"]) for r in valid])
        if value is not None:
            samples.setdefault("alpha_ordinal", []).append(value)
    return {k: [round(float(np.percentile(v, 2.5)), 4), round(float(np.percentile(v, 97.5)), 4)]
            for k, v in samples.items()}


def distribution(records: list[dict]) -> dict:
    complete = [r for r in records if is_complete(r)]
    counts = {g: [0] * CATEGORIES for g in GROUPS}
    spans = labels = 0
    for record in complete:
        for group, level in gold_levels(record).items():
            counts[group][level] += 1
            if level > 0:
                labels += 1
                spans += len(record["gold"][group]["spans"])
    cells = len(complete) * len(GROUPS)
    return {"documents": len(complete), "counts": counts,
            "level0_rate": round(sum(c[0] for c in counts.values()) / cells, 4) if cells else None,
            "mean_spans_per_label": round(spans / labels, 3) if labels else None}


def report(records: list[dict], sources: str, iterations: int, seed: int) -> dict:
    selected = [r for r in records if r["source"] in sources]
    excluded = Counter("no_text" if not r.get("text") else r["status"] for r in selected
                       if r["status"] != "Ready" or not r.get("text"))
    usable = [r for r in selected if r["status"] == "Ready" and r.get("text")]
    rows = pairs(usable)
    models = Counter((a["annotator_id"], a["model"], a["prompt_version"]) for r in usable for a in r.get("annotations") or [])
    return {
        "sources": sources,
        "documents": {"total": len(selected), "by_source": dict(Counter(r["source"] for r in selected)),
                      "excluded": dict(excluded), "by_state": dict(Counter(r["state"] for r in usable)),
                      "human_reviewed": sum(bool(r.get("human_reviewed")) for r in usable)},
        "annotators": [{"annotator_id": k[0], "model": k[1], "prompt_version": k[2], "documents": v}
                       for k, v in sorted(models.items())],
        "agreement": agreement(rows),
        "confidence_intervals": bootstrap(rows, iterations, seed),
        "gold": distribution(usable),
    }


def _fmt(value) -> str:
    return "—" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)


def table_3_2(result: dict) -> str:
    """Markdown in the layout of thesis Table 3.2, followed by the overall figures."""
    counts, by_group = result["gold"]["counts"], result["agreement"]["by_group"]
    ci = result["confidence_intervals"]
    lines = ["| Chỉ số | " + " | ".join(GROUP_NAMES_VI[g] for g in GROUPS) + " |",
             "|---|" + "---|" * len(GROUPS)]
    for level, name in enumerate(LEVEL_NAMES):
        label = "Số CV mức 0" if level == 0 else name
        lines.append(f"| {label} | " + " | ".join(str(counts[g][level]) for g in GROUPS) + " |")
    lines.append("| QWK (A–B) | " + " | ".join(_fmt(by_group[g]["qwk"]) for g in GROUPS) + " |")
    if ci:
        lines.append("| QWK 95% CI | " + " | ".join(
            "—" if f"qwk.{g}" not in ci else f"{ci[f'qwk.{g}'][0]:.2f}–{ci[f'qwk.{g}'][1]:.2f}" for g in GROUPS) + " |")
    agreement_ = result["agreement"]
    alpha_ci = ci.get("alpha_ordinal")
    lines += ["", f"- CV: {result['gold']['documents']} complete of {result['documents']['total']} "
              f"(sources {result['sources']}; excluded: {result['documents']['excluded'] or 'none'})",
              f"- Krippendorff α (ordinal, A–B): {_fmt(agreement_['alpha_ordinal'])}"
              + (f" (95% CI {alpha_ci[0]:.2f}–{alpha_ci[1]:.2f})" if alpha_ci else ""),
              f"- Level 0 vs evidence: agreement {_fmt(agreement_['zero_decision']['agreement'])}, "
              f"κ {_fmt(agreement_['zero_decision']['kappa'])}",
              f"- Adjudication: {_fmt(agreement_['adjudication']['group_rate'])} of groups, "
              f"{_fmt(agreement_['adjudication']['document_rate'])} of CVs; reasons {agreement_['adjudication']['reasons']}",
              f"- Span token F1 (A–B, both levels ≥ 1): {_fmt(agreement_['span_token_f1'])}",
              f"- Gold level-0 rate: {_fmt(result['gold']['level0_rate'])}; "
              f"spans per non-zero label: {_fmt(result['gold']['mean_spans_per_label'])}",
              "- Annotators: " + "; ".join(f"{a['annotator_id']} = {a['model']} / {a['prompt_version']}"
                                           for a in result["annotators"]),
              "- Agreement is between two LLM annotators before adjudication, not between people."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("export", type=Path)
    parser.add_argument("--sources", default="A", help="sources to include, e.g. A or ABD (default A)")
    parser.add_argument("--out", type=Path, help="directory for iaa.json and table-3-2.md")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    result = report(load(args.export), args.sources.upper(), args.bootstrap, args.seed)
    table = table_3_2(result)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "iaa.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "table-3-2.md").write_text(table, encoding="utf-8")
    print(table)


if __name__ == "__main__":
    main()
