"""Leak-proof train/validation/test splits with a locked test set (thesis §2.4.4).

build  Reads the annotation export and writes a dataset snapshot: manifest.json (IDs, sources,
       splits, text hashes, near-duplicate clusters; no text) and one JSONL file per split.
         - Documents of one pseudonym, of one provenance origin (a public resume and any translation
           of it), and near-duplicates of each other (MinHash on character 5-grams with exact
           Jaccard, and TF-IDF word cosine), form one group and share a split.
         - Only CVs of the evaluation sources (--eval-sources, default A: real CVs) with complete
           gold labels go to validation and test; other labelled sources go to train, C (job
           postings) to pretrain, and synthetic CVs (D) never to evaluation. Without real CVs, use
           --eval-sources A,B so human-written public resumes form the evaluation sets. A group is
           placed by a seeded hash, so a document keeps its split when the export grows.
         - Documents named with --not-in-test (development data, such as the pilot CVs whose
           decisions became the guide's rules and the prompts' examples) never go to test: their
           group goes to validation or train instead. The manifest records them.
         - Once a test lock exists, the test set is exactly the locked documents (minus any later
           withdrawn); new documents never enter it, and B/C/D near-duplicates of evaluation
           documents are excluded.
         - Test documents not yet confirmed by a person are listed in review-request.json, for
           POST /api/admin/annotation/review-requests.
lock   Freezes the test set of a snapshot into test.lock.json; refused while a test CV lacks
       human review. Open the test set once, for the final evaluation.
check  Verifies a manifest without the text, as CI does: evaluation splits hold only the evaluation
       sources recorded in the manifest, no document kept out of test is in it, no pseudonym, origin or
       near-duplicate cluster spans two splits, the test set matches its lock, and every test CV was
       reviewed by a person. Exits 1 on any violation.

Manifests and locks hold no CV text and may be committed (data/cv-dataset/); the split JSONL files
hold text and stay in data/cv-private/.

Usage:
  python -m cv_analyzer.research.splits build EXPORT.jsonl --out DIR [--version cvds-v1] [--eval-sources A,B]
         [--not-in-test IDS.json ...] [--lock LOCK]
  python -m cv_analyzer.research.splits lock DIR
  python -m cv_analyzer.research.splits check DIR/manifest.json [--lock LOCK]
"""
import argparse
import hashlib
import json
import math
import re
import sys
import zlib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .dataset import file_sha256, is_complete, load, text_sha256

EVALUATION = ("val", "test")
DEFAULT_EVAL_SOURCES = ("A",)
_TOKEN_PLACEHOLDER = re.compile(r"\[[A-Z_]+\]")
_WORD = re.compile(r"\w+", re.UNICODE)
_PRIME = (1 << 31) - 1
SHINGLE = 5
PERMUTATIONS = 64
BANDS = 16


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", _TOKEN_PLACEHOLDER.sub(" ", text.lower())).strip()


def _shingles(text: str) -> np.ndarray:
    grams = {text[i:i + SHINGLE] for i in range(max(1, len(text) - SHINGLE + 1))}
    return np.array(sorted(zlib.crc32(g.encode()) & 0x7FFFFFFF for g in grams), dtype=np.int64)


def near_duplicates(texts: dict[str, str], jaccard: float, cosine: float, seed: int = 7) -> list[tuple[str, str, str]]:
    """Pairs (id, id, reason) whose character 5-gram Jaccard or TF-IDF word cosine reaches the threshold."""
    ids = sorted(texts)
    normalized = {i: _normalize(texts[i]) for i in ids}
    shingles = {i: _shingles(normalized[i]) for i in ids}
    rng = np.random.default_rng(seed)
    a = rng.integers(1, _PRIME, PERMUTATIONS, dtype=np.int64)
    b = rng.integers(0, _PRIME, PERMUTATIONS, dtype=np.int64)
    rows = PERMUTATIONS // BANDS
    buckets: dict[tuple, list[str]] = defaultdict(list)
    for i in ids:
        signature = ((a[:, None] * shingles[i][None, :] + b[:, None]) % _PRIME).min(axis=1)
        for band in range(BANDS):
            buckets[(band, *signature[band * rows:(band + 1) * rows].tolist())].append(i)
    found: dict[tuple[str, str], str] = {}
    sets = {i: set(shingles[i].tolist()) for i in ids}
    for members in buckets.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                pair = tuple(sorted((members[x], members[y])))
                if pair in found:
                    continue
                union = len(sets[pair[0]] | sets[pair[1]])
                if union and len(sets[pair[0]] & sets[pair[1]]) / union >= jaccard:
                    found[pair] = "jaccard"
    # TF-IDF cosine on words catches reworded copies with shuffled sections.
    vocabulary: dict[str, int] = {}
    counts = []
    for i in ids:
        words = Counter(_WORD.findall(normalized[i]))
        counts.append({vocabulary.setdefault(w, len(vocabulary)): c for w, c in words.items()})
    if ids and vocabulary:
        df = np.zeros(len(vocabulary))
        for row in counts:
            df[list(row)] += 1
        idf = np.log((1 + len(ids)) / (1 + df)) + 1
        matrix = np.zeros((len(ids), len(vocabulary)), dtype=np.float32)
        for r, row in enumerate(counts):
            for column, count in row.items():
                matrix[r, column] = (1 + math.log(count)) * idf[column]
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)
        similarity = matrix @ matrix.T
        for x, y in zip(*np.where(np.triu(similarity, 1) >= cosine)):
            found.setdefault((ids[x], ids[y]), "cosine")
    return [(x, y, reason) for (x, y), reason in sorted(found.items())]


