"""Branch E (Steps 2 & 3): indicator embeddings, Qdrant store, semantic matching, and level inference (thesis §2.10).

Step 2 embeds extracted CV spans and the 63 bilingual behavior indicators of a competency framework
(cv-v1) using a Hugging Face bi-encoder (e.g. BAAI/bge-m3, intfloat/multilingual-e5-base, or
bkai-foundation-models/vietnamese-bi-encoder), indexes indicators in Qdrant (or an exact in-memory
cosine store for offline research/tests), and optionally reranks top candidates with a cross-encoder
(e.g. BAAI/bge-reranker-v2-m3).

Step 3 aggregates evidence scores per indicator (strength, diversity across sentences/sections, and
anti-shortcut penalties for list-only sections), infers each group's ordinal level (0–3), and ranks
missing indicators by distance to the next proficiency level (thesis §2.1).
"""
from __future__ import annotations

import contextlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import numpy as np
import torch

from .dataset import GROUPS

# Map cv-lexicon-v1 cue kinds to thesis §1.5.4 semantic categories for span metadata.
CUE_CATEGORY: dict[str, str] = {
    "ai_tool": "TOOL",
    "prompt": "TOOL",
    "method": "METHOD",
    "ai": "METHOD",
    "data_work": "METHOD",
    "data_advanced": "METHOD",
    "action": "ACTION",
    "teaching": "ACTION",
    "integration": "ACTION",
    "evaluation": "OUTCOME",
    "data_quality": "OUTCOME",
    "scope": "OUTCOME",
    "ethics_measure": "OUTCOME",
    "competition": "OUTCOME",
    "course": "OUTCOME",
    "course_topic": "SKILL",
    "ethics": "SKILL",
    "ai_check": "SKILL",
}


@dataclass(frozen=True)
class Indicator:
    code: str
    group: str
    level: int
    text_vi: str
    text_en: str
    group_name_vi: str
    group_name_en: str

    def render(self, language: str = "bilingual") -> str:
        if language == "vi":
            return f"{self.group_name_vi} (Mức {self.level}): {self.text_vi}"
        if language == "en":
            return f"{self.group_name_en} (Level {self.level}): {self.text_en}"
        return f"{self.group_name_vi} / {self.group_name_en} (Mức {self.level}): {self.text_vi} — {self.text_en}"


@dataclass
class CandidateSpan:
    start: int
    end: int
    text: str
    section: str
    source: str  # "rule", "bio", or "both"
    extractor_score: float = 1.0
    strong: bool = True
    cues: dict[str, list[str]] = field(default_factory=dict)
    cue_types: list[str] = field(default_factory=list)
    rule_groups: dict[str, int] = field(default_factory=dict)


@dataclass
class IndicatorMatch:
    span_index: int
    start: int
    end: int
    section: str
    source: str
    indicator: str
    group: str
    level: int
    bi_score: float
    rerank_score: float | None
    score: float
    effective_score: float
    strong: bool
    cue_types: list[str] = field(default_factory=list)


def catalog(framework: dict) -> list[Indicator]:
    """Flatten a framework payload (from annotation.framework.from_seed) into ordered Indicators."""
    items = []
    for group in framework["groups"]:
        for ind in group["indicators"]:
            items.append(Indicator(
                code=ind["code"],
                group=group["code"],
                level=int(ind["level"]),
                text_vi=ind["text_vi"],
                text_en=ind["text_en"],
                group_name_vi=group["name_vi"],
                group_name_en=group["name_en"],
            ))
    return items


def cue_types_for(cues: dict[str, list[str]]) -> list[str]:
    return sorted({CUE_CATEGORY[k] for k in cues if k in CUE_CATEGORY})


def _segmenter(segment: bool) -> Callable[[str], str]:
    if not segment:
        return lambda s: s
    from underthesea import word_tokenize
    return lambda s: word_tokenize(s, format="text")


def _amp(device: torch.device):
    return torch.autocast("cuda", dtype=torch.bfloat16) if device.type == "cuda" else contextlib.nullcontext()


