"""Branch E: evidence span extraction (Rule + PhoBERT/XLM-R BIO) and semantic indicator matching (thesis §2.10, §3.7).

Step 1 extracts candidate evidence spans by combining deterministic lexicon rules (Tier 0) with a
binary BIO token classifier (O / B-EVIDENCE / I-EVIDENCE) trained on the gold spans of cvds-v2
within the exact same repeated stratified group k-fold splits used by Phases 5–6. Each span carries
semantic cue-type metadata (SKILL / TOOL / METHOD / ACTION / OUTCOME) derived from cv-lexicon-v1.

Step 2 embeds candidate spans and the 63 bilingual behavior indicators of cv-v1 with a bi-encoder
(e.g. BAAI/bge-m3, intfloat/multilingual-e5-base, bkai-foundation-models/vietnamese-bi-encoder),
retrieves top candidates from an indicator store (Qdrant or exact in-memory cosine), and optionally
reranks top pairs with a cross-encoder (BAAI/bge-reranker-v2-m3).

Step 3 aggregates indicator scores into 7-group ordinal levels (0–3), ranks missing indicators by
distance to the next target level, produces Table 3.7 (Markdown + LaTeX), writes out-of-fold
predictions in the Phase 5–6 format (for ensemble.py and compare.py), and generates a stratified
HTML worksheet for qualitative expert evaluation of evidence acceptance.

Usage:
  python -m cv_analyzer.research.branch_e CONFIG.yaml [--out DIR] [--resume RUN_DIR] [--limit N] [--device D]
  python -m cv_analyzer.research.branch_e score-review RUN_DIR REVIEW.json
  python -m cv_analyzer.research.branch_e sync-qdrant CONFIG.yaml [--qdrant-url URL] [--encoder NAME]
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import html
import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
import yaml

from ..annotation.framework import from_seed
from . import baselines, tier0, tier2
from .dataset import GROUP_NAMES_VI, GROUPS
from .eval import metrics
from .eval.data import DevSet, load_dev
from .eval.folds import fold_sha256, folds, repeated_folds
from .indicators import (
    DEFAULT_MATCH_PARAMS,
    BiEncoder,
    CandidateSpan,
    CrossEncoder,
    Indicator,
    MemoryIndicatorStore,
    QdrantIndicatorStore,
    SupervisedIndicatorMatcher,
    catalog,
    cue_types_for,
    filter_spans,
    infer_levels,
    match_spans,
)

BIO_LABELS = ("O", "B-EVIDENCE", "I-EVIDENCE")
O_TAG, B_TAG, I_TAG = 0, 1, 2
IGNORE_INDEX = -100
_TOKEN_RE = re.compile(r"\S+")


def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or adjacent half-open character intervals."""
    valid = sorted((int(a), int(b)) for a, b in intervals if int(b) > int(a))
    if not valid:
        return []
    merged = [valid[0]]
    for start, end in valid[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))
    return merged


def gold_intervals(record: dict) -> list[tuple[int, int]]:
    """All gold evidence spans of one CV across the 7 groups, merged into non-overlapping intervals."""
    raw = []
    for group in GROUPS:
        entry = (record.get("gold") or {}).get(group) or {}
        for span in entry.get("spans") or []:
            raw.append((span["start"], span["end"]))
    return merge_intervals(raw)


def gold_spans_by_group(record: dict) -> dict[str, list[dict]]:
    out = {}
    for group in GROUPS:
        entry = (record.get("gold") or {}).get(group) or {}
        out[group] = list(entry.get("spans") or [])
    return out


def align_segmented_words(text: str, segmented: str) -> list[tuple[str, int, int]]:
    """Map underthesea-segmented words (joining multi-syllable words with '_') back to exact offsets in text."""
    pieces = segmented.split()
    aligned: list[tuple[str, int, int]] = []
    cursor = 0
    n = len(text)
    for word in pieces:
        parts = [p for p in word.split("_") if p]
        if not parts:
            continue
        start = None
        pos = cursor
        matched = True
        for part in parts:
            found = text.find(part, pos)
            if found < 0 or found - pos > 64:
                matched = False
                break
            if start is None:
                start = found
            pos = found + len(part)
        if matched and start is not None:
            aligned.append((word, start, pos))
            cursor = pos
        else:
            # Fallback: advance to next non-whitespace run if segmentation inserted/changed punctuation.
            while cursor < n and text[cursor].isspace():
                cursor += 1
            if cursor < n:
                end = min(n, cursor + len(word.replace("_", " ")))
                aligned.append((word, cursor, end))
                cursor = end
    return aligned


def _word_spans(text: str, segment: bool) -> list[tuple[str, int, int]]:
    if segment:
        from underthesea import word_tokenize
        return align_segmented_words(text, word_tokenize(text, format="text"))
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]


@dataclass
class BioWindow:
    input_ids: list[int]
    offsets: list[tuple[int, int]]  # exact (start, end) in record["text"]; (0, 0) for special/continuation tokens
    labels: list[int]  # O/B/I or IGNORE_INDEX (-100) for special/continuation tokens


def tokenize_for_bio(record: dict, encoder: tier2.Encoder, max_length: int, max_windows: int) -> list[BioWindow]:
    """Tokenize a CV by section into BIO windows with exact character offsets back to record['text']."""
    text = record.get("text") or ""
    sections = record.get("sections") or [{"start": 0, "end": len(text), "label": "UNKNOWN"}]
    gold = gold_intervals(record)
    cls, sep, _ = encoder.special
    body = max_length - 2
    segment = bool(encoder.spec.get("segment"))
    use_fast_offsets = (not segment) and bool(getattr(encoder.tokenizer, "is_fast", False))

    windows: list[BioWindow] = []
    for sec in sections:
        sec_start, sec_end = int(sec["start"]), int(sec["end"])
        piece = text[sec_start:sec_end]
        if not piece.strip():
            continue

        tok_ids: list[int] = []
        tok_offsets: list[tuple[int, int]] = []
        tok_is_first: list[bool] = []

        if use_fast_offsets:
            enc = encoder.tokenizer(piece, add_special_tokens=False, return_offsets_mapping=True, verbose=False)
            prev_end = -1
            for tid, (s, e) in zip(enc["input_ids"], enc["offset_mapping"]):
                if e <= s:
                    continue
                abs_s, abs_e = sec_start + int(s), sec_start + int(e)
                tok_ids.append(int(tid))
                tok_offsets.append((abs_s, abs_e))
                # Subwords continuing the same word without whitespace share the word's BIO tag via first subword.
                is_first = prev_end < 0 or abs_s > prev_end or piece[max(0, s - 1):s].isspace()
                tok_is_first.append(is_first)
                prev_end = abs_e
        else:
            for word, rel_s, rel_e in _word_spans(piece, segment=segment):
                sub_ids = encoder.encode(word)
                if not sub_ids:
                    continue
                abs_s, abs_e = sec_start + rel_s, sec_start + rel_e
                for idx, tid in enumerate(sub_ids):
                    tok_ids.append(int(tid))
                    tok_offsets.append((abs_s, abs_e))
                    tok_is_first.append(idx == 0)

        # Assign BIO tags against merged gold intervals.
        tok_labels: list[int] = []
        active_interval: int | None = None
        for (s, e), is_first in zip(tok_offsets, tok_is_first):
            if not is_first:
                tok_labels.append(IGNORE_INDEX)
                continue
            hit = next((idx for idx, (gs, ge) in enumerate(gold) if s < ge and e > gs), None)
            if hit is None:
                tok_labels.append(O_TAG)
                active_interval = None
            elif hit != active_interval:
                tok_labels.append(B_TAG)
                active_interval = hit
            else:
                tok_labels.append(I_TAG)

        for start in range(0, len(tok_ids), body):
            chunk_ids = tok_ids[start:start + body]
            chunk_off = tok_offsets[start:start + body]
            chunk_lbl = tok_labels[start:start + body]
            windows.append(BioWindow(
                input_ids=[cls, *chunk_ids, sep],
                offsets=[(0, 0), *chunk_off, (0, 0)],
                labels=[IGNORE_INDEX, *chunk_lbl, IGNORE_INDEX],
            ))
            if len(windows) >= max_windows:
                return windows

    return windows or [BioWindow([cls, sep], [(0, 0), (0, 0)], [IGNORE_INDEX, IGNORE_INDEX])]