class _Groups:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, x: str, y: str) -> None:
        rx, ry = self.find(x), self.find(y)
        if rx != ry:
            self.parent[max(rx, ry)] = min(rx, ry)


def _unit(seed: int, key: str) -> float:
    digest = hashlib.sha256(f"{seed}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2 ** 64


def origin(record: dict) -> str | None:
    """The provenance origin of an imported document (e.g. djinni:<id>), shared by a resume and its translation."""
    provenance = record.get("provenance")
    if isinstance(provenance, str):
        try:
            provenance = json.loads(provenance)
        except ValueError:
            return None
    value = provenance.get("origin") if isinstance(provenance, dict) else None
    return value if isinstance(value, str) and value else None


def evaluable(document: dict, eval_sources) -> bool:
    return document["source"] in eval_sources and not document.get("is_synthetic")


def lock_digest(entries: list[tuple[str, str]]) -> str:
    """Hash of the sorted (id, text hash) pairs of the test set."""
    return hashlib.sha256("\n".join(f"{i}:{h}" for i, h in sorted(entries)).encode()).hexdigest()


def read_ids(path: Path) -> list[str]:
    """Document IDs from a JSON file: a list of IDs, {"documentIds": [...]} or {"documents": [{"document_id": ...}]}."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("documentIds") or [d["document_id"] for d in data.get("documents", [])]
    if not data or not all(isinstance(i, str) and i for i in data):
        raise ValueError(f"{path}: no document IDs")
    return data


def build(records: list[dict], version: str, seed: int = 7, test_ratio: float = 0.2, val_ratio: float = 0.1,
          jaccard: float = 0.8, cosine: float = 0.9, lock: dict | None = None,
          eval_sources=DEFAULT_EVAL_SOURCES, not_in_test=()) -> tuple[dict, dict[str, list[dict]]]:
    eval_sources = sorted(set(eval_sources))
    not_in_test = set(not_in_test)
    if "C" in eval_sources or "D" in eval_sources:
        raise ValueError("job postings (C) and synthetic CVs (D) cannot be evaluation sources")
    if lock and lock.get("eval_sources") and sorted(lock["eval_sources"]) != eval_sources:
        raise ValueError(f"the lock was made with evaluation sources {lock['eval_sources']}")
    locked = set(lock["test_ids"]) if lock else set()
    if locked & not_in_test:
        raise ValueError(f"the lock holds {len(locked & not_in_test)} documents that must stay out of test")
    texts = {r["id"]: r["text"] for r in records if r.get("text")}
    duplicates = near_duplicates(texts, jaccard, cosine, seed)
    groups = _Groups()
    by_id = {r["id"]: r for r in records}
    for record in records:
        groups.union(record["id"], "pseudo:" + record["pseudo_id"])
        if origin(record):
            groups.union(record["id"], "origin:" + origin(record))
    for x, y, _ in duplicates:
        groups.union(x, y)
    members: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        members[groups.find(record["id"])].append(record)

    documents, excluded, splits = [], [], defaultdict(list)
    for root, group in sorted(members.items()):
        ids = {r["id"] for r in group}
        if locked & ids:
            split = "test"
        elif not any(evaluable(r, eval_sources) for r in group):
            split = "train"
        else:
            u = _unit(seed, root)
            if u < test_ratio and not lock and not not_in_test & ids:
                split = "test"
            elif u < test_ratio:  # test is locked or barred: what would have been test is spread over val/train
                split = "val" if _unit(seed + 1, root) < val_ratio / (1 - test_ratio) else "train"
            else:
                split = "val" if u < test_ratio + val_ratio else "train"
        for record in sorted(group, key=lambda r: r["id"]):
            reason = None
            if not record.get("text") or record.get("status") != "Ready":
                reason = "not_ready"
            elif record["source"] == "C":
                target = "pretrain" if split == "train" else None
                reason = None if target else "near_duplicate_of_evaluation"
            elif split in EVALUATION and not evaluable(record, eval_sources):
                reason = "near_duplicate_of_evaluation"
            elif split == "test" and lock and record["id"] not in locked:
                reason = "near_duplicate_of_locked_test"
            elif not is_complete(record):
                reason = record.get("state") or "unannotated"
            if reason:
                excluded.append({"id": record["id"], "source": record["source"], "reason": reason})
                continue
            target = "pretrain" if record["source"] == "C" else split
            documents.append({"id": record["id"], "pseudo_id": record["pseudo_id"], "origin": origin(record), "group": root,
                              "source": record["source"], "is_synthetic": bool(record.get("is_synthetic")),
                              "split": target, "text_sha256": text_sha256(record),
                              "human_reviewed": bool(record.get("human_reviewed")),
                              "preprocessing_version": record.get("preprocessing_version")})
            splits[target].append(record)
    withdrawn = sorted(locked - set(by_id))
    clusters = defaultdict(set)
    for x, y, _ in duplicates:
        root = groups.find(x)
        clusters[root] |= {x, y}
    manifest = {
        "dataset_version": version,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "framework_versions": sorted({r.get("framework_version") for r in records if r.get("framework_version")}),
        "guideline_versions": sorted({r.get("guideline_version") for r in records if r.get("guideline_version")}),
        "preprocessing_versions": sorted({r.get("preprocessing_version") for r in records if r.get("preprocessing_version")}),
        "policy": {"eval_sources": eval_sources, **({"not_in_test": sorted(not_in_test)} if not_in_test else {})},
        "parameters": {"seed": seed, "test_ratio": test_ratio, "val_ratio": val_ratio, "jaccard": jaccard,
                       "cosine": cosine, "shingle": SHINGLE, "permutations": PERMUTATIONS, "bands": BANDS},
        "lock": {"test_sha256": lock["test_sha256"], "withdrawn": withdrawn} if lock else None,
        "counts": {split: dict(Counter(d["source"] for d in documents if d["split"] == split))
                   for split in ("train", "val", "test", "pretrain")},
        "near_duplicate_pairs": [{"a": x, "b": y, "method": reason} for x, y, reason in duplicates],
        "near_duplicate_clusters": sorted(sorted(c) for c in clusters.values()),
        "documents": documents,
        "excluded": excluded,
    }
    return manifest, splits


def check(manifest: dict, lock: dict | None = None) -> list[str]:
    problems = []
    documents = manifest["documents"]
    eval_sources = (manifest.get("policy") or {}).get("eval_sources") or list(DEFAULT_EVAL_SOURCES)
    if {"C", "D"} & set(eval_sources):
        problems.append(f"evaluation sources {eval_sources} include C or D")
    if lock and lock.get("eval_sources") and sorted(lock["eval_sources"]) != sorted(eval_sources):
        problems.append(f"evaluation sources {eval_sources} differ from the lock's {lock['eval_sources']}")
    not_in_test = set((manifest.get("policy") or {}).get("not_in_test") or [])
    for d in documents:
        if d["split"] == "test" and d["id"] in not_in_test:
            problems.append(f"{d['id']}: in test, but kept out of it by policy")
        if d["split"] in EVALUATION and not evaluable(d, eval_sources):
            problems.append(f"{d['id']}: source {d['source']} in {d['split']}")
        if d["split"] == "pretrain" and d["source"] != "C":
            problems.append(f"{d['id']}: source {d['source']} in pretrain")
        if d["split"] == "test" and not d["human_reviewed"]:
            problems.append(f"{d['id']}: test CV without human review")
    split_of = {d["id"]: d["split"] for d in documents}
    for key, label in (("pseudo_id", "pseudonym"), ("origin", "origin"), ("group", "group")):
        seen = defaultdict(set)
        for d in documents:
            if d["split"] != "pretrain" and d.get(key):
                seen[d[key]].add(d["split"])
        problems += [f"{label} {k} spans {sorted(v)}" for k, v in seen.items() if len(v) > 1]
    for cluster in manifest.get("near_duplicate_clusters", []):
        placed = {split_of[i] for i in cluster if i in split_of and split_of[i] != "pretrain"}
        if len(placed) > 1:
            problems.append(f"near-duplicate cluster {cluster[0]} spans {sorted(placed)}")
        pretrain = [i for i in cluster if split_of.get(i) == "pretrain"]
        if pretrain and placed & set(EVALUATION):
            problems.append(f"near-duplicate cluster {cluster[0]} has pretrain text of an evaluation CV")
    if lock:
        test = [(d["id"], d["text_sha256"]) for d in documents if d["split"] == "test"]
        withdrawn = set((manifest.get("lock") or {}).get("withdrawn") or [])
        expected = set(lock["test_ids"]) - withdrawn
        if {i for i, _ in test} != expected:
            problems.append("test set differs from the lock")
        if not withdrawn and lock_digest(test) != lock["test_sha256"]:
            problems.append("test text changed since the lock")
        if (manifest.get("lock") or {}).get("test_sha256") != lock["test_sha256"]:
            problems.append("manifest was not built against this lock")
    return problems


def _write(out: Path, manifest: dict, splits: dict[str, list[dict]], lock: dict | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for split, records in splits.items():
        with open(out / f"{split}.jsonl", "w", encoding="utf-8") as handle:
            for record in sorted(records, key=lambda r: r["id"]):
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    manifest["files"] = {f"{split}.jsonl": file_sha256(out / f"{split}.jsonl") for split in sorted(splits)}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    review = sorted(d["id"] for d in manifest["documents"] if d["split"] == "test" and not d["human_reviewed"])
    (out / "review-request.json").write_text(json.dumps({"documentIds": review, "reason": "test_split"}, indent=2),
                                             encoding="utf-8")
    if lock:
        (out / "test.lock.json").write_text(json.dumps(lock, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    b = commands.add_parser("build")
    b.add_argument("export", type=Path)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--version", default="cvds-v1")
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--test-ratio", type=float, default=0.2)
    b.add_argument("--val-ratio", type=float, default=0.1)
    b.add_argument("--jaccard", type=float, default=0.8)
    b.add_argument("--cosine", type=float, default=0.9)
    b.add_argument("--eval-sources", default="A",
                   help="sources allowed in validation and test, e.g. A,B when there are no real CVs (default A)")
    b.add_argument("--not-in-test", type=Path, nargs="+", default=[], metavar="IDS",
                   help="JSON files of document IDs that must stay out of test, such as pilot-20.json")
    b.add_argument("--lock", type=Path, help="an existing test.lock.json; the test set stays exactly as locked")
    lk = commands.add_parser("lock")
    lk.add_argument("snapshot", type=Path)
    c = commands.add_parser("check")
    c.add_argument("manifest", type=Path)
    c.add_argument("--lock", type=Path)
    args = parser.parse_args()

    if args.command == "build":
        lock = json.loads(args.lock.read_text()) if args.lock else None
        sources = [s.strip() for s in args.eval_sources.split(",") if s.strip()]
        try:
            not_in_test = [i for path in args.not_in_test for i in read_ids(path)]
            manifest, splits = build(load(args.export), args.version, args.seed, args.test_ratio, args.val_ratio,
                                     args.jaccard, args.cosine, lock, sources, not_in_test)
        except ValueError as exc:
            sys.exit(str(exc))
        manifest["export_sha256"] = file_sha256(args.export)
        _write(args.out, manifest, splits, lock)
        problems = check(manifest)
        print(json.dumps({"counts": manifest["counts"], "excluded": dict(Counter(e["reason"] for e in manifest["excluded"])),
                          "near_duplicate_pairs": len(manifest["near_duplicate_pairs"]),
                          "test_needing_review": sum(d["split"] == "test" and not d["human_reviewed"]
                                                     for d in manifest["documents"]),
                          "problems": problems}, indent=2))
    elif args.command == "lock":
        manifest = json.loads((args.snapshot / "manifest.json").read_text())
        if manifest.get("lock"):
            sys.exit("This snapshot was built against an existing lock; the test set is already locked.")
        test = [d for d in manifest["documents"] if d["split"] == "test"]
        unreviewed = [d["id"] for d in test if not d["human_reviewed"]]
        if not test or unreviewed:
            sys.exit(f"Cannot lock: {len(unreviewed)} of {len(test)} test CVs lack human review "
                     "(see review-request.json).")
        lock = {"dataset_version": manifest["dataset_version"],
                "locked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "eval_sources": (manifest.get("policy") or {}).get("eval_sources") or list(DEFAULT_EVAL_SOURCES),
                "test_ids": sorted(d["id"] for d in test),
                "test_sha256": lock_digest([(d["id"], d["text_sha256"]) for d in test])}
        manifest["lock"] = {"test_sha256": lock["test_sha256"], "withdrawn": []}
        (args.snapshot / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.snapshot / "test.lock.json").write_text(json.dumps(lock, indent=2), encoding="utf-8")
        print(f"Locked {len(test)} test CVs: {lock['test_sha256']}")
    else:
        manifest = json.loads(args.manifest.read_text())
        lock_path = args.lock or (args.manifest.parent / "test.lock.json")
        lock = json.loads(lock_path.read_text()) if lock_path.exists() else None
        problems = check(manifest, lock)
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"{args.manifest}: {len(manifest['documents'])} documents, "
              f"{'locked' if lock else 'unlocked'} test set, {len(problems)} problems")
        sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