class BiEncoder:
    """Dense text encoder backed directly by Hugging Face AutoModel (no sentence-transformers dependency)."""

    def __init__(
        self,
        name: str,
        tokenizer: Any,
        model: torch.nn.Module,
        *,
        pooling: str = "mean",
        max_length: int = 256,
        query_prefix: str = "",
        passage_prefix: str = "",
        segment: bool = False,
        batch_size: int = 32,
        device: torch.device | str = "cpu",
    ):
        self.name = name
        self.tokenizer = tokenizer
        self.device = torch.device(device)
        self.model = model.to(self.device).eval()
        self.pooling = pooling
        self.max_length = max_length
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self._segment = _segmenter(segment)
        self.batch_size = batch_size

    @classmethod
    def from_spec(cls, name: str, spec: dict, device: torch.device | str = "cpu") -> "BiEncoder":
        from transformers import AutoModel, AutoTokenizer
        from transformers.utils import logging as hf_logging
        hf_logging.set_verbosity_error()
        hf_logging.disable_progress_bar()
        kwargs = {"revision": spec["revision"]} if spec.get("revision") else {}
        tokenizer = AutoTokenizer.from_pretrained(spec["checkpoint"], **kwargs)
        model = AutoModel.from_pretrained(spec["checkpoint"], **kwargs)
        return cls(
            name=name,
            tokenizer=tokenizer,
            model=model,
            pooling=spec.get("pooling", "mean"),
            max_length=int(spec.get("max_length", 256)),
            query_prefix=spec.get("query_prefix", ""),
            passage_prefix=spec.get("passage_prefix", ""),
            segment=bool(spec.get("segment", False)),
            batch_size=int(spec.get("batch_size", 32)),
            device=device,
        )

    def _pool(self, hidden: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        if self.pooling == "cls":
            return hidden[:, 0]
        weights = mask.unsqueeze(-1).float()
        return (hidden * weights).sum(dim=1) / weights.sum(dim=1).clamp(min=1e-9)

    @torch.no_grad()
    def encode(self, texts: list[str], *, kind: str = "query") -> np.ndarray:
        if not texts:
            hidden_size = int(getattr(self.model.config, "hidden_size", 0))
            return np.zeros((0, hidden_size), dtype=np.float32)
        prefix = self.passage_prefix if kind == "passage" else self.query_prefix
        prepared = [f"{prefix}{self._segment(t)}" for t in texts]
        chunks = []
        for start in range(0, len(prepared), self.batch_size):
            batch = prepared[start:start + self.batch_size]
            encoded = self.tokenizer(
                batch, padding=True, truncation=True, max_length=self.max_length, return_tensors="pt"
            )
            encoded = {k: v.to(self.device) for k, v in encoded.items()}
            with _amp(self.device):
                out = self.model(**encoded)
            pooled = self._pool(out.last_hidden_state.float(), encoded["attention_mask"])
            normed = torch.nn.functional.normalize(pooled, p=2, dim=-1)
            chunks.append(normed.cpu().numpy().astype(np.float32))
        return np.vstack(chunks)


class CrossEncoder:
    """Pairwise semantic reranker backed directly by Hugging Face AutoModelForSequenceClassification."""

    def __init__(
        self,
        name: str,
        tokenizer: Any,
        model: torch.nn.Module,
        *,
        max_length: int = 384,
        batch_size: int = 32,
        device: torch.device | str = "cpu",
    ):
        self.name = name
        self.tokenizer = tokenizer
        self.device = torch.device(device)
        self.model = model.to(self.device).eval()
        self.max_length = max_length
        self.batch_size = batch_size

    @classmethod
    def from_spec(cls, name: str, spec: dict, device: torch.device | str = "cpu") -> "CrossEncoder":
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        from transformers.utils import logging as hf_logging
        hf_logging.set_verbosity_error()
        hf_logging.disable_progress_bar()
        kwargs = {"revision": spec["revision"]} if spec.get("revision") else {}
        tokenizer = AutoTokenizer.from_pretrained(spec["checkpoint"], **kwargs)
        model = AutoModelForSequenceClassification.from_pretrained(spec["checkpoint"], **kwargs)
        return cls(
            name=name,
            tokenizer=tokenizer,
            model=model,
            max_length=int(spec.get("max_length", 384)),
            batch_size=int(spec.get("batch_size", 32)),
            device=device,
        )

    @torch.no_grad()
    def score(self, pairs: list[tuple[str, str]]) -> np.ndarray:
        if not pairs:
            return np.zeros(0, dtype=np.float32)
        scores = []
        for start in range(0, len(pairs), self.batch_size):
            batch = pairs[start:start + self.batch_size]
            left = [a for a, _ in batch]
            right = [b for _, b in batch]
            encoded = self.tokenizer(
                left, right, padding=True, truncation=True, max_length=self.max_length, return_tensors="pt"
            )
            encoded = {k: v.to(self.device) for k, v in encoded.items()}
            with _amp(self.device):
                logits = self.model(**encoded).logits.float()
            if logits.ndim == 2 and logits.shape[-1] == 1:
                prob = torch.sigmoid(logits.squeeze(-1))
            elif logits.ndim == 2 and logits.shape[-1] >= 2:
                prob = torch.softmax(logits, dim=-1)[:, -1]
            else:
                prob = torch.sigmoid(logits)
            scores.append(prob.cpu().numpy().astype(np.float32))
        return np.concatenate(scores)


class MemoryIndicatorStore:
    """Exact in-memory cosine similarity store matching Qdrant's search interface."""

    def __init__(self) -> None:
        self._by_version: dict[str, tuple[list[Indicator], np.ndarray]] = {}

    def upsert(self, framework_version: str, indicators: list[Indicator], embeddings: np.ndarray) -> None:
        if len(indicators) != len(embeddings):
            raise ValueError("indicators and embeddings length mismatch")
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        normed = embeddings / np.maximum(norms, 1e-12)
        self._by_version[framework_version] = (list(indicators), normed.astype(np.float32))

    def search(self, framework_version: str, vector: np.ndarray, top_k: int = 8) -> list[tuple[Indicator, float]]:
        if framework_version not in self._by_version:
            raise KeyError(f"framework_version {framework_version!r} is not indexed")
        indicators, matrix = self._by_version[framework_version]
        vec = vector / max(float(np.linalg.norm(vector)), 1e-12)
        sims = matrix @ vec.astype(np.float32)
        k = min(top_k, len(indicators))
        order = np.argsort(-sims, kind="stable")[:k]
        return [(indicators[int(i)], float(sims[int(i)])) for i in order]

    def search_batch(self, framework_version: str, vectors: np.ndarray, top_k: int = 8) -> list[list[tuple[Indicator, float]]]:
        if len(vectors) == 0:
            return []
        if framework_version not in self._by_version:
            raise KeyError(f"framework_version {framework_version!r} is not indexed")
        indicators, matrix = self._by_version[framework_version]
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        normed = vectors / np.maximum(norms, 1e-12)
        sims = normed.astype(np.float32) @ matrix.T
        k = min(top_k, len(indicators))
        results = []
        for row in sims:
            order = np.argsort(-row, kind="stable")[:k]
            results.append([(indicators[int(i)], float(row[int(i)])) for i in order])
        return results


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_")


def collection_name(framework_version: str, encoder_name: str) -> str:
    return f"cv_indicators_{_slug(framework_version)}_{_slug(encoder_name)}"


class QdrantIndicatorStore:
    """Qdrant REST client for versioned behavior indicator embeddings (no extra qdrant-client package)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:6333",
        encoder_name: str = "default",
        *,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.encoder_name = encoder_name
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _collection(self, framework_version: str) -> str:
        return collection_name(framework_version, self.encoder_name)

    def ensure_collection(self, framework_version: str, dim: int) -> str:
        name = self._collection(framework_version)
        resp = self._client.get(f"/collections/{name}")
        if resp.status_code == 404:
            created = self._client.put(
                f"/collections/{name}",
                json={"vectors": {"size": int(dim), "distance": "Cosine"}},
            )
            created.raise_for_status()
        else:
            resp.raise_for_status()
        return name

    def upsert(self, framework_version: str, indicators: list[Indicator], embeddings: np.ndarray) -> None:
        if len(indicators) != len(embeddings):
            raise ValueError("indicators and embeddings length mismatch")
        if len(indicators) == 0:
            return
        name = self.ensure_collection(framework_version, int(embeddings.shape[1]))
        points = []
        for ind, vec in zip(indicators, embeddings):
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{framework_version}:{ind.code}"))
            points.append({
                "id": point_id,
                "vector": [float(x) for x in vec],
                "payload": {
                    "framework_version": framework_version,
                    "code": ind.code,
                    "group": ind.group,
                    "level": ind.level,
                    "text_vi": ind.text_vi,
                    "text_en": ind.text_en,
                    "group_name_vi": ind.group_name_vi,
                    "group_name_en": ind.group_name_en,
                },
            })
        resp = self._client.put(f"/collections/{name}/points?wait=true", json={"points": points})
        resp.raise_for_status()

    def search(self, framework_version: str, vector: np.ndarray, top_k: int = 8) -> list[tuple[Indicator, float]]:
        name = self._collection(framework_version)
        resp = self._client.post(
            f"/collections/{name}/points/search",
            json={
                "vector": [float(x) for x in vector],
                "limit": int(top_k),
                "with_payload": True,
                "filter": {"must": [{"key": "framework_version", "match": {"value": framework_version}}]},
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("result") or []
        out = []
        for hit in hits:
            p = hit["payload"]
            ind = Indicator(
                code=p["code"],
                group=p["group"],
                level=int(p["level"]),
                text_vi=p["text_vi"],
                text_en=p["text_en"],
                group_name_vi=p.get("group_name_vi", p["group"]),
                group_name_en=p.get("group_name_en", p["group"]),
            )
            out.append((ind, float(hit["score"])))
        return out

    def search_batch(self, framework_version: str, vectors: np.ndarray, top_k: int = 8) -> list[list[tuple[Indicator, float]]]:
        return [self.search(framework_version, vec, top_k=top_k) for vec in vectors]


DEFAULT_MATCH_PARAMS: dict[str, Any] = {
    "top_k": 8,
    "rerank_top_k": 6,
    "rerank_weight": 0.75,
    "match_threshold": 0.52,
    "list_penalty": 0.45,
    "rule_boost": 0.08,
    "diversity_bonus": 0.05,
    "level_thresholds": {1: 0.52, 2: 0.62, 3: 0.72},
    "min_indicators_per_level": {1: 1, 2: 1, 3: 1},
    "require_scope_for_advanced": True,
    "max_indicators_per_span": 2,
}


def match_spans(
    spans: list[CandidateSpan],
    span_embeddings: np.ndarray,
    store: MemoryIndicatorStore | QdrantIndicatorStore,
    framework_version: str,
    *,
    reranker: CrossEncoder | None = None,
    params: dict[str, Any] | None = None,
    indicator_language: str = "bilingual",
) -> list[IndicatorMatch]:
    """Match candidate spans against versioned behavior indicators via bi-encoder + optional cross-encoder."""
    cfg = {**DEFAULT_MATCH_PARAMS, **(params or {})}
    if not spans:
        return []
    retrieved = store.search_batch(framework_version, span_embeddings, top_k=int(cfg["top_k"]))

    rerank_pairs: list[tuple[str, str]] = []
    rerank_index: list[tuple[int, int]] = []
    if reranker is not None:
        limit = int(cfg["rerank_top_k"])
        for s_idx, (span, hits) in enumerate(zip(spans, retrieved)):
            for h_idx, (ind, _) in enumerate(hits[:limit]):
                rerank_pairs.append((span.text, ind.render(indicator_language)))
                rerank_index.append((s_idx, h_idx))
    rerank_scores_arr = reranker.score(rerank_pairs) if rerank_pairs else np.zeros(0, dtype=np.float32)
    rerank_lookup = {key: float(val) for key, val in zip(rerank_index, rerank_scores_arr)}

    matches: list[IndicatorMatch] = []
    weight = float(cfg["rerank_weight"])
    threshold = float(cfg["match_threshold"])
    list_penalty = float(cfg["list_penalty"])
    rule_boost = float(cfg["rule_boost"])
    max_per_span = int(cfg["max_indicators_per_span"])

    for s_idx, (span, hits) in enumerate(zip(spans, retrieved)):
        per_span: list[IndicatorMatch] = []
        seen_groups: set[str] = set()
        for h_idx, (ind, bi_score) in enumerate(hits):
            r_score = rerank_lookup.get((s_idx, h_idx))
            if r_score is not None:
                raw_score = weight * r_score + (1.0 - weight) * max(0.0, bi_score)
            else:
                raw_score = max(0.0, bi_score)

            # Anti-shortcut strength adjustment: list sections without action verbs are down-weighted,
            # except FUTURE_OF_WORK courses/competitions which guide v4 accepts in any section.
            allow_weak = ind.group == "FUTURE_OF_WORK" and span.rule_groups.get("FUTURE_OF_WORK", 0) > 0
            effective = raw_score if (span.strong or allow_weak) else raw_score * list_penalty
            rule_lvl = span.rule_groups.get(ind.group, 0)
            if rule_lvl > 0:
                # Mild boost when the deterministic lexicon rule independently supports this group.
                effective = min(1.0, effective + rule_boost * (1.0 if rule_lvl >= ind.level else 0.5))

            if effective < threshold:
                continue
            per_span.append(IndicatorMatch(
                span_index=s_idx,
                start=span.start,
                end=span.end,
                section=span.section,
                source=span.source,
                indicator=ind.code,
                group=ind.group,
                level=ind.level,
                bi_score=float(bi_score),
                rerank_score=r_score,
                score=float(raw_score),
                effective_score=float(effective),
                strong=bool(span.strong or allow_weak),
                cue_types=list(span.cue_types),
            ))
        per_span.sort(key=lambda m: m.effective_score, reverse=True)
        # Keep at most one best indicator per group from a single span, up to max_per_span groups.
        chosen = []
        for item in per_span:
            if item.group in seen_groups:
                continue
            seen_groups.add(item.group)
            chosen.append(item)
            if len(chosen) >= max_per_span:
                break
        matches.extend(chosen)
    return matches


def infer_levels(
    matches: list[IndicatorMatch],
    indicators: list[Indicator],
    spans: list[CandidateSpan],
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Aggregate indicator scores into 7-group levels (0–3), evidence spans, and missing indicators."""
    cfg = {**DEFAULT_MATCH_PARAMS, **(params or {})}
    level_thresholds = {int(k): float(v) for k, v in cfg["level_thresholds"].items()}
    min_inds = {int(k): int(v) for k, v in cfg["min_indicators_per_level"].items()}
    diversity_bonus = float(cfg["diversity_bonus"])
    require_scope = bool(cfg["require_scope_for_advanced"])

    by_group_inds: dict[str, list[Indicator]] = {g: [] for g in GROUPS}
    for ind in indicators:
        by_group_inds[ind.group].append(ind)

    matches_by_ind: dict[str, list[IndicatorMatch]] = {}
    matches_by_group: dict[str, list[IndicatorMatch]] = {g: [] for g in GROUPS}
    for m in matches:
        matches_by_ind.setdefault(m.indicator, []).append(m)
        matches_by_group[m.group].append(m)

    output: dict[str, dict[str, Any]] = {}
    for group in GROUPS:
        ind_scores: dict[str, dict[str, Any]] = {}
        supported_by_level: dict[int, list[str]] = {1: [], 2: [], 3: []}
        for ind in by_group_inds[group]:
            ev = matches_by_ind.get(ind.code, [])
            if not ev:
                ind_scores[ind.code] = {"score": 0.0, "supported": False, "count": 0, "sections": []}
                continue
            strong_ev = [m for m in ev if m.strong]
            max_eff = max(m.effective_score for m in ev)
            distinct_spans = len({(m.start, m.end) for m in ev})
            distinct_sections = sorted({m.section for m in ev})
            # Diversity bonus rewards corroborated evidence across distinct passages/sections.
            agg = min(1.0, max_eff + diversity_bonus * min(2, distinct_spans - 1)
                      + (diversity_bonus * 0.5 if len(distinct_sections) > 1 else 0.0))

            # Anti-shortcut gate for Intermediate/Advanced: must have strong contextual evidence,
            # and Advanced optionally checks for scope/outcome cues or strong multi-span evidence.
            has_scope = any("scope" in spans[m.span_index].cues for m in strong_ev)
            allowed = True
            if ind.level >= 2 and not strong_ev:
                allowed = False
            if ind.level == 3 and require_scope and not (has_scope or len(strong_ev) >= 2 and max_eff >= level_thresholds[3] + 0.08):
                allowed = False

            supported = allowed and agg >= level_thresholds[ind.level]
            ind_scores[ind.code] = {
                "score": round(float(agg), 4),
                "supported": bool(supported),
                "count": distinct_spans,
                "sections": distinct_sections,
            }
            if supported:
                supported_by_level[ind.level].append(ind.code)

        level = 0
        for lvl in (1, 2, 3):
            if len(supported_by_level[lvl]) >= min_inds[lvl]:
                level = lvl

        # Supporting spans for the group: matches belonging to supported indicators up to the predicted level.
        group_spans: list[dict[str, Any]] = []
        if level > 0:
            supported_codes = {c for lvl in range(1, level + 1) for c in supported_by_level[lvl]}
            seen_pos: set[tuple[int, int, str]] = set()
            for m in sorted(matches_by_group[group], key=lambda x: x.effective_score, reverse=True):
                if m.indicator not in supported_codes:
                    continue
                key = (m.start, m.end, m.indicator)
                if key in seen_pos:
                    continue
                seen_pos.add(key)
                group_spans.append({
                    "start": m.start,
                    "end": m.end,
                    "section": m.section,
                    "indicator": m.indicator,
                    "score": round(float(m.effective_score), 4),
                    "source": m.source,
                    "cue_types": m.cue_types,
                })
            # Confidence for levels 1–3: highest supported indicator score at the predicted level.
            top_scores = [ind_scores[c]["score"] for c in supported_by_level[level]]
            confidence = float(max(top_scores)) if top_scores else 0.5
        else:
            # Confidence for level 0: 1 minus the highest partial indicator score in this group.
            max_partial = max((v["score"] for v in ind_scores.values()), default=0.0)
            confidence = float(np.clip(1.0 - max_partial, 0.5, 0.98))

        # Missing indicators ordered by distance to next target level (thesis §2.1):
        # next_level first, then higher levels; within a level, closest partial match first.
        missing: list[dict[str, Any]] = []
        for target_lvl in range(level + 1, 4):
            candidates = [
                ind for ind in by_group_inds[group]
                if ind.level == target_lvl and not ind_scores[ind.code]["supported"]
            ]
            candidates.sort(key=lambda ind: (-ind_scores[ind.code]["score"], ind.code))
            for ind in candidates:
                missing.append({
                    "code": ind.code,
                    "level": ind.level,
                    "distance": ind.level - level,
                    "current_score": ind_scores[ind.code]["score"],
                    "text_vi": ind.text_vi,
                    "text_en": ind.text_en,
                })

        output[group] = {
            "level": level,
            "confidence": round(confidence, 4),
            "spans": group_spans,
            "indicator_scores": ind_scores,
            "missing_indicators": missing,
        }
    return output