def decode_bio_spans(
    record: dict,
    windows: list[BioWindow],
    window_probs: list[np.ndarray],
    lexicon: tier0.Lexicon,
    *,
    prob_threshold: float = 0.5,
    min_chars: int = 20,
    min_words: int = 3,
    merge_gap: int = 4,
) -> list[CandidateSpan]:
    """Decode predicted BIO probabilities back to CandidateSpans with exact offsets in record['text']."""
    text = record.get("text") or ""
    sections = sorted(record.get("sections") or [], key=lambda s: s["start"])
    raw_spans: list[tuple[int, int, float]] = []

    for win, probs in zip(windows, window_probs):
        # probs has shape (seq_len, 3): [P(O), P(B), P(I)]
        cur_s: int | None = None
        cur_e: int | None = None
        cur_scores: list[float] = []
        for idx, (off, lbl) in enumerate(zip(win.offsets, win.labels)):
            if idx == 0 or idx == len(win.offsets) - 1 or off == (0, 0):
                continue
            if lbl == IGNORE_INDEX and cur_e is not None and off[1] > cur_e:
                # Continuation subword extends the current span cleanly.
                cur_e = off[1]
                continue
            p_pos = float(probs[idx, B_TAG] + probs[idx, I_TAG])
            tag = int(np.argmax(probs[idx])) if p_pos >= prob_threshold else O_TAG
            if p_pos >= prob_threshold and tag == O_TAG:
                tag = B_TAG if cur_s is None else I_TAG

            if tag == B_TAG:
                if cur_s is not None and cur_e is not None:
                    raw_spans.append((cur_s, cur_e, float(np.mean(cur_scores))))
                cur_s, cur_e, cur_scores = off[0], off[1], [p_pos]
            elif tag == I_TAG:
                if cur_s is None:
                    cur_s, cur_e, cur_scores = off[0], off[1], [p_pos]
                else:
                    cur_e = max(cur_e or off[1], off[1])
                    cur_scores.append(p_pos)
            else:
                if cur_s is not None and cur_e is not None:
                    raw_spans.append((cur_s, cur_e, float(np.mean(cur_scores))))
                cur_s, cur_e, cur_scores = None, None, []
        if cur_s is not None and cur_e is not None:
            raw_spans.append((cur_s, cur_e, float(np.mean(cur_scores))))

    if not raw_spans:
        return []

    # Merge nearby spans within the same clause (never across sentence-ending punctuation or newlines).
    raw_spans.sort(key=lambda x: (x[0], x[1]))
    merged: list[tuple[int, int, list[float]]] = [(raw_spans[0][0], raw_spans[0][1], [raw_spans[0][2]])]
    for s, e, sc in raw_spans[1:]:
        ps, pe, psc = merged[-1]
        gap = text[pe:s] if s > pe else ""
        ends_sentence = pe > 0 and text[pe - 1] in ".!?;:"
        if s <= pe + merge_gap and not ends_sentence and "\n" not in gap and (not gap or re.fullmatch(r"[ \t,\-–/()]+", gap)):
            merged[-1] = (ps, max(pe, e), psc + [sc])
        else:
            merged.append((s, e, [sc]))

    result: list[CandidateSpan] = []
    for s, e, scores in merged:
        snippet = text[s:e].strip()
        if len(snippet) < min_chars or len(snippet.split()) < min_words:
            continue
        sec = next((sec["label"] for sec in reversed(sections) if sec["start"] <= s), "UNKNOWN")
        cues = lexicon.kinds(snippet)
        strong = sec not in lexicon.list_sections
        rule_levels = tier0._levels(cues, ("action" in cues) and strong) if cues else {}
        result.append(CandidateSpan(
            start=s,
            end=e,
            text=snippet,
            section=sec,
            source="bio",
            extractor_score=round(float(np.mean(scores)), 4),
            strong=strong,
            cues=cues,
            cue_types=cue_types_for(cues),
            rule_groups={g: lvl for g, lvl in rule_levels.items() if lvl > 0},
        ))
    return result


def rule_spans(record: dict, lexicon: tier0.Lexicon, *, include_weak: bool = True) -> list[CandidateSpan]:
    """Extract candidate spans from Tier 0 lexicon hits (strong hits + optional weak hits for Step 2)."""
    text = record.get("text") or ""
    analysed = tier0.analyse(record, lexicon)
    by_offset: dict[tuple[int, int], CandidateSpan] = {}

    for group, entry in analysed.items():
        for hit in entry["hits"]:
            key = (hit.start, hit.end)
            if key not in by_offset:
                by_offset[key] = CandidateSpan(
                    start=hit.start,
                    end=hit.end,
                    text=text[hit.start:hit.end].strip(),
                    section=hit.section,
                    source="rule",
                    extractor_score=0.9,
                    strong=True,
                    cues=hit.cues,
                    cue_types=cue_types_for(hit.cues),
                    rule_groups={},
                )
            by_offset[key].strong = True
            by_offset[key].rule_groups[group] = max(by_offset[key].rule_groups.get(group, 0), hit.level)
        if include_weak:
            for hit in entry["weak"]:
                key = (hit.start, hit.end)
                if key not in by_offset:
                    by_offset[key] = CandidateSpan(
                        start=hit.start,
                        end=hit.end,
                        text=text[hit.start:hit.end].strip(),
                        section=hit.section,
                        source="rule",
                        extractor_score=0.5,
                        strong=hit.section not in lexicon.list_sections and "action" in hit.cues,
                        cues=hit.cues,
                        cue_types=cue_types_for(hit.cues),
                        rule_groups={},
                    )
    return sorted(by_offset.values(), key=lambda s: (s.start, s.end))


def span_iou(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    if inter == 0:
        return 0.0
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def merge_candidate_spans(
    bio: list[CandidateSpan],
    rule: list[CandidateSpan],
    *,
    iou_threshold: float = 0.5,
) -> list[CandidateSpan]:
    """Combine BIO spans and Tier 0 rule spans, deduplicating overlaps and preserving rule metadata."""
    merged: list[CandidateSpan] = []
    used_rule: set[int] = set()
    for b in bio:
        best_idx, best_iou = None, 0.0
        for r_idx, r in enumerate(rule):
            ov = span_iou((b.start, b.end), (r.start, r.end))
            if ov >= iou_threshold and ov > best_iou:
                best_idx, best_iou = r_idx, ov
        if best_idx is not None:
            used_rule.add(best_idx)
            r = rule[best_idx]
            combined_groups = dict(b.rule_groups)
            for g, lvl in r.rule_groups.items():
                combined_groups[g] = max(combined_groups.get(g, 0), lvl)
            combined_cues = {**r.cues, **b.cues}
            merged.append(CandidateSpan(
                start=b.start,
                end=b.end,
                text=b.text,
                section=b.section,
                source="both",
                extractor_score=max(b.extractor_score, r.extractor_score),
                strong=b.strong or r.strong,
                cues=combined_cues,
                cue_types=cue_types_for(combined_cues),
                rule_groups=combined_groups,
            ))
        else:
            merged.append(b)
    for r_idx, r in enumerate(rule):
        if r_idx not in used_rule:
            # Keep strong rule hits; weak-only hits are kept only if not already contained inside a BIO span.
            contained = any(b.start <= r.start and r.end <= b.end for b in bio)
            if not contained:
                merged.append(r)
    merged.sort(key=lambda s: (s.start, s.end))
    return merged


class BioModel(torch.nn.Module):
    """Transformer encoder + token-level 3-class BIO classifier (O, B-EVIDENCE, I-EVIDENCE)."""

    def __init__(self, encoder: torch.nn.Module, dropout: float = 0.1):
        super().__init__()
        self.encoder = encoder
        self.dropout = torch.nn.Dropout(dropout)
        self.classifier = torch.nn.Linear(encoder.config.hidden_size, len(BIO_LABELS))

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        hidden = self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state.float()
        return self.classifier(self.dropout(hidden))


def _collate_bio(windows: list[BioWindow], pad: int, device: torch.device):
    length = max(len(w.input_ids) for w in windows)
    ids = torch.full((len(windows), length), pad, dtype=torch.long)
    mask = torch.zeros((len(windows), length), dtype=torch.long)
    labels = torch.full((len(windows), length), IGNORE_INDEX, dtype=torch.long)
    for i, w in enumerate(windows):
        n = len(w.input_ids)
        ids[i, :n] = torch.tensor(w.input_ids, dtype=torch.long)
        mask[i, :n] = 1
        labels[i, :n] = torch.tensor(w.labels, dtype=torch.long)
    return ids.to(device), mask.to(device), labels.to(device)


def _bio_class_weights(doc_windows: list[list[BioWindow]], indices: np.ndarray, max_weight: float = 6.0) -> torch.Tensor:
    counts = np.zeros(len(BIO_LABELS), dtype=np.float64)
    for i in indices:
        for w in doc_windows[int(i)]:
            for lbl in w.labels:
                if lbl >= 0:
                    counts[lbl] += 1
    total = counts.sum()
    if total == 0:
        return torch.ones(len(BIO_LABELS), dtype=torch.float32)
    weights = np.where(counts > 0, total / (len(BIO_LABELS) * np.maximum(counts, 1.0)), 1.0)
    weights = np.clip(weights, 0.5, max_weight)
    return torch.tensor(weights, dtype=torch.float32)


@torch.no_grad()
def predict_bio_windows(
    model: BioModel,
    doc_windows: list[list[BioWindow]],
    indices: np.ndarray,
    pad: int,
    device: torch.device,
    batch_windows: int = 16,
) -> dict[int, list[np.ndarray]]:
    model.eval()
    flat_pairs = [(int(doc_idx), w_idx, w) for doc_idx in indices for w_idx, w in enumerate(doc_windows[int(doc_idx)])]
    result: dict[int, list[np.ndarray]] = {int(i): [None] * len(doc_windows[int(i)]) for i in indices}  # type: ignore[list-item]
    for start in range(0, len(flat_pairs), batch_windows):
        chunk = flat_pairs[start:start + batch_windows]
        ids, mask, _ = _collate_bio([item[2] for item in chunk], pad, device)
        with tier2._amp(device):
            logits = model(ids, mask).float()
        probs = torch.softmax(logits, dim=-1).cpu().numpy()
        for j, (doc_idx, w_idx, w) in enumerate(chunk):
            result[doc_idx][w_idx] = probs[j, :len(w.input_ids)]
    return result


def fine_tune_bio(
    model: BioModel,
    doc_windows: list[list[BioWindow]],
    fit: np.ndarray,
    stop: np.ndarray,
    cfg: dict,
    pad: int,
    device: torch.device,
    seed: int,
) -> dict:
    from transformers import get_linear_schedule_with_warmup

    encoder_params = [p for p in model.encoder.parameters() if p.requires_grad]
    head_params = [p for n, p in model.named_parameters() if not n.startswith("encoder.") and p.requires_grad]
    groups = [{"params": encoder_params, "lr": cfg["lr"]}, {"params": head_params, "lr": cfg["head_lr"]}]
    optimizer = torch.optim.AdamW([g for g in groups if g["params"]], weight_decay=cfg["weight_decay"])

    fit_windows = [w for i in fit for w in doc_windows[int(i)]]
    stop_windows = [w for i in stop for w in doc_windows[int(i)]]
    batch_size = int(cfg["batch_windows"])
    steps_per_epoch = max(1, math.ceil(len(fit_windows) / batch_size))
    total_steps = steps_per_epoch * int(cfg["epochs"])
    scheduler = get_linear_schedule_with_warmup(optimizer, int(total_steps * cfg["warmup"]), total_steps)
    class_weights = _bio_class_weights(doc_windows, fit, max_weight=float(cfg.get("max_class_weight", 6.0))).to(device)

    rng = np.random.default_rng(seed)
    best_loss, best_epoch, best_state, stale = float("inf"), 0, None, 0
    stop_losses: list[float] = []

    for epoch in range(1, int(cfg["epochs"]) + 1):
        model.train()
        order = rng.permutation(len(fit_windows))
        for start in range(0, len(order), batch_size):
            batch = [fit_windows[int(k)] for k in order[start:start + batch_size]]
            ids, mask, labels = _collate_bio(batch, pad, device)
            optimizer.zero_grad(set_to_none=True)
            with tier2._amp(device):
                logits = model(ids, mask).float()
                loss = F.cross_entropy(logits.reshape(-1, len(BIO_LABELS)), labels.reshape(-1),
                                       weight=class_weights, ignore_index=IGNORE_INDEX)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), float(cfg["grad_clip"]))
            optimizer.step()
            scheduler.step()

        model.eval()
        val_loss_sum, val_batches = 0.0, 0
        with torch.no_grad():
            for start in range(0, len(stop_windows), batch_size):
                batch = stop_windows[start:start + batch_size]
                ids, mask, labels = _collate_bio(batch, pad, device)
                with tier2._amp(device):
                    logits = model(ids, mask).float()
                    vloss = F.cross_entropy(logits.reshape(-1, len(BIO_LABELS)), labels.reshape(-1),
                                            weight=class_weights, ignore_index=IGNORE_INDEX)
                val_loss_sum += float(vloss)
                val_batches += 1
        current_loss = val_loss_sum / max(val_batches, 1)
        stop_losses.append(round(current_loss, 4))
        if current_loss < best_loss - 1e-4:
            best_loss, best_epoch, stale = current_loss, epoch, 0
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        else:
            stale += 1
            if stale >= int(cfg["patience"]):
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    return {"epochs": len(stop_losses), "best_epoch": best_epoch, "stop_loss": stop_losses}


