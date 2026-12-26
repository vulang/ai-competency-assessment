"""Leakage and duplicate checks on a dataset snapshot and the Tier 3 prompt (thesis §2.4.4, Appendix G.3).

Reads the text of every document of the snapshot, the locked test set included, and never its labels: each
record is cut down to its ID, text and provenance as it is read. No model sees the text and no score is
computed on the test set.

1. Splits: `splits.check` on the manifest and its lock, and the split files and every text against the hashes
   the manifest recorded.
2. Near-duplicates: character 5-gram Jaccard and TF-IDF word cosine between every pair of documents, on the
   text as used and on the de-identified English originals of the public resumes (rebuilt from the pinned
   Djinni parquet and checked against each document's `source_sha256`). The originals catch a translated
   copy of a profile kept in English elsewhere, which the text as used cannot. Pairs between test and
   development documents matter for the final comparison; pairs within development cross the folds.
   A third measure counts the long sentences two documents share, to catch one person's profiles posted
   under different roles, which reuse sentences but are otherwise too different for the first two.
3. Prompt examples: each example quoted in the Tier 3 boundary rules is traced to the most similar sentence
   of any original, so a person can see whether it was drawn from a test CV.
4. Few-shot examples of a Tier 3 run: each comes from the training folds of the CV it is shown with.

The run directory holds report.md (IDs and scores, no CV text), matches.json (the matched sentences, which
quote CVs) and config.yaml. Keep it under data/cv-private/.

Usage: python -m cv_analyzer.research.leakage CONFIG.yaml [--out DIR]
"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer

from ..annotation import prompts
from . import baselines, splits
from .dataset import file_sha256, text_sha256
from .eval.data import load_dev
from .eval.folds import folds

KEPT = ("id", "text", "provenance")
SPLITS = ("train", "val", "test")
_QUOTE = re.compile(r'"([^"]+)"')
_SENTENCE = re.compile(r"(?<=[.;!?])\s+|\n+")


def read_texts(splits_dir: Path, manifest: dict) -> dict[str, dict]:
    """ID → {split, text, provenance}; labels are dropped as each line is read."""
    documents = {d["id"]: d for d in manifest["documents"]}
    records = {}
    for split in SPLITS:
        path = splits_dir / f"{split}.jsonl"
        if file_sha256(path) != manifest["files"][f"{split}.jsonl"]:
            raise ValueError(f"{path.name} does not match the manifest hash")
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                record = {key: value for key, value in json.loads(line).items() if key in KEPT}
                entry = documents.get(record["id"])
                if entry is None or entry["split"] != split or text_sha256(record) != entry["text_sha256"]:
                    raise ValueError(f"{record['id']} in {path.name} does not match the manifest")
                records[record["id"]] = {"split": split, **record}
    return records


def originals(records: dict[str, dict], parquet: Path) -> dict[str, str]:
    """The de-identified English source text of each public resume, checked against its source_sha256."""
    from ..preprocessing import preprocess_text
    from .public_resumes import rows_by_id, source_text
    ids = sorted(records)
    rows = rows_by_id(parquet, [records[i]["provenance"]["record_id"] for i in ids])
    result = {}
    for i, row in zip(ids, rows):
        text = preprocess_text(source_text(row)).text
        if hashlib.sha256(text.encode()).hexdigest() != records[i]["provenance"]["source_sha256"]:
            raise ValueError(f"{i}: the original rebuilt from the parquet does not match its source_sha256")
        result[i] = text
    return result


def jaccard_matrix(texts: list[str]) -> np.ndarray:
    """Exact character 5-gram Jaccard between every pair, on the text normalised as in splits.py."""
    vocabulary: dict[int, int] = {}
    rows, columns = [], []
    for r, text in enumerate(texts):
        for shingle in splits._shingles(splits._normalize(text)).tolist():
            rows.append(r)
            columns.append(vocabulary.setdefault(shingle, len(vocabulary)))
    matrix = sparse.csr_matrix((np.ones(len(rows), dtype=np.int32), (rows, columns)),
                               shape=(len(texts), len(vocabulary)))
    matrix.data[:] = 1
    shared = (matrix @ matrix.T).toarray().astype(float)
    sizes = np.diag(shared)
    union = sizes[:, None] + sizes[None, :] - shared
    return np.divide(shared, union, out=np.zeros_like(shared), where=union > 0)


def long_sentences(text: str, min_words: int) -> set[str]:
    """The normalised sentences of at least min_words words."""
    sentences = (splits._normalize(s).strip(" .;-•*") for s in _SENTENCE.split(text))
    return {s for s in sentences if len(s.split()) >= min_words}


def shared_sentences_matrix(texts: list[str], min_words: int) -> np.ndarray:
    """Number of sentences of at least min_words words that two documents share, after normalisation. A
    person who posted several profiles tends to reuse whole sentences even when the rest differs."""
    owners: dict[str, set[int]] = {}
    for r, text in enumerate(texts):
        for sentence in long_sentences(text, min_words):
            owners.setdefault(sentence, set()).add(r)
    shared = np.zeros((len(texts), len(texts)))
    for members in owners.values():
        members = sorted(members)
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                shared[members[x], members[y]] += 1
                shared[members[y], members[x]] += 1
    return shared


def cosine_matrix(texts: list[str]) -> np.ndarray:
    """TF-IDF word cosine with the weighting of splits.near_duplicates."""
    vectorizer = TfidfVectorizer(sublinear_tf=True, token_pattern=r"(?u)\w+", lowercase=False)
    matrix = vectorizer.fit_transform([splits._normalize(t) for t in texts])
    return (matrix @ matrix.T).toarray()


def pairs(ids: list[str], split_of: dict[str, str], measures: dict[str, np.ndarray], review: dict[str, float],
          limit: int) -> dict:
    """Per kind of pair (test × development, within development): the largest values and the pairs to review."""
    development = {"train", "val"}
    upper = np.triu_indices(len(ids), 1)
    kinds = {"test × development": [], "within development": []}
    for x, y in zip(*upper):
        a, b = split_of[ids[x]], split_of[ids[y]]
        if (a == "test") != (b == "test"):
            kinds["test × development"].append((x, y))
        elif a in development and b in development:
            kinds["within development"].append((x, y))
    result = {}
    for kind, members in kinds.items():
        index = tuple(np.array(members).T)
        entry = {"pairs": len(members)}
        for name, matrix in measures.items():
            values = matrix[index]
            order = np.argsort(-values)[:limit]
            entry[name] = {"max": float(values.max()), "p99": float(np.percentile(values, 99)),
                           "over_review": int((values >= review[name]).sum()),
                           "top": [{"a": ids[index[0][k]], "b": ids[index[1][k]], "split_a": split_of[ids[index[0][k]]],
                                    "split_b": split_of[ids[index[1][k]]], "value": float(values[k])} for k in order]}
        result[kind] = entry
    return result


def prompt_quotes(min_words: int) -> list[str]:
    return [q for q in _QUOTE.findall(prompts._BOUNDARY_RULES_V4) if len(q.split()) >= min_words]


def trace(quotes: list[str], texts: dict[str, str], split_of: dict[str, str], candidates: int) -> list[dict]:
    """For each quote, the CVs whose sentences are most similar (character 3–5-gram TF-IDF cosine)."""
    sentences, owner = [], []
    for i in sorted(texts):
        for sentence in _SENTENCE.split(texts[i]):
            if len(sentence.split()) >= 3:
                sentences.append(sentence.strip())
                owner.append(i)
    vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), lowercase=True, sublinear_tf=True)
    matrix = vectorizer.fit_transform(sentences + quotes)
    similarity = (matrix[len(sentences):] @ matrix[:len(sentences)].T).toarray()
    result = []
    for q, quote in enumerate(quotes):
        best: dict[str, tuple[float, int]] = {}
        for s in np.argsort(-similarity[q]):
            if owner[s] not in best:
                best[owner[s]] = (float(similarity[q, s]), int(s))
            if len(best) == candidates:
                break
        result.append({"quote": quote, "matches": [{"id": i, "split": split_of[i], "value": v, "sentence": sentences[s]}
                                                   for i, (v, s) in best.items()]})
    return result


def few_shot(run_dir: Path, dev) -> dict:
    """Whether each few-shot example of a Tier 3 run is a development CV outside the test part of its fold."""
    result = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    config = yaml.safe_load((run_dir / "config.yaml").read_text(encoding="utf-8"))["evaluation"]
    position = {i: k for k, i in enumerate(dev.ids)}
    splits_ = folds(dev.labels, dev.groups, config["folds"], config["seeds"][0])
    problems = []
    for fold, ids in result["few_shot_examples"].items():
        held_out = {dev.ids[k] for k in splits_[int(fold)][1]}
        problems += [f"fold {fold}: {i} is not a development CV" for i in ids if i not in position]
        problems += [f"fold {fold}: {i} is in the test part of its own fold" for i in ids if i in held_out]
    return {"run": run_dir.name, "examples": sorted({i for ids in result["few_shot_examples"].values() for i in ids}),
            "problems": problems}


def _fmt_pairs(result: dict, measures: tuple[str, ...]) -> list[str]:
    lines = ["| Pairs | Count | " + " | ".join(f"{m}: max / 99th pct / ≥ review" for m in measures) + " |",
             "|---|---|" + "---|" * len(measures)]
    for kind, entry in result.items():
        lines.append(f"| {kind} | {entry['pairs']:,} | " + " | ".join(
            f"{entry[m]['max']:.2f} / {entry[m]['p99']:.2f} / {entry[m]['over_review']}" for m in measures) + " |")
    return lines


def report(result: dict, config: dict) -> str:
    review = config["review"]
    lines = ["# Leakage and duplicate checks", "",
             f"{result['dataset']}: {result['documents']} documents ({result['by_split']}). Manifest "
             f"`{result['manifest_sha256'][:12]}`; test lock `{result['lock_sha256'][:12]}`. Text only: no label "
             "was read.", "",
             "## 1. Splits", "",
             f"`splits.check`: {len(result['split_problems'])} problems"
             + (": " + "; ".join(result["split_problems"]) if result["split_problems"] else "") + ". The split files "
             "and every document's text match the manifest hashes; every original rebuilt from the parquet "
             "matches its `source_sha256`.", "",
             "## 2. Near-duplicates", "",
             f"Review thresholds: Jaccard ≥ {review['jaccard']}, cosine ≥ {review['cosine']}, "
             f"{review['shared_sentences']} shared sentence of {config['sentence_words']}+ words (the build used "
             f"{result['build']['jaccard']} and {result['build']['cosine']}).", ""]
    for source in ("as_used", "originals"):
        title = "Text as used" if source == "as_used" else "De-identified English originals"
        measures = ("jaccard", "cosine", "shared_sentences")
        lines += [f"### {title}", "", *_fmt_pairs(result["near_duplicates"][source], measures), ""]
        for kind, entry in result["near_duplicates"][source].items():
            for measure in measures:
                top = entry[measure]["top"][:3]
                listed = "; ".join(f"`{p['a'][:8]}` ({p['split_a']}) – `{p['b'][:8]}` ({p['split_b']}) {p['value']:.2f}"
                                   for p in top if p["value"] > 0)
                lines.append(f"- {kind}, highest {measure}: {listed or 'none'}")
        lines.append("")
    lines += ["## 3. Examples in the Tier 3 prompt", "",
              "The CV with the most similar sentence of its original (character 3–5-gram cosine); the sentences are "
              "in matches.json.", "",
              "| Quote | Best match | Split | Cosine | Second | Split | Cosine |", "|---|---|---|---|---|---|---|"]
    for entry in result["prompt_examples"]:
        first, second = entry["matches"][0], entry["matches"][1]
        quote = entry["quote"] if len(entry["quote"]) <= 70 else entry["quote"][:67] + "…"
        lines.append(f"| {quote} | `{first['id'][:8]}` | {first['split']} | {first['value']:.2f} | "
                     f"`{second['id'][:8]}` | {second['split']} | {second['value']:.2f} |")
    shots = result["few_shot"]
    lines += ["", "## 4. Tier 3 few-shot examples", "",
              f"Run `{shots['run']}`: {len(shots['examples'])} distinct examples, {len(shots['problems'])} problems"
              + (": " + "; ".join(shots["problems"]) if shots["problems"] else "") + "."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)
    run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"

    manifest_path = baselines._path(config["dataset"]["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock_path = baselines._path(config["dataset"]["lock"])
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    records = read_texts(baselines._path(config["dataset"]["splits_dir"]), manifest)
    ids = sorted(records)
    split_of = {i: records[i]["split"] for i in ids}
    source = originals(records, baselines._path(config["originals"]))
    review, limit = config["review"], config["top_pairs"]
    near = {}
    for name, texts in (("as_used", [records[i]["text"] for i in ids]), ("originals", [source[i] for i in ids])):
        near[name] = pairs(ids, split_of, {"jaccard": jaccard_matrix(texts), "cosine": cosine_matrix(texts),
                                           "shared_sentences": shared_sentences_matrix(texts, config["sentence_words"])},
                           review, limit)
    dev = load_dev(manifest_path, baselines._path(config["dataset"]["splits_dir"]))
    result = {"dataset": manifest["dataset_version"], "manifest_sha256": file_sha256(manifest_path),
              "lock_sha256": file_sha256(lock_path), "documents": len(ids),
              "by_split": ", ".join(f"{s} {sum(v == s for v in split_of.values())}" for s in SPLITS),
              "split_problems": splits.check(manifest, lock),
              "build": {k: manifest["parameters"][k] for k in ("jaccard", "cosine")},
              "near_duplicates": near,
              "prompt_examples": trace(prompt_quotes(config["min_quote_words"]), source, split_of, config["candidates"]),
              "few_shot": few_shot(baselines._path(config["tier3_run"]), dev)}

    run_dir = (args.out or baselines._path(config["output"])) / run_name
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    (run_dir / "matches.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    text = report(result, config)
    (run_dir / "report.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
