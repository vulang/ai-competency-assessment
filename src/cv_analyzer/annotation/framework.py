"""The framework payload the annotators expect, built from a framework seed (data/frameworks/*.yaml).

The API sends the active framework from its database in this shape; research scripts and tests use a
seed file instead. Seeds are JSON, a subset of YAML 1.2.
"""
import json
from pathlib import Path

SEEDS = Path(__file__).resolve().parents[3] / "data" / "frameworks"


def from_seed(path: Path | str = SEEDS / "cv-v1.yaml") -> dict:
    seed = json.loads(Path(path).read_text(encoding="utf-8"))
    return {"version": seed["version"], "groups": [{
        "code": g["code"], "name_vi": g["nameVi"], "name_en": g["nameEn"],
        "indicators": [{"code": i["code"], "level": i["level"], "text_vi": i["textVi"], "text_en": i["textEn"]}
                       for i in g["indicators"]],
        "rubric": [{"level": r["level"], "accepted_evidence": r["acceptedEvidence"],
                    "insufficient_evidence": r["insufficientEvidence"], "example": r["example"]}
                   for r in g["rubricRules"]],
    } for g in sorted(seed["groups"], key=lambda g: g["order"])]}
