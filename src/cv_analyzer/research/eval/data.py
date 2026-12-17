"""The development set of a locked dataset snapshot: its train and validation documents.

The committed manifest says which documents belong to which split and holds a hash of each text;
the text comes from the split JSONL files in data/cv-private/. Every text is checked against its
hash, so a run always evaluates exactly the documents the manifest locked.

Under the sample-size gate (thesis §2.14), 150 ≤ N < 400 is reported with repeated stratified
k-fold on the development set; the locked test set is opened once, for the final comparison, and
this module never reads it.
"""
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..dataset import GROUPS, file_sha256, gold_levels, is_complete, load, text_sha256

DEVELOPMENT = ("train", "val")


@dataclass
class DevSet:
    version: str
    manifest_sha256: str
    records: list[dict]
    labels: np.ndarray
    groups: np.ndarray
    splits: np.ndarray

    @property
    def ids(self) -> list[str]:
        return [r["id"] for r in self.records]

    def subset(self, keep: np.ndarray) -> "DevSet":
        return DevSet(self.version, self.manifest_sha256, [self.records[i] for i in keep], self.labels[keep],
                      self.groups[keep], self.splits[keep])


def load_dev(manifest_path: Path, splits_dir: Path) -> DevSet:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    documents = {d["id"]: d for d in manifest["documents"] if d["split"] in DEVELOPMENT}
    records = []
    for split in DEVELOPMENT:
        for record in load(Path(splits_dir) / f"{split}.jsonl"):
            entry = documents.get(record["id"])
            if entry is None or entry["split"] != split:
                raise ValueError(f"{record['id']} in {split}.jsonl is not a {split} document of the manifest")
            if text_sha256(record) != entry["text_sha256"]:
                raise ValueError(f"{record['id']}: text does not match the manifest hash")
            if not is_complete(record):
                raise ValueError(f"{record['id']}: gold labels are incomplete")
            records.append(record)
    missing = set(documents) - {r["id"] for r in records}
    if missing:
        raise ValueError(f"{len(missing)} development documents of the manifest are missing from {splits_dir}")
    records.sort(key=lambda r: r["id"])
    return DevSet(
        version=manifest["dataset_version"],
        manifest_sha256=file_sha256(manifest_path),
        records=records,
        labels=np.array([[gold_levels(r)[g] for g in GROUPS] for r in records], dtype=int),
        groups=np.array([documents[r["id"]]["group"] for r in records]),
        splits=np.array([documents[r["id"]]["split"] for r in records]),
    )


def subgroup(record: dict) -> dict[str, str]:
    """Attributes for breakdowns: primary language and public-resume sample (thesis §3.3)."""
    sampling = (record.get("provenance") or {}).get("sampling") or {}
    return {"language": (record.get("languages") or {}).get("primary") or "und",
            "sample": f"seed-{sampling['seed']}" if "seed" in sampling else "none"}