# --- Evaluation metrics for Table 3.7 (span token P/R/F1, IoU F1, indicator retrieval) ---

def _covered_tokens(text: str, spans: list[tuple[int, int]]) -> set[int]:
    covered: set[int] = set()
    if not spans:
        return covered
    for idx, m in enumerate(_TOKEN_RE.finditer(text)):
        s, e = m.start(), m.end()
        if any(s < se and e > ss for ss, se in spans):
            covered.add(idx)
    return covered


def evaluate_spans(
    records: list[dict],
    predicted_by_doc: list[dict[str, list[dict]]],
    predicted_levels: np.ndarray,
    *,
    raw_extracted_by_doc: list[list[CandidateSpan]] | None = None,
) -> dict[str, Any]:
    """Compute Table 3.7 evidence metrics: token P/R/F1 (group-matched & group-agnostic), IoU F1, and span coverage."""
    tp_tok = fp_tok = fn_tok = 0
    ext_tp = ext_fp = ext_fn = 0
    iou_tp = iou_pred = iou_gold = 0
    conclusions = 0
    conclusions_with_span = 0
    by_group = {g: {"tp": 0, "fp": 0, "fn": 0, "conclusions": 0, "with_span": 0} for g in GROUPS}

    for doc_idx, (record, pred_groups) in enumerate(zip(records, predicted_by_doc)):
        text = record.get("text") or ""
        text_len = len(text)

        # Group-agnostic Step 1 span extraction metrics
        if raw_extracted_by_doc is not None:
            g_all = gold_intervals(record)
            p_all = merge_intervals([(s.start, s.end) for s in raw_extracted_by_doc[doc_idx]])
            g_toks, p_toks = _covered_tokens(text, g_all), _covered_tokens(text, p_all)
            ext_tp += len(g_toks & p_toks)
            ext_fp += len(p_toks - g_toks)
            ext_fn += len(g_toks - p_toks)

        for g_idx, group in enumerate(GROUPS):
            g_spans = [(int(s["start"]), int(s["end"])) for s in (record.get("gold") or {}).get(group, {}).get("spans") or []]
            p_entries = pred_groups.get(group) or []
            p_spans = [(int(s["start"]), int(s["end"])) for s in p_entries if 0 <= int(s["start"]) < int(s["end"]) <= text_len]

            level = int(predicted_levels[doc_idx, g_idx])
            if level > 0:
                conclusions += 1
                by_group[group]["conclusions"] += 1
                if p_spans:
                    conclusions_with_span += 1
                    by_group[group]["with_span"] += 1

            g_toks, p_toks = _covered_tokens(text, g_spans), _covered_tokens(text, p_spans)
            tp = len(g_toks & p_toks)
            fp = len(p_toks - g_toks)
            fn = len(g_toks - p_toks)
            tp_tok += tp
            fp_tok += fp
            fn_tok += fn
            by_group[group]["tp"] += tp
            by_group[group]["fp"] += fp
            by_group[group]["fn"] += fn

            # Span-level overlap (IoU >= 0.5)
            g_merged = merge_intervals(g_spans)
            p_merged = merge_intervals(p_spans)
            iou_gold += len(g_merged)
            iou_pred += len(p_merged)
            matched_g: set[int] = set()
            for ps in p_merged:
                for gi, gs in enumerate(g_merged):
                    if gi not in matched_g and span_iou(ps, gs) >= 0.5:
                        matched_g.add(gi)
                        iou_tp += 1
                        break

    def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f = 2 * p * r / (p + r) if (p + r) else 0.0
        return p, r, f

    p, r, f1 = _prf(tp_tok, fp_tok, fn_tok)
    ep, er, ef1 = _prf(ext_tp, ext_fp, ext_fn)
    ip, ir, if1 = _prf(iou_tp, max(0, iou_pred - iou_tp), max(0, iou_gold - iou_tp))

    group_summary = {}
    for g, st in by_group.items():
        gp, gr, gf = _prf(st["tp"], st["fp"], st["fn"])
        group_summary[g] = {
            "precision": round(gp, 4), "recall": round(gr, 4), "f1": round(gf, 4),
            "conclusions": st["conclusions"],
            "with_span_rate": round(st["with_span"] / st["conclusions"], 4) if st["conclusions"] else None,
        }

    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(f1, 4),
        "conclusion_with_span_rate": round(conclusions_with_span / conclusions, 4) if conclusions else 1.0,
        "conclusions": conclusions,
        "conclusions_with_span": conclusions_with_span,
        "span_iou_f1": round(if1, 4),
        "extraction_step1": {"precision": round(ep, 4), "recall": round(er, 4), "f1": round(ef1, 4)}
        if raw_extracted_by_doc is not None else None,
        "by_group": group_summary,
    }


