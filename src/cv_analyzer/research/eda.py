"""Exploratory analysis of the CV corpus for thesis §3.3, with shortcut warnings.

Reports length in tokens, how often each section occurs, the bilingual share, AI-tool frequencies
from the versioned dictionary, vocabulary overlap between the levels of each group, and shortcut
candidates: words found in at least --min-df labelled CVs, nearly all of which (--purity) have the
same gold level for a group. A model can score well on such words without learning the competency.

With a snapshot manifest, test CVs are left out unless --include-test is given, so the analysis
does not look at the locked test set.

Usage: python -m cv_analyzer.research.eda EXPORT.jsonl [--manifest DIR/manifest.json] [--out DIR]
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

import numpy as np
import yaml

from .dataset import GROUP_NAMES_VI, GROUPS, gold_levels, is_complete, load

DICTIONARY = Path(__file__).resolve().parents[3] / "data" / "dictionary" / "ai_tools_v1.yaml"
_WORD = re.compile(r"[^\W\d_][\w.+#-]*", re.UNICODE)
_PLACEHOLDER = re.compile(r"\[[A-Z_]+\]")


def words(text: str) -> list[str]:
    return [w.lower().rstrip(".-") for w in _WORD.findall(_PLACEHOLDER.sub(" ", text))]


def tool_patterns(path: Path = DICTIONARY) -> dict[str, re.Pattern]:
    dictionary = yaml.safe_load(path.read_text(encoding="utf-8"))
    patterns = {}
    for entry in dictionary.get("tools", []):
        names = [entry["canonical"], *entry.get("aliases", [])]
        alternatives = "|".join(re.escape(n) for n in sorted(set(names), key=len, reverse=True))
        patterns[entry["canonical"]] = re.compile(rf"(?<![\w.])(?:{alternatives})(?![\w])", re.IGNORECASE)
    return patterns


def _quantiles(values: list[int]) -> dict:
    if not values:
        return {}
    return {"n": len(values), "mean": round(mean(values), 1), "median": median(values),
            "p10": float(np.percentile(values, 10)), "p90": float(np.percentile(values, 90))}


def analyse(records: list[dict], min_df: int = 5, purity: float = 0.9) -> dict:
    usable = [r for r in records if r.get("text") and r.get("status") == "Ready"]
    by_source = defaultdict(list)
    for record in usable:
        by_source[record["source"]].append(record)
    sections = {source: dict(Counter(label for r in docs for label in {s["label"] for s in r.get("sections") or []}))
                for source, docs in by_source.items()}
    patterns = tool_patterns()
    tools = {source: dict(Counter(name for r in docs for name, p in patterns.items() if p.search(r["text"])).most_common())
             for source, docs in by_source.items()}
    labelled = [r for r in usable if r["source"] != "C" and is_complete(r)]
    overlap, shortcuts = {}, {}
    vocab = [set(words(r["text"])) for r in labelled]
    for group in GROUPS:
        levels = [gold_levels(r)[group] for r in labelled]
        by_level = defaultdict(set)
        df = Counter()
        per_level_df = defaultdict(Counter)
        for level, terms in zip(levels, vocab):
            by_level[level] |= terms
            df.update(terms)
            per_level_df[level].update(terms)
        overlap[group] = {f"{x}-{y}": round(len(by_level[x] & by_level[y]) / len(by_level[x] | by_level[y]), 3)
                          for x in range(4) for y in range(x + 1, 4) if by_level[x] | by_level[y]}
        base = Counter(levels)
        flagged = []
        for term, count in df.items():
            if count < min_df:
                continue
            level, hits = max(((lv, per_level_df[lv][term]) for lv in range(4)), key=lambda kv: kv[1])
            share = hits / count
            # A word is only suspicious when it is purer than the level's own base rate.
            if share >= purity and share > base[level] / len(levels) + 0.1:
                flagged.append({"term": term, "level": level, "documents": count, "purity": round(share, 3)})
        shortcuts[group] = sorted(flagged, key=lambda f: (-f["documents"], f["term"]))[:15]
    return {
        "documents": {source: len(docs) for source, docs in sorted(by_source.items())},
        "labelled_documents": len(labelled),
        "tokens": {source: _quantiles([len(words(r["text"])) for r in docs]) for source, docs in sorted(by_source.items())},
        "section_rate": {source: {k: round(v / len(by_source[source]), 3) for k, v in sorted(counts.items())}
                         for source, counts in sections.items()},
        "bilingual_rate": {source: round(sum(bool((r.get("languages") or {}).get("bilingual")) for r in docs) / len(docs), 3)
                           for source, docs in sorted(by_source.items())},
        "primary_language": {source: dict(Counter((r.get("languages") or {}).get("primary", "und") for r in docs))
                             for source, docs in sorted(by_source.items())},
        "tool_document_frequency": tools,
        "level_vocabulary_jaccard": overlap,
        "shortcut_candidates": shortcuts,
        "parameters": {"min_df": min_df, "purity": purity},
    }


def markdown(result: dict) -> str:
    lines = ["# CV corpus EDA (thesis §3.3)", "", f"Documents by source: {result['documents']}; "
             f"labelled (complete gold): {result['labelled_documents']}", "", "## Length (word tokens)", "",
             "| Source | n | mean | median | p10 | p90 |", "|---|---|---|---|---|---|"]
    for source, q in result["tokens"].items():
        lines.append(f"| {source} | {q.get('n')} | {q.get('mean')} | {q.get('median')} | {q.get('p10')} | {q.get('p90')} |")
    lines += ["", "## Sections present", ""]
    for source, rates in result["section_rate"].items():
        lines.append(f"- {source}: " + ", ".join(f"{k} {v:.0%}" for k, v in rates.items()))
    lines += ["", "## Language", ""]
    for source, rate in result["bilingual_rate"].items():
        lines.append(f"- {source}: bilingual {rate:.0%}; primary {result['primary_language'][source]}")
    lines += ["", "## AI tools (documents mentioning)", ""]
    for source, counts in result["tool_document_frequency"].items():
        lines.append(f"- {source}: " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "none"))
    lines += ["", "## Vocabulary overlap between levels (Jaccard)", ""]
    for group, pairs in result["level_vocabulary_jaccard"].items():
        lines.append(f"- {GROUP_NAMES_VI[group]}: " + (", ".join(f"{k} {v}" for k, v in pairs.items()) or "—"))
    lines += ["", f"## Shortcut candidates (df ≥ {result['parameters']['min_df']}, "
                  f"purity ≥ {result['parameters']['purity']})", ""]
    for group, terms in result["shortcut_candidates"].items():
        lines.append(f"- {GROUP_NAMES_VI[group]}: " + (", ".join(
            f"`{t['term']}` → {t['level']} ({t['documents']} CV, {t['purity']:.0%})" for t in terms) or "none"))
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("export", type=Path)
    parser.add_argument("--manifest", type=Path, help="snapshot manifest; its test CVs are left out")
    parser.add_argument("--include-test", action="store_true")
    parser.add_argument("--min-df", type=int, default=5)
    parser.add_argument("--purity", type=float, default=0.9)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    records = load(args.export)
    if args.manifest and not args.include_test:
        test = {d["id"] for d in json.loads(args.manifest.read_text())["documents"] if d["split"] == "test"}
        records = [r for r in records if r["id"] not in test]
    result = analyse(records, args.min_df, args.purity)
    text = markdown(result)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "eda.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / "eda.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
