"""Branch E at serving time: evidence spans linked to behavior indicators (thesis §2.10).

Needs PyTorch and Transformers, so it is imported only for a bundle that holds the Branch E models.
`research.export_branch_e` writes the folder read here: `bio/` and `bi-encoder/` (weights in 16-bit
floats, configuration and tokenizer), `matcher.joblib` and `branch-e.json`.
"""
import json
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import torch
from safetensors.torch import load_file
from transformers import AutoConfig, AutoModel, AutoTokenizer

from ..research import branch_e, indicators, tier0, tier2

SETTINGS = "branch-e.json"
MATCHER = "matcher.joblib"
BIO = "bio"
BIO_WEIGHTS = "model.safetensors"
BI_ENCODER = "bi-encoder"


@dataclass(frozen=True)
class EvidenceModel:
    settings: dict
    tokenizer: tier2.Encoder
    bio: branch_e.BioModel
    bi_encoder: indicators.BiEncoder
    matcher: indicators.SupervisedIndicatorMatcher
    lexicon: tier0.Lexicon
    device: torch.device

    @classmethod
    def load(cls, root: Path, framework: dict, lexicon: tier0.Lexicon, device: str = "cpu") -> "EvidenceModel":
        settings = json.loads((root / SETTINGS).read_text(encoding="utf-8"))
        matcher = joblib.load(root / MATCHER)
        if matcher.indicators != indicators.catalog(framework):
            raise ValueError("the matcher was trained on other indicators than the bundle's framework")
        target = torch.device(device)
        config = AutoConfig.from_pretrained(root / BIO, local_files_only=True)
        tokenizer = AutoTokenizer.from_pretrained(root / BIO, local_files_only=True)
        bio = branch_e.BioModel(AutoModel.from_config(config, add_pooling_layer=False))
        bio.load_state_dict(load_file(root / BIO / BIO_WEIGHTS))
        bi_encoder = indicators.BiEncoder.from_spec("bi-encoder", {**settings["bi_encoder"], "checkpoint": str(root / BI_ENCODER),
                                                                  "revision": None}, device=target)
        bi_encoder.model.float()
        return cls(settings, tier2.Encoder("bio", {"max_length": settings["max_length"]}, tokenizer, lambda: None),
                   bio.float().to(target).eval(), bi_encoder, matcher, lexicon, target)

    def candidates(self, record: dict) -> list[indicators.CandidateSpan]:
        s = self.settings
        windows = branch_e.tokenize_for_bio(record, self.tokenizer, s["max_length"], s["max_windows"])
        probabilities = branch_e.predict_bio_windows(self.bio, [windows], np.arange(1), self.tokenizer.special[2], self.device,
                                                     batch_windows=s["batch_windows"])
        found = branch_e.decode_bio_spans(record, windows, probabilities[0], self.lexicon, prob_threshold=s["prob_threshold"],
                                          min_chars=s["min_span_chars"], min_words=s["min_span_words"])
        rules = branch_e.rule_spans(record, self.lexicon, include_weak=s["include_weak_rule_spans"])
        return branch_e.merge_candidate_spans(found, rules)

    def predict(self, record: dict) -> dict[str, list[dict]]:
        """Per group, the spans that support an indicator, best first."""
        spans = self.candidates(record)
        matches = self.matcher.match(spans, self.bi_encoder.encode([s.text for s in spans]), params=self.settings["matching"])
        inferred = indicators.infer_levels(matches, self.matcher.indicators, spans, params=self.settings["matching"])
        return {group: entry["spans"] for group, entry in inferred.items()}