def evaluate_indicator_retrieval(
    records: list[dict],
    bi_encoder: BiEncoder,
    store: MemoryIndicatorStore,
    framework_version: str,
    *,
    reranker: CrossEncoder | None = None,
    rerank_top_k: int = 8,
    rerank_weight: float = 0.75,
    indicator_language: str = "bilingual",
    splits: list[tuple[np.ndarray, np.ndarray]] | None = None,
    indicators_list: list[Indicator] | None = None,
    indicator_embs: np.ndarray | None = None,
    lexicon: tier0.Lexicon | None = None,
) -> dict[str, Any]:
    """Evaluate Step 2 semantic matching directly on the gold spans (each has a gold indicator code)."""
    span_texts: list[str] = []
    span_objs: list[CandidateSpan] = []
    span_doc_idx: list[int] = []
    gold_codes: list[str] = []
    gold_groups: list[str] = []
    for d_idx, record in enumerate(records):
        text = record.get("text") or ""
        for group in GROUPS:
            for sp in (record.get("gold") or {}).get(group, {}).get("spans") or []:
                code = sp.get("indicator")
                s, e = int(sp["start"]), int(sp["end"])
                snippet = text[s:e].strip()
                if code and snippet:
                    sec = sp.get("section") or "UNKNOWN"
                    cues = lexicon.kinds(snippet) if lexicon else {}
                    strong = sec not in lexicon.list_sections if lexicon else True
                    r_lvls = tier0._levels(cues, ("action" in cues) and strong) if (lexicon and cues) else {}
                    span_texts.append(snippet)
                    span_objs.append(CandidateSpan(
                        start=s, end=e, text=snippet, section=sec, source="gold",
                        strong=strong, cues=cues, cue_types=cue_types_for(cues),
                        rule_groups={g: lvl for g, lvl in r_lvls.items() if lvl > 0},
                    ))
                    span_doc_idx.append(d_idx)
                    gold_codes.append(code)
                    gold_groups.append(group)
    if not span_texts:
        return {"spans": 0}

    embs = bi_encoder.encode(span_texts, kind="query")
    retrieved = store.search_batch(framework_version, embs, top_k=max(rerank_top_k, 10))

    rerank_lookup: dict[tuple[int, int], float] = {}
    if reranker is not None:
        pairs = []
        keys = []
        for s_idx, (txt, hits) in enumerate(zip(span_texts, retrieved)):
            for h_idx, (ind, _) in enumerate(hits[:rerank_top_k]):
                pairs.append((txt, ind.render(indicator_language)))
                keys.append((s_idx, h_idx))
        scores = reranker.score(pairs)
        rerank_lookup = {k: float(v) for k, v in zip(keys, scores)}

    def _score_rankings(use_rerank: bool) -> dict[str, float]:
        r1 = r3 = r5 = grp1 = 0
        mrr = 0.0
        for s_idx, (hits, target, t_group) in enumerate(zip(retrieved, gold_codes, gold_groups)):
            ranked = []
            for h_idx, (ind, bi_s) in enumerate(hits):
                if use_rerank and (s_idx, h_idx) in rerank_lookup:
                    sc = rerank_weight * rerank_lookup[(s_idx, h_idx)] + (1.0 - rerank_weight) * max(0.0, bi_s)
                else:
                    sc = bi_s
                ranked.append((ind, sc))
            ranked.sort(key=lambda x: x[1], reverse=True)
            codes = [ind.code for ind, _ in ranked]
            if codes and codes[0] == target:
                r1 += 1
            if target in codes[:3]:
                r3 += 1
            if target in codes[:5]:
                r5 += 1
            if ranked and ranked[0][0].group == t_group:
                grp1 += 1
            if target in codes:
                mrr += 1.0 / (codes.index(target) + 1)
        n = len(span_texts)
        return {
            "recall_at_1": round(r1 / n, 4),
            "recall_at_3": round(r3 / n, 4),
            "recall_at_5": round(r5 / n, 4),
            "mrr": round(mrr / n, 4),
            "group_acc_at_1": round(grp1 / n, 4),
        }

    out: dict[str, Any] = {"spans": len(span_texts), "bi_encoder": _score_rankings(False)}
    if reranker is not None:
        out["bi_plus_reranker"] = _score_rankings(True)

    # OOF supervised indicator ranking on the same gold spans (strictly fit on train_idx docs per fold).
    if splits is not None and indicators_list is not None and indicator_embs is not None:
        code_to_idx = {ind.code: i for i, ind in enumerate(indicators_list)}
        doc_arr = np.array(span_doc_idx)
        r1 = r3 = r5 = grp1 = 0
        mrr = 0.0
        n_eval = 0
        for train_docs, test_docs in splits:
            tr_mask = np.isin(doc_arr, train_docs)
            te_mask = np.isin(doc_arr, test_docs)
            tr_idx = np.where(tr_mask)[0]
            te_idx = np.where(te_mask)[0]
            if len(tr_idx) == 0 or len(te_idx) == 0:
                continue
            y_grp = np.zeros((len(tr_idx), len(GROUPS)), dtype=int)
            y_ind = []
            for k, si in enumerate(tr_idx):
                y_grp[k, GROUPS.index(gold_groups[si])] = 1
                y_ind.append(code_to_idx.get(gold_codes[si]))
            matcher = SupervisedIndicatorMatcher(indicators_list, indicator_embs)
            matcher.fit([span_objs[si] for si in tr_idx], embs[tr_idx], y_grp, y_ind)

            X_te, cos_te = matcher._features([span_objs[si] for si in te_idx], embs[te_idx])
            g_probs = np.zeros((len(te_idx), len(GROUPS)), dtype=np.float32)
            for gi, g in enumerate(GROUPS):
                kind, mod = matcher._group_models.get(g, ("constant", 0.0))
                g_probs[:, gi] = float(mod) if kind == "constant" else mod.predict_proba(X_te)[:, 1]
            ind_probs = np.zeros((len(te_idx), len(indicators_list)), dtype=np.float32)
            if matcher._ind_clf is not None and len(matcher._ind_classes) > 0:
                ind_probs[:, matcher._ind_classes] = matcher._ind_clf.predict_proba(X_te)

            for k, si in enumerate(te_idx):
                scored = []
                for idx_i, ind in enumerate(indicators_list):
                    gi = GROUPS.index(ind.group)
                    sc = float(g_probs[k, gi]) * (0.65 * float(ind_probs[k, idx_i]) + 0.35 * max(0.0, float(cos_te[k, idx_i])))
                    scored.append((ind, sc))
                scored.sort(key=lambda x: x[1], reverse=True)
                codes = [ind.code for ind, _ in scored]
                target, t_group = gold_codes[si], gold_groups[si]
                if codes[0] == target:
                    r1 += 1
                if target in codes[:3]:
                    r3 += 1
                if target in codes[:5]:
                    r5 += 1
                if scored[0][0].group == t_group:
                    grp1 += 1
                if target in codes:
                    mrr += 1.0 / (codes.index(target) + 1)
                n_eval += 1
        if n_eval:
            out["bi_plus_supervised_oof"] = {
                "recall_at_1": round(r1 / n_eval, 4),
                "recall_at_3": round(r3 / n_eval, 4),
                "recall_at_5": round(r5 / n_eval, 4),
                "mrr": round(mrr / n_eval, 4),
                "group_acc_at_1": round(grp1 / n_eval, 4),
            }
    return out


# --- Fold-internal threshold tuning (strictly leak-free on training fold) ---

def _tune_thresholds(
    train_matches: list[list],
    train_spans: list[list[CandidateSpan]],
    train_labels: np.ndarray,
    indicators: list[Indicator],
    base_params: dict[str, Any],
    learnable: tuple[str, ...],
    quantiles: list[float],
) -> dict[str, Any]:
    """Select encoder-scale-invariant (t1, t2, t3) thresholds on the training fold maximizing learnable macro-F1."""
    all_scores = np.array([m.effective_score for ml in train_matches for m in ml if m.effective_score > 0], dtype=float)
    if len(all_scores) == 0:
        return dict(base_params)

    spread = max(0.05, float(np.quantile(all_scores, 0.95) - np.quantile(all_scores, 0.50)))
    cand_t1s = sorted({round(float(np.quantile(all_scores, q)), 4) for q in quantiles if 0.0 < q < 1.0})
    if not cand_t1s:
        return dict(base_params)

    best_params = dict(base_params)
    best_score = -1.0
    for t1 in cand_t1s:
        for gap_mult in (0.35, 0.70):
            gap = spread * gap_mult
            t2 = min(0.98, t1 + gap)
            t3 = min(0.99, t2 + gap)
            cand = {
                **base_params,
                "match_threshold": t1,
                "level_thresholds": {1: t1, 2: t2, 3: t3},
            }
            preds = np.zeros_like(train_labels)
            for i, (m_list, s_list) in enumerate(zip(train_matches, train_spans)):
                filtered = [m for m in m_list if m.effective_score >= t1]
                inferred = infer_levels(filtered, indicators, s_list, params=cand)
                preds[i] = [inferred[g]["level"] for g in GROUPS]
            score = metrics.summary(train_labels, preds, learnable)["macro_f1_learnable"]
            if score > best_score:
                best_score = score
                best_params = cand
    return best_params


# --- Stratified HTML expert review worksheet for Table 3.7 ---

def build_review_worksheet(
    records: list[dict],
    predictions: list[dict[str, dict[str, Any]]],
    indicators: list[Indicator],
    *,
    sample_size: int = 48,
    seed: int = 2026,
    variant_name: str = "branch_e",
) -> tuple[str, list[dict[str, Any]]]:
    """Generate a self-contained HTML review worksheet for expert evaluation of evidence validity."""
    ind_map = {ind.code: ind for ind in indicators}
    rng = np.random.default_rng(seed)

    # Collect all predicted evidence items across documents.
    pool_by_group: dict[str, list[dict[str, Any]]] = {g: [] for g in GROUPS}
    for record, pred in zip(records, predictions):
        text = record.get("text") or ""
        lang = (record.get("languages") or {}).get("primary") or "und"
        for group in GROUPS:
            entry = pred[group]
            if entry["level"] == 0 or not entry["spans"]:
                continue
            for sp in entry["spans"][:2]:  # cap per (doc, group) so one CV does not dominate
                s, e = int(sp["start"]), int(sp["end"])
                ctx_s, ctx_e = max(0, s - 160), min(len(text), e + 160)
                ind = ind_map.get(sp["indicator"])
                pool_by_group[group].append({
                    "item_id": f"{record['id']}:{group}:{s}:{e}",
                    "doc_id": record["id"],
                    "language": lang,
                    "group": group,
                    "group_vi": GROUP_NAMES_VI[group],
                    "predicted_level": int(entry["level"]),
                    "indicator": sp["indicator"],
                    "indicator_vi": ind.text_vi if ind else "",
                    "indicator_en": ind.text_en if ind else "",
                    "score": sp.get("score"),
                    "section": sp.get("section"),
                    "source": sp.get("source"),
                    "quote": text[s:e],
                    "context_before": text[ctx_s:s],
                    "context_after": text[e:ctx_e],
                })

    active_groups = [g for g in GROUPS if pool_by_group[g]]
    selected: list[dict[str, Any]] = []
    if active_groups:
        per_group = max(1, sample_size // len(active_groups))
        leftover: list[dict[str, Any]] = []
        for g in active_groups:
            items = list(pool_by_group[g])
            order = rng.permutation(len(items))
            chosen = [items[int(i)] for i in order[:per_group]]
            rest = [items[int(i)] for i in order[per_group:]]
            selected.extend(chosen)
            leftover.extend(rest)
        if len(selected) < sample_size and leftover:
            extra_order = rng.permutation(len(leftover))
            selected.extend(leftover[int(i)] for i in extra_order[:sample_size - len(selected)])
        selected = selected[:sample_size]
        # Shuffle final presentation order so reviewer does not see grouped blocks.
        final_order = rng.permutation(len(selected))
        selected = [selected[int(i)] for i in final_order]

    cards = []
    for idx, item in enumerate(selected, 1):
        cards.append(f"""
        <div class="card" data-id="{html.escape(item['item_id'])}">
          <div class="meta">
            <strong>#{idx}</strong> · <span class="badge">{html.escape(item['group_vi'])} (Mức {item['predicted_level']})</span>
            · Chỉ báo: <code>{html.escape(item['indicator'])}</code>
            · Section: <code>{html.escape(str(item['section']))}</code>
            · Nguồn span: <code>{html.escape(str(item['source']))}</code>
            · Điểm: <code>{item['score']}</code>
          </div>
          <div class="indicator">
            <strong>Mô tả chỉ báo:</strong> {html.escape(item['indicator_vi'])} <em>({html.escape(item['indicator_en'])})</em>
          </div>
          <div class="context">
            …{html.escape(item['context_before'])}<mark>{html.escape(item['quote'])}</mark>{html.escape(item['context_after'])}…
          </div>
          <div class="controls">
            <label><input type="radio" name="v_{idx}" value="accept"> Chấp nhận (bằng chứng hợp lý, đúng chỉ báo/mức)</label>
            <label><input type="radio" name="v_{idx}" value="partial"> Một phần (có bằng chứng nhưng lệch nhẹ chỉ báo/mức)</label>
            <label><input type="radio" name="v_{idx}" value="reject"> Không hợp lý (nhiễu, liệt kê công cụ, hoặc sai)</label>
            <input type="text" class="note" placeholder="Ghi chú ngắn (tùy chọn)">
          </div>
        </div>""")

    page = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Đánh giá định tính bằng chứng Nhánh E ({html.escape(variant_name)})</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 24px auto; padding: 0 16px; color: #1e293b; }}
  h1 {{ font-size: 1.4rem; }}
  .summary {{ background: #f1f5f9; padding: 12px 16px; border-radius: 8px; margin-bottom: 18px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px 16px; margin-bottom: 14px; background: #fff; }}
  .meta {{ font-size: 0.9rem; margin-bottom: 6px; color: #475569; }}
  .badge {{ background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 999px; font-weight: 600; }}
  .indicator {{ margin: 6px 0; font-size: 0.95rem; }}
  .context {{ background: #f8fafc; border-left: 3px solid #94a3b8; padding: 10px 12px; white-space: pre-wrap; font-size: 0.92rem; line-height: 1.5; margin: 8px 0; }}
  mark {{ background: #fef08a; padding: 1px 3px; border-radius: 3px; font-weight: 600; }}
  .controls {{ display: flex; flex-direction: column; gap: 6px; margin-top: 10px; font-size: 0.92rem; }}
  .note {{ padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 4px; width: 100%; box-sizing: border-box; }}
  button {{ background: #0f172a; color: #fff; border: none; padding: 10px 18px; border-radius: 6px; cursor: pointer; font-size: 0.95rem; margin-right: 8px; }}
  button.secondary {{ background: #2563eb; }}
  .bar {{ position: sticky; bottom: 0; background: #ffffff; border-top: 1px solid #cbd5e1; padding: 12px 0; margin-top: 24px; display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  #jsonOut {{ width: 100%; height: 220px; margin-top: 12px; font-family: ui-monospace, monospace; font-size: 0.82rem; display: none; box-sizing: border-box; }}
  #status {{ margin-left: 8px; font-weight: 600; color: #0f172a; }}
</style>
</head>
<body>
<h1>Phiếu đánh giá chuyên gia — Chất lượng bằng chứng Nhánh E ({html.escape(variant_name)})</h1>
<div class="summary">
  Mẫu phân tầng gồm <strong>{len(selected)}</strong> bằng chứng (seed={seed}). Tiến độ được <strong>tự động lưu</strong> trong trình duyệt.
  Chấm xong bấm <strong>Xuất / Hiện JSON</strong> (vừa tải file vừa hiện khung JSON để copy phòng khi trình duyệt chặn tải).
</div>
{"".join(cards)}
<div class="bar">
  <button id="exportBtn">Xuất file JSON</button>
  <button id="copyBtn" class="secondary">Copy &amp; Hiện JSON</button>
  <span id="status">Đã chấm 0/{len(selected)} mục.</span>
</div>
<textarea id="jsonOut" readonly></textarea>
<script>
const ITEMS = {json.dumps(selected, ensure_ascii=False)};
const STORAGE_KEY = 'cv_branch_e_review_' + {json.dumps(variant_name)} + '_' + {seed};

function collect() {{
  const cards = document.querySelectorAll('.card');
  const ratings = [];
  let rated = 0;
  cards.forEach((card, i) => {{
    const checked = card.querySelector('input[type=radio]:checked');
    const note = card.querySelector('.note').value.trim();
    if (checked) rated++;
    ratings.push({{
      item_id: card.dataset.id,
      group: ITEMS[i].group,
      indicator: ITEMS[i].indicator,
      predicted_level: ITEMS[i].predicted_level,
      verdict: checked ? checked.value : null,
      note
    }});
  }});
  return {{
    rated,
    payload: {{variant: {json.dumps(variant_name)}, seed: {seed}, ratings}}
  }};
}}

function saveLocal() {{
  const {{rated, payload}} = collect();
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(payload.ratings)); }} catch (e) {{}}
  document.getElementById('status').textContent = `Đã chấm ${{rated}}/${{ITEMS.length}} mục (đã tự lưu).`;
}}

function restoreLocal() {{
  try {{
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    const byId = Object.fromEntries(saved.map(r => [r.item_id, r]));
    document.querySelectorAll('.card').forEach(card => {{
      const entry = byId[card.dataset.id];
      if (!entry) return;
      if (entry.verdict) {{
        const radio = card.querySelector(`input[type=radio][value="${{entry.verdict}}"]`);
        if (radio) radio.checked = true;
      }}
      if (entry.note) card.querySelector('.note').value = entry.note;
    }});
  }} catch (e) {{}}
  saveLocal();
}}

document.querySelectorAll('.card input').forEach(el => el.addEventListener('change', saveLocal));
document.querySelectorAll('.card .note').forEach(el => el.addEventListener('input', saveLocal));
restoreLocal();

function renderJson() {{
  const {{rated, payload}} = collect();
  const text = JSON.stringify(payload, null, 2);
  const box = document.getElementById('jsonOut');
  box.style.display = 'block';
  box.value = text;
  box.scrollIntoView({{behavior: 'smooth'}});
  document.getElementById('status').textContent =
    rated < ITEMS.length ? `Còn ${{ITEMS.length - rated}} mục chưa chọn — đã hiện JSON bên dưới.` : `Hoàn tất ${{rated}}/${{ITEMS.length}} mục!`;
  return text;
}}

document.getElementById('copyBtn').addEventListener('click', () => {{
  const text = renderJson();
  const box = document.getElementById('jsonOut');
  box.select();
  try {{ navigator.clipboard.writeText(text); }} catch (e) {{}}
  try {{ document.execCommand('copy'); }} catch (e) {{}}
}});

document.getElementById('exportBtn').addEventListener('click', () => {{
  const text = renderJson();
  const blob = new Blob([text], {{type: 'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'evidence-review.json';
  document.body.appendChild(a);
  a.click();
  a.remove();
}});
</script>
</body>
</html>
"""
    return page, selected


def wilson_interval(k: int, n: int, z: float = 1.959963984540054) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def score_review(review_path: Path) -> dict[str, Any]:
    data = json.loads(review_path.read_text(encoding="utf-8"))
    ratings = [r for r in data.get("ratings") or [] if r.get("verdict") in ("accept", "partial", "reject")]
    n = len(ratings)
    accepted = sum(1 for r in ratings if r["verdict"] == "accept")
    partial = sum(1 for r in ratings if r["verdict"] == "partial")
    rejected = sum(1 for r in ratings if r["verdict"] == "reject")
    return {
        "rated": n,
        "accepted": accepted,
        "partial": partial,
        "rejected": rejected,
        "strict_acceptance_rate": round(accepted / n, 4) if n else None,
        "strict_ci95": wilson_interval(accepted, n) if n else None,
        "lenient_acceptance_rate": round((accepted + partial) / n, 4) if n else None,
        "lenient_ci95": wilson_interval(accepted + partial, n) if n else None,
    }


# --- Table 3.7 formatting ---

def table_3_7(result: dict, primary_variant: str) -> str:
    ev = result["variants"][primary_variant]["evidence"]
    lvl = result["models"][primary_variant]["metrics"]
    ci = result["models"][primary_variant]["ci95"]
    expert = result.get("expert_review")
    if expert and expert.get("strict_acceptance_rate") is not None:
        rate = f"{expert['strict_acceptance_rate'] * 100:.1f}% (n={expert['rated']}, CI 95%: {expert['strict_ci95'][0]*100:.1f}–{expert['strict_ci95'][1]*100:.1f}%)"
    else:
        rate = "[Cập nhật sau khi chấm phiếu evidence-review-worksheet.html]"
    lines = [
        "| Chỉ số | Kết quả |",
        "|---|---|",
        f"| Precision span | {ev['precision']:.2f} |",
        f"| Recall span | {ev['recall']:.2f} |",
        f"| F1 span | {ev['f1']:.2f} |",
        f"| Tỷ lệ kết luận có ≥1 span | {ev['conclusion_with_span_rate'] * 100:.1f}% ({ev['conclusions_with_span']}/{ev['conclusions']}) |",
        f"| Macro-F1 suy mức từ nhánh E (7 nhóm) | {lvl['macro_f1']['mean']:.2f} ± {lvl['macro_f1']['sd']:.2f} ({ci['macro_f1'][0]:.2f}–{ci['macro_f1'][1]:.2f}) |",
        f"| Macro-F1 suy mức từ nhánh E (5 nhóm học được) | {lvl['macro_f1_learnable']['mean']:.2f} ± {lvl['macro_f1_learnable']['sd']:.2f} ({ci['macro_f1_learnable'][0]:.2f}–{ci['macro_f1_learnable'][1]:.2f}) |",
        f"| Tỷ lệ bằng chứng được chuyên gia chấp nhận | {rate} |",
        "",
        f"- Cấu hình chính: `{primary_variant}` trên {result['documents']} CV phát triển ({result['dataset']}); tập test khóa chưa được mở.",
        "- Precision/Recall/F1 span đo theo chồng lấn token so với gold spans cùng nhóm (cùng định nghĩa với IAA ở Phase 4).",
    ]
    return "\n".join(lines) + "\n"


# --- Main runner ---

def _gold_span_records(records: list[dict], lexicon: tier0.Lexicon) -> list[list[tuple[CandidateSpan, str, str]]]:
    """Per document, list of (CandidateSpan, group, indicator_code) for every gold span."""
    out = []
    for rec in records:
        text = rec.get("text") or ""
        items = []
        for g in GROUPS:
            for sp in (rec.get("gold") or {}).get(g, {}).get("spans") or []:
                s, e = int(sp["start"]), int(sp["end"])
                snippet = text[s:e].strip()
                code = sp.get("indicator")
                if not snippet or not code:
                    continue
                sec = sp.get("section") or "UNKNOWN"
                cues = lexicon.kinds(snippet)
                strong = sec not in lexicon.list_sections
                r_lvls = tier0._levels(cues, ("action" in cues) and strong) if cues else {}
                items.append((
                    CandidateSpan(
                        start=s, end=e, text=snippet, section=sec, source="gold",
                        strong=strong, cues=cues, cue_types=cue_types_for(cues),
                        rule_groups={grp: lvl for grp, lvl in r_lvls.items() if lvl > 0},
                    ),
                    g,
                    code,
                ))
        out.append(items)
    return out


def _fit_fold_supervised_matcher(
    train_idx: np.ndarray,
    gold_per_doc: list[list[tuple[CandidateSpan, str, str]]],
    doc_spans: list[list[CandidateSpan]],
    text_to_vec: dict[str, np.ndarray],
    indicators: list[Indicator],
    indicator_embs: np.ndarray,
    *,
    C: float = 1.0,
) -> SupervisedIndicatorMatcher:
    """Fit SupervisedIndicatorMatcher strictly on training-fold gold spans + negative extracted spans."""
    code_to_idx = {ind.code: i for i, ind in enumerate(indicators)}
    train_spans: list[CandidateSpan] = []
    train_vecs: list[np.ndarray] = []
    group_rows: list[list[int]] = []
    ind_targets: list[int | None] = []

    for doc_pos in train_idx:
        idx = int(doc_pos)
        g_items = gold_per_doc[idx]
        g_intervals = [(sp.start, sp.end) for sp, _, _ in g_items]

        # Positive examples from gold spans (exact expert/gold supervision).
        for sp, grp, code in g_items:
            vec = text_to_vec.get(sp.text)
            if vec is None:
                continue
            train_spans.append(sp)
            train_vecs.append(vec)
            row = [0] * len(GROUPS)
            row[GROUPS.index(grp)] = 1
            group_rows.append(row)
            ind_targets.append(code_to_idx.get(code))

        # Hard negatives + overlapping extracted positives so the matcher adapts to Step 1 boundaries.
        for sp in doc_spans[idx]:
            vec = text_to_vec.get(sp.text)
            if vec is None:
                continue
            overlaps = [(span_iou((sp.start, sp.end), (gsp.start, gsp.end)), grp, code)
                        for gsp, grp, code in g_items]
            max_ov = max((o[0] for o in overlaps), default=0.0)
            if max_ov < 0.2:
                # Clear negative span -> teaches the matcher to reject non-evidence & shortcuts.
                train_spans.append(sp)
                train_vecs.append(vec)
                group_rows.append([0] * len(GROUPS))
                ind_targets.append(None)
            elif max_ov >= 0.45:
                row = [0] * len(GROUPS)
                best_code = None
                best_ov = 0.0
                for ov, grp, code in overlaps:
                    if ov >= 0.45:
                        row[GROUPS.index(grp)] = 1
                        if ov > best_ov:
                            best_ov, best_code = ov, code
                train_spans.append(sp)
                train_vecs.append(vec)
                group_rows.append(row)
                ind_targets.append(code_to_idx.get(best_code) if best_code else None)

    matcher = SupervisedIndicatorMatcher(indicators, indicator_embs, C=C)
    if train_spans:
        matcher.fit(train_spans, np.vstack(train_vecs), np.array(group_rows, dtype=int), ind_targets)
    return matcher


def run_branch_e(
    dev: DevSet,
    config: dict,
    *,
    run_dir: Path,
    bio_encoders: dict[str, tier2.Encoder] | None = None,
    bi_encoders: dict[str, BiEncoder] | None = None,
    rerankers: dict[str, CrossEncoder] | None = None,
    reuse_bio_from: Path | None = None,
    device: torch.device | None = None,
) -> dict:
    """Execute Branch E variants over repeated stratified group k-fold with fold-level caching/resume."""
    device = device or tier2.pick_device()
    lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
    framework = from_seed(baselines._path(config["framework"]["seed"]))
    indicators = catalog(framework)
    fw_version = framework["version"]
    ev_cfg = config["evaluation"]
    learnable = tuple(ev_cfg["learnable_groups"])
    splits = repeated_folds(dev.labels, dev.groups, ev_cfg["folds"], ev_cfg["seeds"])
    f_hash = fold_sha256(splits, dev.ids)

    # Precompute rule spans and gold spans once per document.
    include_weak = bool(config["branch_e"].get("include_weak_rule_spans", True))
    doc_rule_spans = [rule_spans(rec, lexicon, include_weak=include_weak) for rec in dev.records]
    gold_per_doc = _gold_span_records(dev.records, lexicon)

    # Step 1 BIO out-of-fold span extraction per configured BIO encoder (with fold-level checkpointing).
    bio_cfg = config["branch_e"].get("bio") or {}
    bio_specs = bio_cfg.get("encoders") or {}
    bio_train_cfg = bio_cfg.get("training") or {}
    min_span_chars = int(bio_train_cfg.get("min_span_chars", 20))
    min_span_words = int(bio_train_cfg.get("min_span_words", 3))
    bio_oof: dict[str, list[list[list[CandidateSpan]]]] = {}
    bio_stats: dict[str, dict[str, Any]] = {}

    folds_dir = run_dir / "folds"
    folds_dir.mkdir(parents=True, exist_ok=True)
    reuse_folds_dir = (reuse_bio_from / "folds") if reuse_bio_from is not None else None

    for enc_name, enc_spec in bio_specs.items():
        n_repeats = int(enc_spec.get("repeats") or len(ev_cfg["seeds"]))
        # Check whether all required folds are already cached (either locally or in reuse_bio_from).
        all_cached = all(
            (folds_dir / f"bio_{enc_name}_s{ev_cfg['seeds'][r]}_f{f_idx}.json").exists()
            or (reuse_folds_dir is not None and (reuse_folds_dir / f"bio_{enc_name}_s{ev_cfg['seeds'][r]}_f{f_idx}.json").exists())
            for r in range(n_repeats)
            for f_idx in range(len(splits[r]))
        )
        encoder = None
        doc_windows = None
        pad = 0
        if not all_cached:
            encoder = (bio_encoders or {}).get(enc_name) or tier2.load_encoder(enc_name, enc_spec)
            max_len = int(enc_spec.get("max_length", 256))
            max_win = int(bio_train_cfg.get("max_windows", 16))
            doc_windows = [tokenize_for_bio(rec, encoder, max_len, max_win) for rec in dev.records]
            _, _, pad = encoder.special

        per_repeat_spans: list[list[list[CandidateSpan]]] = []
        fold_times: list[float] = []

        for r in range(n_repeats):
            seed = ev_cfg["seeds"][r]
            repeat_spans: list[list[CandidateSpan]] = [[] for _ in dev.records]
            for f_idx, (train_idx, test_idx) in enumerate(splits[r]):
                fname = f"bio_{enc_name}_s{seed}_f{f_idx}.json"
                cache_path = folds_dir / fname
                src_path = cache_path if cache_path.exists() else (
                    (reuse_folds_dir / fname) if reuse_folds_dir is not None and (reuse_folds_dir / fname).exists() else None
                )
                if src_path is not None:
                    saved = json.loads(src_path.read_text(encoding="utf-8"))
                    if saved.get("ids") != [dev.ids[i] for i in test_idx]:
                        raise ValueError(f"{src_path} holds other documents than fold {f_idx}")
                    for doc_pos, raw_list in zip(test_idx, saved["spans"]):
                        loaded_sp = [CandidateSpan(**item) for item in raw_list]
                        repeat_spans[int(doc_pos)] = filter_spans(loaded_sp, min_chars=min_span_chars, min_words=min_span_words)
                    fold_times.append(float(saved.get("seconds", 0.0)))
                    continue

                assert encoder is not None and doc_windows is not None
                t0 = time.perf_counter()
                tier2.seed_everything(seed * 100 + f_idx)
                stop_splits = folds(dev.labels[train_idx], dev.groups[train_idx],
                                    min(int(bio_train_cfg.get("stop_folds", 7)), max(2, len(train_idx) // 4)),
                                    seed + f_idx)
                fit_rel, stop_rel = stop_splits[0]
                fit_idx, stop_idx = train_idx[fit_rel], train_idx[stop_rel]

                if device.type == "cuda":
                    torch.cuda.reset_peak_memory_stats()
                model = BioModel(encoder.build(), dropout=float(bio_train_cfg.get("dropout", 0.1))).to(device)
                hist = fine_tune_bio(model, doc_windows, fit_idx, stop_idx, bio_train_cfg, pad, device, seed + f_idx)
                probs = predict_bio_windows(model, doc_windows, test_idx, pad, device,
                                            batch_windows=int(bio_train_cfg.get("batch_windows", 16)))
                elapsed = round(time.perf_counter() - t0, 2)
                fold_times.append(elapsed)

                serialized_spans = []
                for doc_pos in test_idx:
                    spans_doc = decode_bio_spans(
                        dev.records[int(doc_pos)],
                        doc_windows[int(doc_pos)],
                        probs[int(doc_pos)],
                        lexicon,
                        prob_threshold=float(bio_train_cfg.get("prob_threshold", 0.5)),
                        min_chars=min_span_chars,
                        min_words=min_span_words,
                    )
                    repeat_spans[int(doc_pos)] = spans_doc
                    serialized_spans.append([s.__dict__ for s in spans_doc])

                cache_path.write_text(json.dumps({
                    "ids": [dev.ids[i] for i in test_idx],
                    "spans": serialized_spans,
                    "epochs": hist["epochs"],
                    "best_epoch": hist["best_epoch"],
                    "stop_loss": hist["stop_loss"],
                    "seconds": elapsed,
                    "gpu_memory_gb": tier2._gpu_memory_gb(device),
                }, ensure_ascii=False), encoding="utf-8")

                del model
                gc.collect()
                if device.type == "cuda":
                    torch.cuda.empty_cache()

            per_repeat_spans.append(repeat_spans)
        bio_oof[enc_name] = per_repeat_spans
        bio_stats[enc_name] = {
            "repeats": n_repeats,
            "reused_from": str(reuse_bio_from.name) if reuse_bio_from is not None and all_cached else None,
            "min_span_chars": min_span_chars,
            "min_span_words": min_span_words,
            "mean_fold_seconds": round(float(np.mean(fold_times)), 2) if fold_times else 0.0,
        }

    # Step 2: Load bi-encoders, index indicators, evaluate gold indicator retrieval, and match spans per variant.
    be_cfg = config["branch_e"]
    bi_specs = be_cfg.get("bi_encoders") or {}
    rr_specs = be_cfg.get("rerankers") or {}
    default_ind_lang = be_cfg.get("indicator_language", "bilingual")
    base_match = {**DEFAULT_MATCH_PARAMS, **(be_cfg.get("matching") or {})}
    tune_quantiles = [float(x) for x in be_cfg.get("threshold_quantiles", [0.30, 0.45, 0.60, 0.72, 0.82, 0.90])]

    loaded_bi: dict[str, BiEncoder] = {}
    bi_langs: dict[str, str] = {}
    stores: dict[str, MemoryIndicatorStore] = {}
    indicator_embs: dict[str, np.ndarray] = {}
    loaded_rr: dict[str, CrossEncoder] = {}
    retrieval_eval: dict[str, dict[str, Any]] = {}
    # Cache text -> embedding per bi-encoder across all variants for speed.
    text_embed_cache: dict[str, dict[str, np.ndarray]] = {}

    for rr_name, rr_spec in rr_specs.items():
        loaded_rr[rr_name] = (rerankers or {}).get(rr_name) or CrossEncoder.from_spec(rr_name, rr_spec, device=device)

    for bi_name, bi_spec in bi_specs.items():
        bi = (bi_encoders or {}).get(bi_name) or BiEncoder.from_spec(bi_name, bi_spec, device=device)
        lang_i = bi_spec.get("indicator_language", default_ind_lang)
        loaded_bi[bi_name] = bi
        bi_langs[bi_name] = lang_i
        text_embed_cache[bi_name] = {}
        ind_texts = [ind.render(lang_i) for ind in indicators]
        embs = bi.encode(ind_texts, kind="passage")
        store = MemoryIndicatorStore()
        store.upsert(fw_version, indicators, embs)
        stores[bi_name] = store
        indicator_embs[bi_name] = embs
        first_rr = next(iter(loaded_rr.values()), None)
        retrieval_eval[bi_name] = evaluate_indicator_retrieval(
            dev.records, bi, store, fw_version,
            reranker=first_rr,
            rerank_top_k=int(base_match["rerank_top_k"]),
            rerank_weight=float(base_match["rerank_weight"]),
            indicator_language=default_ind_lang,
            splits=splits[0],
            indicators_list=indicators,
            indicator_embs=embs,
            lexicon=lexicon,
        )

    def _embed_texts(bi_name: str, texts: list[str]) -> dict[str, np.ndarray]:
        cache = text_embed_cache[bi_name]
        missing = sorted({t for t in texts if t and t not in cache})
        if missing:
            vecs = loaded_bi[bi_name].encode(missing, kind="query")
            for t, v in zip(missing, vecs):
                cache[t] = v
        return cache

    # Evaluate Tier 0 as baseline reference (consistent with Phase 5 & Phase 6).
    t0_levels, t0_conf = tier0.predict(dev.records, lexicon)
    models_eval: dict[str, dict[str, Any]] = {
        "tier0": {"levels": np.array([t0_levels]), "confidence": np.array([t0_conf]), "params": None},
    }
    variants_detail: dict[str, dict[str, Any]] = {}
    pred_rows: list[dict[str, Any]] = []
    primary_variant = be_cfg["primary_variant"]
    primary_doc_outputs: list[dict[str, dict[str, Any]]] | None = None

    for v_name, v_spec in be_cfg["variants"].items():
        t_start = time.perf_counter()
        extractor = v_spec.get("extractor", "hybrid")  # "rule", "bio", "hybrid"
        matcher_kind = v_spec.get("matcher", "zero_shot")  # "zero_shot" or "supervised"
        bio_name = v_spec.get("bio_encoder")
        bi_name = v_spec["bi_encoder"]
        rr_name = v_spec.get("reranker")
        v_params = {**base_match, **(v_spec.get("matching") or {})}
        loose_params = {**v_params, "match_threshold": 0.0}

        store = stores[bi_name]
        rr = loaded_rr.get(rr_name) if rr_name else None

        n_repeats = 1 if (extractor == "rule" and matcher_kind == "zero_shot") else (
            len(ev_cfg["seeds"]) if extractor == "rule" else len(bio_oof[bio_name])
        )
        all_levels = np.zeros((n_repeats, len(dev.records), len(GROUPS)), dtype=int)
        all_conf = np.zeros((n_repeats, len(dev.records), len(GROUPS)), dtype=float)
        ev_metrics_per_repeat = []
        chosen_thresholds: list[float] = []
        first_repeat_outputs: list[dict[str, dict[str, Any]]] = []

        for r in range(n_repeats):
            if extractor == "rule":
                doc_spans = doc_rule_spans
            elif extractor == "bio":
                doc_spans = bio_oof[bio_name][r]
            else:
                doc_spans = [merge_candidate_spans(b, rl) for b, rl in zip(bio_oof[bio_name][r], doc_rule_spans)]

            needed = [sp.text for spans in doc_spans for sp in spans]
            if matcher_kind == "supervised":
                needed += [sp.text for items in gold_per_doc for sp, _, _ in items]
            text_to_vec = _embed_texts(bi_name, needed)

            repeat_outputs: list[dict[str, dict[str, Any]]] = [{} for _ in dev.records]
            fold_splits = splits[r] if r < len(splits) else splits[0]

            if matcher_kind == "supervised":
                sup_C = float(v_spec.get("supervised_C", 1.0))
                for train_idx, test_idx in fold_splits:
                    sup = _fit_fold_supervised_matcher(
                        train_idx, gold_per_doc, doc_spans, text_to_vec,
                        indicators, indicator_embs[bi_name], C=sup_C,
                    )
                    # Tune threshold on train_idx using supervised probabilities.
                    tr_matches = [
                        sup.match(doc_spans[int(i)], np.vstack([text_to_vec[sp.text] for sp in doc_spans[int(i)]]),
                                  params=loose_params) if doc_spans[int(i)] else []
                        for i in train_idx
                    ]
                    tuned = _tune_thresholds(
                        tr_matches, [doc_spans[int(i)] for i in train_idx], dev.labels[train_idx],
                        indicators, v_params, learnable, tune_quantiles,
                    ) if tune_quantiles else v_params
                    chosen_thresholds.append(round(float(tuned["match_threshold"]), 4))

                    for doc_pos in test_idx:
                        idx = int(doc_pos)
                        spans_i = doc_spans[idx]
                        if spans_i:
                            s_embs = np.vstack([text_to_vec[sp.text] for sp in spans_i])
                            m_list = sup.match(spans_i, s_embs, params=tuned)
                        else:
                            m_list = []
                        inferred = infer_levels(m_list, indicators, spans_i, params=tuned)
                        repeat_outputs[idx] = inferred
                        for g_i, g in enumerate(GROUPS):
                            all_levels[r, idx, g_i] = inferred[g]["level"]
                            all_conf[r, idx, g_i] = inferred[g]["confidence"]
            else:
                doc_matches: list[list] = []
                for spans in doc_spans:
                    if not spans:
                        doc_matches.append([])
                        continue
                    s_embs = np.vstack([text_to_vec[sp.text] for sp in spans])
                    doc_matches.append(match_spans(spans, s_embs, store, fw_version, reranker=rr,
                                                   params=loose_params, indicator_language=default_ind_lang))

                for train_idx, test_idx in fold_splits:
                    tuned = _tune_thresholds(
                        [doc_matches[int(i)] for i in train_idx],
                        [doc_spans[int(i)] for i in train_idx],
                        dev.labels[train_idx],
                        indicators,
                        v_params,
                        learnable,
                        tune_quantiles,
                    ) if tune_quantiles else v_params
                    chosen_thresholds.append(round(float(tuned["match_threshold"]), 4))
                    for doc_pos in test_idx:
                        idx = int(doc_pos)
                        filtered = [m for m in doc_matches[idx] if m.effective_score >= tuned["match_threshold"]]
                        inferred = infer_levels(filtered, indicators, doc_spans[idx], params=tuned)
                        repeat_outputs[idx] = inferred
                        for g_i, g in enumerate(GROUPS):
                            all_levels[r, idx, g_i] = inferred[g]["level"]
                            all_conf[r, idx, g_i] = inferred[g]["confidence"]

            ev_metrics_per_repeat.append(evaluate_spans(
                dev.records,
                [{g: repeat_outputs[i][g]["spans"] for g in GROUPS} for i in range(len(dev.records))],
                all_levels[r],
                raw_extracted_by_doc=doc_spans,
            ))
            if r == 0:
                first_repeat_outputs = repeat_outputs

            for idx, rec in enumerate(dev.records):
                pred_rows.append({
                    "model": v_name,
                    "repeat": r,
                    "seed": ev_cfg["seeds"][r],
                    "id": rec["id"],
                    "levels": {g: int(all_levels[r, idx, g_i]) for g_i, g in enumerate(GROUPS)},
                    "confidence": {g: round(float(all_conf[r, idx, g_i]), 4) for g_i, g in enumerate(GROUPS)},
                    "spans": {g: repeat_outputs[idx][g]["spans"] for g in GROUPS},
                    "missing_indicators": {g: [m["code"] for m in repeat_outputs[idx][g]["missing_indicators"]]
                                           for g in GROUPS},
                })

        ev_avg = {
            key: round(float(np.mean([m[key] for m in ev_metrics_per_repeat])), 4)
            for key in ("precision", "recall", "f1", "conclusion_with_span_rate", "span_iou_f1")
        }
        ev_avg["conclusions"] = int(round(float(np.mean([m["conclusions"] for m in ev_metrics_per_repeat]))))
        ev_avg["conclusions_with_span"] = int(round(float(np.mean([m["conclusions_with_span"] for m in ev_metrics_per_repeat]))))
        ev_avg["step1_f1"] = round(float(np.mean([m["extraction_step1"]["f1"] for m in ev_metrics_per_repeat])), 4)
        ev_avg["by_group"] = ev_metrics_per_repeat[0]["by_group"]

        models_eval[v_name] = {"levels": all_levels, "confidence": all_conf, "params": None}
        variants_detail[v_name] = {
            "label": v_spec.get("label", v_name),
            "extractor": extractor,
            "matcher": matcher_kind,
            "bio_encoder": bio_name,
            "bi_encoder": bi_name,
            "reranker": rr_name,
            "repeats": n_repeats,
            "evidence": ev_avg,
            "median_match_threshold": round(float(np.median(chosen_thresholds)), 4) if chosen_thresholds else None,
            "seconds_per_cv": round((time.perf_counter() - t_start) / (len(dev.records) * n_repeats), 4),
        }
        if v_name == primary_variant:
            primary_doc_outputs = first_repeat_outputs

    # Record Tier 0 predictions too so compare.py / ensemble.py can verify identical Tier 0 reference.
    for idx, rec in enumerate(dev.records):
        pred_rows.append({
            "model": "tier0",
            "repeat": 0,
            "seed": ev_cfg["seeds"][0],
            "id": rec["id"],
            "levels": {g: int(t0_levels[idx, g_i]) for g_i, g in enumerate(GROUPS)},
            "confidence": {g: round(float(t0_conf[idx, g_i]), 4) for g_i, g in enumerate(GROUPS)},
        })

    evaluated = baselines.evaluate(dev, models_eval, config)
    result = {
        "dataset": dev.version,
        "manifest_sha256": dev.manifest_sha256,
        "folds_sha256": f_hash,
        "documents": len(dev.records),
        "framework_version": fw_version,
        "primary_variant": primary_variant,
        "bio_stats": bio_stats,
        "indicator_retrieval": retrieval_eval,
        "variants": variants_detail,
        **evaluated,
    }

    # Save predictions, indicator embeddings, Table 3.7, details, and expert review worksheet.
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for row in pred_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    primary_bi = be_cfg["variants"][primary_variant]["bi_encoder"]
    np.savez_compressed(
        run_dir / "indicator-embeddings.npz",
        codes=np.array([ind.code for ind in indicators]),
        embeddings=indicator_embs[primary_bi],
    )

    if primary_doc_outputs is not None:
        ws_html, ws_items = build_review_worksheet(
            dev.records,
            primary_doc_outputs,
            indicators,
            sample_size=int(be_cfg.get("expert_sample_size", 48)),
            seed=int(ev_cfg["bootstrap_seed"]),
            variant_name=primary_variant,
        )
        (run_dir / "evidence-review-worksheet.html").write_text(ws_html, encoding="utf-8")
        (run_dir / "evidence-review-items.json").write_text(
            json.dumps({"variant": primary_variant, "items": ws_items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return result


def _branch_e_details(result: dict) -> str:
    lines = [
        "# Branch E details",
        "",
        "## Variant comparison (evidence + inferred levels)",
        "",
        "| Variant | Extractor | Matcher | Bi-encoder | Reranker | Span P | Span R | Span F1 | Step1 F1 | ≥1 Span | Macro-F1 (7g) | Macro-F1 (5g) | QWK | Sec/CV |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, info in result["variants"].items():
        ev = info["evidence"]
        m = result["models"][name]["metrics"]
        lines.append(
            f"| {name} | {info['extractor']} | {info.get('matcher', 'zero_shot')} | {info['bi_encoder']} | {info['reranker'] or '—'} | "
            f"{ev['precision']:.2f} | {ev['recall']:.2f} | {ev['f1']:.2f} | {ev['step1_f1']:.2f} | "
            f"{ev['conclusion_with_span_rate']*100:.1f}% | {m['macro_f1']['mean']:.2f} | "
            f"{m['macro_f1_learnable']['mean']:.2f} | {m['qwk']['mean']:.2f} | {info['seconds_per_cv']:.3f} |"
        )
    lines += [
        "",
        "## Step 2 gold-span indicator retrieval (992 gold spans)",
        "",
        "| Bi-encoder | Mode | R@1 | R@3 | R@5 | MRR | Group@1 |",
        "|---|---|---|---|---|---|---|",
    ]
    for bi_name, stats in result.get("indicator_retrieval", {}).items():
        for mode in ("bi_encoder", "bi_plus_reranker", "bi_plus_supervised_oof"):
            if mode not in stats:
                continue
            s = stats[mode]
            lines.append(
                f"| {bi_name} | {mode} | {s['recall_at_1']:.3f} | {s['recall_at_3']:.3f} | "
                f"{s['recall_at_5']:.3f} | {s['mrr']:.3f} | {s['group_acc_at_1']:.3f} |"
            )
    lines.append("")
    lines.append(baselines.details(result, "Branch E level metrics"))
    return "\n".join(lines)


def _sync_qdrant(config: dict, qdrant_url: str, encoder_name: str | None, device: torch.device) -> None:
    framework = from_seed(baselines._path(config["framework"]["seed"]))
    indicators = catalog(framework)
    bi_specs = config["branch_e"]["bi_encoders"]
    name = encoder_name or config["branch_e"]["variants"][config["branch_e"]["primary_variant"]]["bi_encoder"]
    if name not in bi_specs:
        raise ValueError(f"Unknown bi_encoder {name!r}; expected one of {list(bi_specs)}")
    bi = BiEncoder.from_spec(name, bi_specs[name], device=device)
    ind_lang = config["branch_e"].get("indicator_language", "bilingual")
    embs = bi.encode([ind.render(ind_lang) for ind in indicators], kind="passage")
    store = QdrantIndicatorStore(base_url=qdrant_url, encoder_name=name)
    try:
        store.upsert(framework["version"], indicators, embs)
        print(f"Synced {len(indicators)} indicators ({framework['version']}) to {qdrant_url} collection {store._collection(framework['version'])}")
    finally:
        store.close()


def _log_mlflow(config: dict, run_dir: Path, result: dict, env: dict, run_name: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{baselines._path(config['mlflow']['database'])}")
    experiment = config["mlflow"]["experiment"]
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=baselines._path(config["mlflow"]["artifacts"]).as_uri())
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        mlflow.set_tags({
            "dataset": result["dataset"],
            "framework_version": result["framework_version"],
            "primary_variant": result["primary_variant"],
            "git_commit": env.get("git_commit") or "",
        })
        mlflow.log_params({
            "folds": config["evaluation"]["folds"],
            "seeds": str(config["evaluation"]["seeds"]),
            "folds_sha256": result["folds_sha256"][:16],
        })
        for name, info in result["variants"].items():
            with mlflow.start_run(run_name=name, nested=True):
                ev = info["evidence"]
                mlflow.log_metrics({
                    "span_precision": ev["precision"],
                    "span_recall": ev["recall"],
                    "span_f1": ev["f1"],
                    "step1_f1": ev["step1_f1"],
                    "conclusion_with_span_rate": ev["conclusion_with_span_rate"],
                    **{f"{m}_mean": v["mean"] for m, v in result["models"][name]["metrics"].items()
                       if not np.isnan(v["mean"])},
                })
        mlflow.log_artifacts(str(run_dir))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd")

    p_score = sub.add_parser("score-review", help="Incorporate exported expert review JSON into Table 3.7")
    p_score.add_argument("run_dir", type=Path)
    p_score.add_argument("review_json", type=Path)

    p_sync = sub.add_parser("sync-qdrant", help="Index framework indicators into a live Qdrant server")
    p_sync.add_argument("config", type=Path)
    p_sync.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
    p_sync.add_argument("--encoder", default=None)
    p_sync.add_argument("--device", default=None)

    # Default run mode if first positional argument is a YAML config path.
    import sys
    if len(sys.argv) > 1 and sys.argv[1] in ("score-review", "sync-qdrant"):
        args = parser.parse_args()
        if args.cmd == "score-review":
            stats = score_review(args.review_json)
            res_path = args.run_dir / "results.json"
            result = json.loads(res_path.read_text(encoding="utf-8"))
            result["expert_review"] = stats
            res_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
            tbl = table_3_7(result, result["primary_variant"])
            (args.run_dir / "table-3-7.md").write_text(tbl, encoding="utf-8")
            print(tbl)
            return
        if args.cmd == "sync-qdrant":
            cfg = yaml.safe_load(args.config.read_text(encoding="utf-8"))
            _sync_qdrant(cfg, args.qdrant_url, args.encoder, tier2.pick_device(args.device))
            return

    run_parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    run_parser.add_argument("config", type=Path)
    run_parser.add_argument("--out", type=Path, help="parent directory for the run")
    run_parser.add_argument("--resume", type=Path, help="existing run directory to resume")
    run_parser.add_argument("--reuse-bio-from", type=Path, default=None,
                            help="existing Branch E run directory whose cached folds/bio_*.json to reuse")
    run_parser.add_argument("--limit", type=int, help="evaluate only the first N development CVs (smoke test)")
    run_parser.add_argument("--device", default=None)
    args = run_parser.parse_args()

    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    started = datetime.now(timezone.utc)

    if args.resume:
        run_dir = args.resume
        saved_cfg = (run_dir / "config.yaml").read_text(encoding="utf-8")
        if saved_cfg != config_text:
            raise ValueError(f"{args.config} differs from {run_dir / 'config.yaml'}")
        run_name = run_dir.name
    else:
        run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
        run_dir = (args.out or baselines._path(config["output"])) / run_name
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")

    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    if args.limit:
        dev = dev.subset(np.arange(min(args.limit, len(dev.records))))

    env = baselines.environment()
    env["libraries"]["torch"] = torch.__version__
    result = {"started_at": started.isoformat(), **run_branch_e(
        dev, config, run_dir=run_dir, reuse_bio_from=args.reuse_bio_from, device=tier2.pick_device(args.device)
    )}

    (run_dir / "environment.json").write_text(json.dumps(env, indent=2), encoding="utf-8")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    tbl = table_3_7(result, result["primary_variant"])
    (run_dir / "table-3-7.md").write_text(tbl, encoding="utf-8")
    (run_dir / "details.md").write_text(_branch_e_details(result), encoding="utf-8")
    if config.get("mlflow"):
        _log_mlflow(config, run_dir, result, env, run_name)
    print(tbl)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
