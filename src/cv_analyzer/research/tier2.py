"""Tier 2: a fine-tuned Transformer encoder with seven ordinal heads (thesis §2.8, §3.5).

Text. A CV is cut into windows of at most max_length tokens. In `sections` mode each section is
encoded on its own; `windows` cuts the whole text into consecutive windows; `head` keeps only the
first window of the whole text (truncation). PhoBERT expects word-segmented input: underthesea's
word_tokenize segments it, an approximation of the RDRSegmenter PhoBERT was pre-trained with. The
<s> vectors of a CV's windows are averaged into one CV vector.

Heads. `coral` (Cao et al., 2020): per group one weight vector and three biases,
P(y ≥ k) = σ(w·h + b_k), trained with binary cross-entropy per threshold; the probabilities are made
monotone by a running minimum and the level is the number of thresholds with P ≥ 0.5. `softmax`:
per group a 4-way softmax, the nominal ablation. As in Tier 1, what has fewer than min_support
training examples is not learned: such a threshold becomes the share of positives, such a level
joins the level below.

Training. Hyperparameters are fixed in the configuration, not searched. Each outer training fold
is split by leak group into a fitting part and a stopping part (one of stop_folds group folds);
training stops once the loss on the stopping part has not improved for `patience` epochs, and the
best epoch's weights are kept. Class weights are balanced per threshold (coral) or per level
(softmax) on the fitting part.

Pre-training. A variant with `silver: N` first trains encoder and heads on the first N silver-labelled
documents (silver.py), once per seed, with a stopping part of their own; `pretraining` overrides the
training settings. It then fine-tunes on each fold as above, or not at all with `gold: false`. An output
that the fold has too few examples to learn keeps what the silver labels taught it.

Explanations. Integrated Gradients (Sundararajan et al., 2017) on the input embeddings: the target
is a group's expected level, the baseline puts the padding embedding at every content token, and
token attributions are summed per word. Attention is not used as an explanation.

The runner evaluates every configured variant with the repeated stratified group k-fold of Tier 0–1
and writes config.yaml, environment.json, predictions.jsonl (no text), results.json, table-3-5.md,
details.md, model-card.md and explanations.json (quotes CV words), and logs to MLflow. Each finished
fold is saved under folds/, so `--resume RUN_DIR` continues a run that stopped.

Usage: python -m cv_analyzer.research.tier2 CONFIG.yaml [--out DIR] [--resume RUN_DIR] [--limit N] [--device D]
"""
import argparse
import contextlib
import gc
import hashlib
import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
import yaml

from . import baselines, tier0
from .dataset import GROUP_NAMES_VI, GROUPS, LEVEL_NAMES, file_sha256
from .eval import metrics
from .eval.data import DevSet, load_dev
from .eval.folds import fold_sha256, folds, repeated_folds
from .tier1 import LEVELS

THRESHOLDS = LEVELS - 1
DEFAULTS = {"head": "coral", "text": "sections", "class_weights": True, "freeze_encoder": False,
            "train_fraction": 1.0, "repeats": None, "silver": 0, "gold": True}


@dataclass
class Encoder:
    name: str
    spec: dict
    tokenizer: object
    build: Callable[[], torch.nn.Module]

    def encode(self, text: str) -> list[int]:
        return self.tokenizer(text, add_special_tokens=False, verbose=False)["input_ids"]

    @property
    def special(self) -> tuple[int, int, int]:
        return self.tokenizer.cls_token_id, self.tokenizer.sep_token_id, self.tokenizer.pad_token_id


def load_encoder(name: str, spec: dict) -> Encoder:
    from transformers import AutoModel, AutoTokenizer
    from transformers.utils import logging
    logging.set_verbosity_error()
    logging.disable_progress_bar()
    tokenizer = AutoTokenizer.from_pretrained(spec["checkpoint"], revision=spec["revision"])
    return Encoder(name, spec, tokenizer, lambda: AutoModel.from_pretrained(
        spec["checkpoint"], revision=spec["revision"], add_pooling_layer=False))


def _segmenter(spec: dict) -> Callable[[str], str]:
    if not spec.get("segment"):
        return lambda text: text
    from underthesea import word_tokenize
    return lambda text: word_tokenize(text, format="text")


def windows(texts: list[str], encoder: Encoder, max_length: int, mode: str) -> list[list[int]]:
    cls, sep, _ = encoder.special
    body = max_length - 2
    result = []
    for text in texts:
        ids = encoder.encode(text)
        chunks = [ids[i:i + body] for i in range(0, len(ids), body)]
        result += [[cls, *chunk, sep] for chunk in (chunks[:1] if mode == "head" else chunks)]
    return result or [[cls, sep]]


def document_windows(records: list[dict], encoder: Encoder, mode: str, max_windows: int) -> tuple[list, dict]:
    segment = _segmenter(encoder.spec)
    docs, counts = [], []
    for record in records:
        text = record["text"]
        pieces = [text[s["start"]:s["end"]] for s in record.get("sections") or []] if mode == "sections" else []
        cut = windows([segment(p) for p in pieces or [text]], encoder, encoder.spec["max_length"], mode)
        counts.append(len(cut))
        docs.append(cut[:max_windows])
    counts = np.array(counts)
    return docs, {"median": float(np.median(counts)), "max": int(counts.max()),
                  "truncated_documents": int((counts > max_windows).sum())}


def collate(docs: list[list[list[int]]], pad: int, device) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    flat = [w for doc in docs for w in doc]
    length = max(len(w) for w in flat)
    ids = torch.full((len(flat), length), pad, dtype=torch.long)
    mask = torch.zeros((len(flat), length), dtype=torch.long)
    for j, w in enumerate(flat):
        ids[j, :len(w)] = torch.tensor(w)
        mask[j, :len(w)] = 1
    owner = torch.tensor([i for i, doc in enumerate(docs) for _ in doc])
    return ids.to(device), mask.to(device), owner.to(device)


class Model(torch.nn.Module):
    def __init__(self, encoder: torch.nn.Module, head: str, dropout: float):
        super().__init__()
        self.encoder, self.head = encoder, head
        hidden = encoder.config.hidden_size
        self.dropout = torch.nn.Dropout(dropout)
        if head == "coral":
            self.shared = torch.nn.Linear(hidden, len(GROUPS), bias=False)
            self.biases = torch.nn.Parameter(torch.zeros(len(GROUPS), THRESHOLDS))
        else:
            self.linear = torch.nn.Linear(hidden, len(GROUPS) * LEVELS)

    def forward(self, input_ids, attention_mask, owner, documents: int, inputs_embeds=None) -> torch.Tensor:
        """(documents, 7, 3) threshold logits for coral, (documents, 7, 4) level logits for softmax."""
        states = self.encoder(input_ids=input_ids, attention_mask=attention_mask, inputs_embeds=inputs_embeds)
        first = states.last_hidden_state[:, 0].float()
        pooled = first.new_zeros(documents, first.shape[1]).index_add(0, owner, first)
        pooled = self.dropout(pooled / torch.bincount(owner, minlength=documents).clamp(min=1)[:, None])
        if self.head == "coral":
            return self.shared(pooled)[:, :, None] + self.biases
        return self.linear(pooled).view(documents, len(GROUPS), LEVELS)

    def start_at(self, prior: np.ndarray) -> "Model":
        """Set the output biases to the training prior. The head learning rate moves a bias by only a few tenths
        over a fine-tune, so biases that start at zero leave the CORAL thresholds of a group almost equal."""
        with torch.no_grad():
            bias = self.biases if self.head == "coral" else self.linear.bias
            bias.copy_(torch.tensor(prior, dtype=bias.dtype).reshape(bias.shape))
        return self


class Head:
    """What the seven heads learn, their class weights and their fixed outputs, from the fitting labels."""

    def __init__(self, kind: str, Y: np.ndarray, min_support: int, weighted: bool, pretrained: "Head | None" = None):
        self.kind = kind
        n = len(Y)
        if kind == "coral":
            positives = np.stack([(Y >= k).sum(0) for k in range(1, LEVELS)], axis=1)
            negatives = n - positives
            self.learned = np.minimum(positives, negatives) >= min_support
            self.share = positives / n
            share = np.clip(self.share, 0.5 / n, 1 - 0.5 / n)
            self.prior = np.log(share / (1 - share))
            self.weights = (np.stack([n / (2 * np.maximum(negatives, 1)), n / (2 * np.maximum(positives, 1))])
                            if weighted else np.ones((2, len(GROUPS), THRESHOLDS)))
        else:
            counts = np.stack([np.bincount(Y[:, g], minlength=LEVELS) for g in range(len(GROUPS))])
            for level in range(LEVELS - 1, 0, -1):
                rare = (counts[:, level] > 0) & (counts[:, level] < min_support)
                counts[rare, level - 1] += counts[rare, level]
                counts[rare, level] = 0
            self.learned = counts > 0
            self.prior = np.where(self.learned, np.log(np.maximum(counts, 1) / n), 0.0)
            present = self.learned.sum(1, keepdims=True)
            self.weights = (np.where(self.learned, n / (present * np.maximum(counts, 1)), 0.0)
                            if weighted else self.learned.astype(float))
            self.lookup = np.array([[max([k for k in range(y + 1) if self.learned[g, k]] or [self.learned[g].argmax()])
                                     for y in range(LEVELS)] for g in range(len(GROUPS))])
        self.predicted = self.learned | pretrained.predicted if pretrained else self.learned

    def targets(self, Y: np.ndarray) -> np.ndarray:
        """Labels as the heads learn them: softmax moves a level that is not learned to the learned level below."""
        return Y if self.kind == "coral" else self.lookup[np.arange(len(GROUPS))[None, :], Y]

    def tensors(self, device) -> "Head":
        self._learned = torch.tensor(self.learned, device=device)
        self._predicted = torch.tensor(self.predicted, device=device)
        self._weights = torch.tensor(self.weights, dtype=torch.float32, device=device)
        if self.kind == "coral":
            self._share = torch.tensor(self.share, dtype=torch.float32, device=device)
        return self

    def loss(self, logits: torch.Tensor, Y: torch.Tensor) -> torch.Tensor:
        """Weighted mean over learned cells; Y holds targets() of the labels."""
        logits = logits.float()
        if self.kind == "coral":
            target = (Y[:, :, None] > torch.arange(THRESHOLDS, device=Y.device)).float()
            weight = torch.where(target.bool(), self._weights[1], self._weights[0]) * self._learned
            bce = F.binary_cross_entropy_with_logits(logits, target, reduction="none")
            return (bce * weight).sum() / (self._learned.sum() * len(Y)).clamp(min=1)
        active = (self._learned.sum(1) >= 2).float()
        ce = F.cross_entropy(logits.masked_fill(~self._learned, -1e4).reshape(-1, LEVELS), Y.reshape(-1),
                             reduction="none").view_as(Y)
        weight = self._weights[torch.arange(len(GROUPS), device=Y.device)[None, :], Y] * active
        return (ce * weight).sum() / (active.sum() * len(Y)).clamp(min=1)

    def expected_level(self, logits: torch.Tensor) -> torch.Tensor:
        """A group's expected level from one document's logits (7, K), differentiable: the IG target."""
        if self.kind == "coral":
            return torch.where(self._predicted, torch.sigmoid(logits), self._share).sum(-1)
        probabilities = torch.softmax(logits.masked_fill(~self._predicted, -1e4), -1)
        return (probabilities * torch.arange(LEVELS, device=logits.device)).sum(-1)

    def proba(self, logits: np.ndarray) -> np.ndarray:
        if self.kind == "coral":
            at_least = np.minimum.accumulate(np.where(self.predicted, 1 / (1 + np.exp(-logits)), self.share), axis=2)
            ones, zeros = np.ones((*at_least.shape[:2], 1)), np.zeros((*at_least.shape[:2], 1))
            bounds = np.concatenate([ones, at_least, zeros], axis=2)
            return bounds[..., :-1] - bounds[..., 1:]
        z = np.where(self.predicted, logits, -np.inf)
        e = np.exp(z - z.max(axis=2, keepdims=True))
        return e / e.sum(axis=2, keepdims=True)

    def predict(self, logits: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        proba = self.proba(logits)
        if self.kind == "coral":
            level = (1 - np.cumsum(proba, axis=2)[..., :-1] >= 0.5).sum(axis=2)
        else:
            level = proba.argmax(axis=2)
        return level, np.take_along_axis(proba, level[..., None], axis=2)[..., 0]


def pick_device(name: str | None = None) -> torch.device:
    if name:
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("mps" if torch.backends.mps.is_available() else "cpu")


def _amp(device: torch.device):
    return torch.autocast("cuda", dtype=torch.bfloat16) if device.type == "cuda" else contextlib.nullcontext()


def _gpu_memory_gb(device: torch.device) -> float | None:
    """Peak allocated memory of the task on CUDA; memory held by the driver on MPS."""
    if device.type == "cuda":
        return round(torch.cuda.max_memory_allocated() / 2 ** 30, 2)
    if device.type == "mps":
        return round(torch.mps.driver_allocated_memory() / 2 ** 30, 2)
    return None


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def micro_batches(batch: np.ndarray, docs: list, max_tokens: int) -> list[np.ndarray]:
    """Split CVs into consecutive parts of at most max_tokens padded tokens each; a CV is never split."""
    parts, current, windows, longest = [], [], 0, 0
    for i in batch:
        length = max(len(w) for w in docs[i])
        if current and (windows + len(docs[i])) * max(longest, length) > max_tokens:
            parts.append(np.array(current))
            current, windows, longest = [], 0, 0
        current.append(i)
        windows, longest = windows + len(docs[i]), max(longest, length)
    return parts + [np.array(current)] if current else parts


@torch.no_grad()
def predict_logits(model: Model, docs: list, index: np.ndarray, max_tokens: int, pad: int, device) -> torch.Tensor:
    model.eval()
    out = []
    for part in micro_batches(index, docs, max_tokens):
        ids, mask, owner = collate([docs[i] for i in part], pad, device)
        with _amp(device):
            out.append(model(ids, mask, owner, len(part)).float())
    return torch.cat(out)


def trained_state(model: torch.nn.Module) -> dict:
    """Copies of the parameters that training changes. Frozen ones stay out: a 4-bit base model is too large to copy each epoch."""
    return {n: p.detach().to("cpu", copy=True) for n, p in model.named_parameters() if p.requires_grad}


@torch.no_grad()
def restore(model: torch.nn.Module, state: dict) -> None:
    parameters = dict(model.named_parameters())
    for name, value in state.items():
        parameters[name].copy_(value)


def fine_tune(model: Model, head: Head, docs: list, targets: np.ndarray, fit: np.ndarray, stop: np.ndarray,
              cfg: dict, pad: int, device, seed: int) -> dict:
    """Train on the fitting part with early stopping on the stopping part; keep the best epoch's weights."""
    from transformers import get_linear_schedule_with_warmup
    if cfg["freeze_encoder"]:
        model.encoder.requires_grad_(False)
    encoder_params = [p for p in model.encoder.parameters() if p.requires_grad]
    head_params = [p for n, p in model.named_parameters() if not n.startswith("encoder.") and p.requires_grad]
    groups = [{"params": head_params, "lr": cfg["head_lr"], "weight_decay": cfg["weight_decay"]}]
    if encoder_params:
        groups += [{"params": [p for p in encoder_params if p.ndim >= 2], "lr": cfg["lr"], "weight_decay": cfg["weight_decay"]},
                   {"params": [p for p in encoder_params if p.ndim < 2], "lr": cfg["lr"], "weight_decay": 0.0}]
    optimizer = torch.optim.AdamW(groups)
    steps = cfg["epochs"] * -(-len(fit) // cfg["batch_size"])
    scheduler = get_linear_schedule_with_warmup(optimizer, int(cfg["warmup"] * steps), steps)
    Y = torch.tensor(targets, device=device)
    rng = np.random.default_rng(seed)
    best, best_loss, best_epoch, history = None, float("inf"), 0, []
    for epoch in range(1, cfg["epochs"] + 1):
        model.train()
        if cfg["freeze_encoder"]:
            model.encoder.eval()
        order = rng.permutation(fit)
        for start in range(0, len(order), cfg["batch_size"]):
            batch = order[start:start + cfg["batch_size"]]
            optimizer.zero_grad()
            # Gradients of the parts add up to the batch gradient: each part's mean loss is weighted by its share.
            for part in micro_batches(batch, docs, cfg["max_tokens"]):
                ids, mask, owner = collate([docs[i] for i in part], pad, device)
                with _amp(device):
                    logits = model(ids, mask, owner, len(part))
                (head.loss(logits, Y[torch.as_tensor(part, device=device)]) * len(part) / len(batch)).backward()
            torch.nn.utils.clip_grad_norm_([p for g in groups for p in g["params"]], cfg["grad_clip"])
            optimizer.step()
            scheduler.step()
        if not len(stop):
            continue
        stop_logits = predict_logits(model, docs, stop, cfg["max_tokens"], pad, device)
        stop_loss = float(head.loss(stop_logits, Y[torch.as_tensor(stop, device=device)]))
        history.append(round(stop_loss, 5))
        if stop_loss < best_loss:
            best_loss, best_epoch = stop_loss, epoch
            best = trained_state(model)
        elif epoch - best_epoch >= cfg["patience"]:
            break
    if best is not None:
        restore(model, best)
    return {"epochs": epoch, "best_epoch": best_epoch or epoch, "stop_loss": history}


def integrated_gradients(model: Model, head: Head, doc: list[list[int]], group: int, special: tuple[int, int, int],
                         steps: int, device) -> tuple[np.ndarray, float, float]:
    """Attribution per token (windows × tokens) of the group's expected level; also f(x) − f(baseline) and the gap."""
    model.eval()
    ids, mask, owner = collate([doc], special[2], device)
    embed = model.encoder.get_input_embeddings()

    def target(embeddings):
        return head.expected_level(model(None, mask, owner, 1, inputs_embeds=embeddings)[0])[group]

    with torch.no_grad():
        x = embed(ids)
        content = ~torch.isin(ids, torch.tensor(special, device=device))
        baseline = embed(torch.where(content, special[2], ids))
        difference = float(target(x) - target(baseline))
    total = torch.zeros_like(x)
    for alpha in (torch.arange(steps, device=device) + 0.5) / steps:
        point = (baseline + alpha * (x - baseline)).requires_grad_()
        total += torch.autograd.grad(target(point), point)[0]
    attributions = ((x - baseline) * total / steps).sum(-1) * content * mask
    return attributions.detach().cpu().numpy(), difference, float(attributions.sum()) - difference


def merge_words(tokens: list[str], scores: list[float]) -> list[tuple[str, float]]:
    """Sum token scores per word: '@@' ends a non-final BPE piece (PhoBERT); '▁' starts a word (SentencePiece)."""
    sentencepiece = any(t.startswith("▁") for t in tokens)
    merged, joined = [], False
    for token, score in zip(tokens, scores):
        new = (token.startswith("▁") or not merged) if sentencepiece else not joined or not merged
        piece = token.removeprefix("▁").removesuffix("@@")
        joined = token.endswith("@@")
        if new:
            merged.append([piece, score])
        else:
            merged[-1][0] += piece
            merged[-1][1] += score
    return [(word.replace("_", " "), score) for word, score in merged if word]


def explain(model: Model, head: Head, encoder: Encoder, doc: list[list[int]], group: int, cfg: dict, device) -> dict:
    """Top words for a group. Steps double until the attributions add up to f(x) − f(baseline) within 5%: the
    target can change sharply along the path, and a coarse grid misses it."""
    steps = cfg["steps"]
    while True:
        attributions, difference, gap = integrated_gradients(model, head, doc, group, encoder.special, steps, device)
        complete = abs(gap) <= 0.05 * abs(difference) + 1e-3
        if complete or steps >= cfg["max_steps"]:
            break
        steps *= 2
    words = []
    for window, scores in zip(doc, attributions):
        content = window[1:-1]
        words += merge_words(encoder.tokenizer.convert_ids_to_tokens(content), scores[1:len(window) - 1].tolist())
    words.sort(key=lambda w: -w[1])
    return {"steps": steps, "difference": round(difference, 4), "completeness_gap": round(gap, 4), "complete": complete,
            "top_words": [[w, round(s, 4)] for w, s in words[:cfg["top_words"]] if s > 0]}


def split_training(dev: DevSet, train: np.ndarray, cfg: dict, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """The fitting and stopping parts of an outer training fold, after keeping train_fraction of it."""
    quarters = cfg["train_fraction"] * 4
    if not float(quarters).is_integer() or not 1 <= quarters <= 4:
        raise ValueError("train_fraction must be 0.25, 0.5, 0.75 or 1")
    if quarters < 4:
        parts = folds(dev.labels[train], dev.groups[train], 4, seed)
        train = np.sort(train[np.concatenate([test for _, test in parts[:int(quarters)]])])
    fit, stop = folds(dev.labels[train], dev.groups[train], cfg["stop_folds"], seed)[0]
    return train[fit], train[stop]


def _release(device: torch.device) -> None:
    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()
    elif device.type == "mps":
        torch.mps.empty_cache()


@dataclass
class Pretrained:
    state: dict
    head: Head
    info: dict


def pretrain(encoder: Encoder, docs: list, labels: np.ndarray, cfg: dict, seed: int, device) -> Pretrained:
    """Encoder and heads trained on silver labels; every document is its own group."""
    started = time.time()
    fit, stop = folds(labels, np.arange(len(labels)), cfg["stop_folds"], seed)[0]
    seed_everything(seed)
    head = Head(cfg["head"], labels[fit], cfg["min_support"], cfg["class_weights"]).tensors(device)
    model = Model(encoder.build(), cfg["head"], cfg["dropout"]).start_at(head.prior).to(device)
    training = fine_tune(model, head, docs, head.targets(labels), fit, stop, cfg, encoder.special[2], device, seed)
    state = {k: v.detach().to("cpu", copy=True) for k, v in model.state_dict().items()}
    del model
    _release(device)
    return Pretrained(state, head, {"fit": len(fit), "stop": len(stop), **training,
                                    "seconds": round(time.time() - started, 1)})


def run_task(encoder: Encoder, docs: list, dev: DevSet, train: np.ndarray, test: np.ndarray, cfg: dict, seed: int,
             device, explain_cfg: dict | None = None, pretrained: Pretrained | None = None) -> dict:
    started = time.time()
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats()
    fit, stop = split_training(dev, train, cfg, seed)
    seed_everything(seed)
    pad = encoder.special[2]
    if cfg["gold"]:
        head = Head(cfg["head"], dev.labels[fit], cfg["min_support"], cfg["class_weights"],
                    pretrained.head if pretrained else None).tensors(device)
    else:
        head, fit, stop = pretrained.head, fit[:0], stop[:0]
    model = Model(encoder.build(), cfg["head"], cfg["dropout"])
    if pretrained:
        model.load_state_dict(pretrained.state)
    else:
        model.start_at(head.prior)
    model.to(device)
    training = (fine_tune(model, head, docs, head.targets(dev.labels), fit, stop, cfg, pad, device, seed)
                if cfg["gold"] else {"epochs": 0, "best_epoch": 0, "stop_loss": []})
    logits = predict_logits(model, docs, test, cfg["max_tokens"], pad, device).cpu().numpy()
    levels, confidence = head.predict(logits)
    out = {"ids": [dev.records[i]["id"] for i in test], "levels": levels.tolist(),
           "confidence": np.round(confidence, 4).tolist(), "fit": len(fit), "stop": len(stop), **training}
    if explain_cfg:
        out["explanations"] = []
        for g in explain_cfg["groups"]:
            gold = dev.labels[test, g]
            if gold.max() == 0:
                continue
            position = int(np.flatnonzero(gold == gold.max())[0])
            i = test[position]
            out["explanations"].append({"id": dev.records[i]["id"], "group": GROUPS[g], "gold": int(gold.max()),
                                        "predicted": int(levels[position, g]),
                                        **explain(model, head, encoder, docs[i], g, explain_cfg, device)})
    out["seconds"] = round(time.time() - started, 1)
    out["gpu_memory_gb"] = _gpu_memory_gb(device)
    del model
    _release(device)
    return out


def variant_config(config: dict, name: str) -> dict:
    return {**DEFAULTS, **config["tier2"]["training"], **config["tier2"]["variants"][name]}


def load_silver(spec: dict) -> tuple[list[dict], np.ndarray]:
    path = baselines._path(spec["path"])
    if file_sha256(path) != spec["sha256"]:
        raise ValueError(f"{path.name} does not match the hash in the configuration")
    records = [json.loads(line) for line in path.open(encoding="utf-8")]
    return records, np.array([[r["levels"][g] for g in GROUPS] for r in records], dtype=int)


def run(config: dict, dev: DevSet, run_dir: Path, device, loader=load_encoder, log=print) -> tuple[dict, dict]:
    """Every variant over the repeated folds; return the evaluated result and the raw outputs."""
    t2, evaluation = config["tier2"], config["evaluation"]
    seeds = evaluation["seeds"]
    splits = repeated_folds(dev.labels, dev.groups, evaluation["folds"], seeds)
    position = {r["id"]: i for i, r in enumerate(dev.records)}
    explain_cfg = dict(config.get("explain") or {})
    if explain_cfg:
        explain_cfg["groups"] = [GROUPS.index(g) for g in evaluation["learnable_groups"]]
    lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
    levels0, confidence0 = tier0.predict(dev.records, lexicon)
    models = {"tier0": {"levels": np.repeat(levels0[None], len(seeds), 0),
                        "confidence": np.repeat(confidence0[None], len(seeds), 0), "params": None}}
    encoders, training, explanations = {}, {}, []
    silver_records, silver_labels = load_silver(t2["silver"]) if t2.get("silver") else ([], None)
    for name in t2["variants"]:
        cfg = variant_config(config, name)
        if cfg["encoder"] not in encoders:
            encoders[cfg["encoder"]] = loader(cfg["encoder"], t2["encoders"][cfg["encoder"]])
        encoder = encoders[cfg["encoder"]]
        docs, window_stats = document_windows(dev.records, encoder, cfg["text"], cfg["max_windows"])
        repeats = cfg["repeats"] or len(seeds)
        levels = np.zeros((repeats, *dev.labels.shape), dtype=int)
        confidence = np.zeros((repeats, *dev.labels.shape))
        tasks, pretraining = [], []
        if cfg["silver"] > len(silver_records):
            raise ValueError(f"{name} needs {cfg['silver']} silver documents, there are {len(silver_records)}")
        silver_docs = document_windows(silver_records[:cfg["silver"]], encoder, cfg["text"], cfg["max_windows"])[0] \
            if cfg["silver"] else []
        for r in range(repeats):
            pretrained, info_path = None, run_dir / "folds" / name / f"pretraining-seed{seeds[r]}.json"
            for k, (train, test) in enumerate(splits[r]):
                path = run_dir / "folds" / name / f"seed{seeds[r]}-fold{k}.json"
                if path.exists():
                    out = json.loads(path.read_text(encoding="utf-8"))
                else:
                    wanted = explain_cfg if explain_cfg and name == explain_cfg["variant"] and r == 0 else None
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if cfg["silver"] and pretrained is None:
                        pretrained = pretrain(encoder, silver_docs, silver_labels[:cfg["silver"]],
                                              {**cfg, **t2["pretraining"]}, seeds[r], device)
                        info_path.write_text(json.dumps(pretrained.info), encoding="utf-8")
                        log(f"{name} seed {seeds[r]} pre-training: {pretrained.info['epochs']} epochs (best "
                            f"{pretrained.info['best_epoch']}), {pretrained.info['seconds']:.0f} s", flush=True)
                    out = run_task(encoder, docs, dev, train, test, cfg, seeds[r] * 100 + k, device, wanted, pretrained)
                    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
                    log(f"{name} seed {seeds[r]} fold {k}: {out['epochs']} epochs (best {out['best_epoch']}), "
                        f"{out['seconds']:.0f} s, GPU memory {out['gpu_memory_gb']} GB", flush=True)
                if out["ids"] != [dev.records[i]["id"] for i in test]:
                    raise ValueError(f"{path} holds other documents than fold {k} of seed {seeds[r]}")
                index = [position[i] for i in out["ids"]]
                levels[r, index], confidence[r, index] = out["levels"], out["confidence"]
                explanations += [{"seed": seeds[r], "fold": k, **e} for e in out.get("explanations", [])]
                tasks.append({key: out[key] for key in ("fit", "stop", "epochs", "best_epoch", "seconds")})
            if cfg["silver"]:
                pretraining.append(json.loads(info_path.read_text(encoding="utf-8")))
        models[name] = {"levels": levels, "confidence": confidence, "params": None}
        training[name] = {"repeats": repeats, "windows": window_stats, "tasks": tasks, "pretraining": pretraining}
    result = {"dataset": dev.version, "manifest_sha256": dev.manifest_sha256, "documents": len(dev.records),
              "folds_sha256": fold_sha256(splits, dev.ids), **baselines.evaluate(dev, models, config),
              "training": training, "learning_curve": learning_curve(models, dev, config),
              "silver": t2.get("silver")}
    return result, {"models": models, "explanations": explanations}


def _mean(values) -> float:
    return float(np.mean(values)) if len(values) else float("nan")


def table_3_5(result: dict, config: dict) -> str:
    lines = ["| Cấu hình | Macro-F1 | QWK | MAE | F1 span/giải thích | Ghi chú |", "|---|---|---|---|---|---|"]
    for name in config["tier2"]["table_3_5"]:
        variant = config["tier2"]["variants"][name]
        lines.append(f"| {variant['label']} | " + " | ".join(baselines._cell(result, name, m) for m in ("macro_f1", "qwk", "mae"))
                     + f" | — | {variant.get('note', '')} |")
    evaluation, training = config["evaluation"], config["tier2"]["training"]
    lines += ["", f"- {result['dataset']}: {result['documents']} development CVs (train + validation); the locked test set was not read.",
              f"- Repeated stratified group {evaluation['folds']}-fold, seeds {evaluation['seeds']} (the folds of Tier 0–1).",
              "- Cells: mean ± SD over repeats (95% bootstrap CI over documents). Macro-F1 averages the seven groups; "
              "Macro-F1 over the learnable groups is in details.md.",
              f"- Fixed hyperparameters: learning rate {training['lr']} (heads {training['head_lr']}), batch "
              f"{training['batch_size']} CVs, at most {training['epochs']} epochs, early stopping after "
              f"{training['patience']} epochs without a lower loss on a group-held-out part of the training fold.",
              "- F1 span/giải thích: Tier 2 gives no evidence spans; Integrated Gradients examples are in explanations.json."]
    return "\n".join(lines) + "\n"


def details(result: dict, config: dict) -> str:
    lines = ["## Training", "", "| Variant | Repeats | Windows per CV (median / max) | CVs over max_windows | "
             "Epochs (mean) | Best epoch (mean) | Minutes per fold |", "|---|---|---|---|---|---|---|"]
    for name, info in result["training"].items():
        tasks = info["tasks"]
        lines.append(f"| {name} | {info['repeats']} | {info['windows']['median']:.0f} / {info['windows']['max']} | "
                     f"{info['windows']['truncated_documents']} | {_mean([t['epochs'] for t in tasks]):.1f} | "
                     f"{_mean([t['best_epoch'] for t in tasks]):.1f} | {_mean([t['seconds'] for t in tasks]) / 60:.1f} |")
    pretrained = {name: info["pretraining"] for name, info in result["training"].items() if info["pretraining"]}
    if pretrained:
        lines += ["", "## Pre-training on silver labels", "",
                  "| Variant | Silver CVs (fit / stop) | Epochs (mean) | Best epoch (mean) | Minutes per seed |",
                  "|---|---|---|---|---|"]
        for name, tasks in pretrained.items():
            lines.append(f"| {name} | {tasks[0]['fit']} / {tasks[0]['stop']} | {_mean([t['epochs'] for t in tasks]):.1f} | "
                         f"{_mean([t['best_epoch'] for t in tasks]):.1f} | {_mean([t['seconds'] for t in tasks]) / 60:.1f} |")
    curve = config["tier2"].get("learning_curve") or []
    if curve:
        lines += ["", f"## Learning curve (seed {config['evaluation']['seeds'][0]}, share of each training fold)", "",
                  "| Variant | Share | macro_f1_learnable | QWK |", "|---|---|---|---|"]
        for name in curve:
            summary = result["learning_curve"][name]
            lines.append(f"| {name} | {variant_config(config, name)['train_fraction']:.0%} | "
                         f"{baselines._fmt(summary['macro_f1_learnable'])} | {baselines._fmt(summary['qwk'])} |")
    lines += ["", f"Fold assignment sha256: `{result['folds_sha256']}`."]
    return "\n".join(lines) + "\n"


def learning_curve(models: dict, dev: DevSet, config: dict) -> dict:
    learnable = tuple(config["evaluation"]["learnable_groups"])
    return {name: {k: v for k, v in metrics.summary(dev.labels, models[name]["levels"][0], learnable).items()
                   if k in ("macro_f1_learnable", "qwk", "mae")}
            for name in config["tier2"].get("learning_curve") or []}


def model_card(result: dict, config: dict, environment: dict) -> str:
    names = config["tier2"]["table_3_5"]
    best = max(names, key=lambda n: result["models"][n]["metrics"]["macro_f1_learnable"]["mean"])
    cfg = variant_config(config, best)
    spec = config["tier2"]["encoders"][cfg["encoder"]]
    model, info = result["models"][best], result["training"][best]
    groups = "\n".join(f"| {GROUP_NAMES_VI[g]} | {baselines._fmt(model['by_group'][g]['macro_f1'])} | "
                       f"{baselines._fmt(model['by_group'][g]['qwk'])} |" for g in GROUPS)
    subgroups = "\n".join(f"| {s} | {v['documents']} | {baselines._fmt(v['macro_f1_learnable'])} | {baselines._fmt(v['qwk'])} |"
                          for s, v in model["subgroups"].items())
    silver = (f"\n- Pre-trained on {cfg['silver']} public resumes labelled by an LLM (silver labels, no human check)."
              if cfg["silver"] else "")
    levels = " · ".join(f"{LEVEL_NAMES[k]} {baselines._fmt(v)}" for k, v in enumerate(_level_f1(model)))
    return f"""# Model card: Tier 2 `{best}` (draft for thesis Appendix G)

## Model

- Encoder `{spec['checkpoint']}` at revision `{spec['revision']}` (licence {spec.get('licence', 'see the model page')}),
  fine-tuned{' (encoder frozen, heads only)' if cfg['freeze_encoder'] else ''}.
- Input: {cfg['text']} windows of at most {spec['max_length']} tokens{', word-segmented with underthesea' if spec.get('segment') else ''};
  the first-token vectors of a CV's windows are averaged.
- Output: seven {'CORAL ordinal heads (three thresholds each)' if cfg['head'] == 'coral' else '4-way softmax heads'};
  level 0–3 per group and the probability of that level as confidence (not calibrated; calibration is Phase 7).

## Training data and procedure

- {result['dataset']}: {result['documents']} development CVs (train + validation), de-identified public resumes,
  most of them translated into Vietnamese; gold labels from two LLM annotators with human adjudication.{silver}
- Repeated stratified group {config['evaluation']['folds']}-fold, seeds {config['evaluation']['seeds']}; each training
  fold keeps a group-held-out stopping part. Learning rate {cfg['lr']} (heads {cfg['head_lr']}), weight decay
  {cfg['weight_decay']}, warm-up {cfg['warmup']:.0%}, batch {cfg['batch_size']} CVs, at most {cfg['epochs']} epochs,
  patience {cfg['patience']}, class weights {'balanced' if cfg['class_weights'] else 'none'}, min_support
  {cfg['min_support']}. Mean best epoch {_mean([t['best_epoch'] for t in info['tasks']]):.1f}.
- Hardware: {environment.get('gpu') or environment.get('device')}; torch {environment['libraries'].get('torch')},
  transformers {environment['libraries'].get('transformers')}.

## Evaluation (out-of-fold, mean ± SD over repeats, 95% bootstrap CI)

- Macro-F1 {baselines._cell(result, best, 'macro_f1')}; over the learnable groups {baselines._cell(result, best, 'macro_f1_learnable')}.
- QWK {baselines._cell(result, best, 'qwk')}; MAE {baselines._cell(result, best, 'mae')}; level-0 F1 {baselines._cell(result, best, 'level0_f1')}.
- F1 by level: {levels}.

| Group | Macro-F1 | QWK |
|---|---|---|
{groups}

| Subgroup | CVs | macro_f1_learnable | QWK |
|---|---|---|---|
{subgroups}

## Intended use and limitations

- Decision support for assessing AI competency from a CV, read together with the evidence and the test
  results; not a basis for automated hiring decisions.
- Critical thinking and Ethics cannot be learned from cvds-v2 (almost no CVs above level 0); Advanced is
  very rare in every group, so its scores are unreliable.
- Trained and evaluated on public resumes, mostly machine-translated; real Vietnamese CVs may differ in
  style and vocabulary. Not yet evaluated on the locked test set.
- The model gives no evidence spans; Integrated Gradients attributions are an approximate explanation.
"""


def _level_f1(model: dict) -> list:
    return [_mean([model["by_group"][g]["f1_by_level"][k] for g in GROUPS
                   if model["by_group"][g]["f1_by_level"][k] is not None]) for k in range(LEVELS)]


def environment(device: torch.device) -> dict:
    from importlib.metadata import version
    env = baselines.environment()
    env["libraries"].update({name: version(name) for name in ("torch", "transformers", "underthesea")})
    env.update({"device": device.type, "cuda": torch.version.cuda,
                "gpu": torch.cuda.get_device_name(0) if device.type == "cuda" else None})
    return env


def _log_mlflow(config: dict, run_dir: Path, result: dict, environment_: dict, run_name: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{baselines._path(config['mlflow']['database'])}")
    experiment = config["mlflow"]["experiment"]
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=baselines._path(config["mlflow"]["artifacts"]).as_uri())
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        mlflow.set_tags({"dataset": result["dataset"], "git_commit": environment_["git_commit"] or "",
                         "folds_sha256": result["folds_sha256"], "device": environment_.get("gpu") or environment_["device"]})
        mlflow.log_params({"seeds": config["evaluation"]["seeds"], "folds": config["evaluation"]["folds"]})
        for name, model in result["models"].items():
            with mlflow.start_run(run_name=name, nested=True):
                if name in config["tier2"]["variants"]:
                    cfg = variant_config(config, name)
                    spec = config["tier2"]["encoders"][cfg["encoder"]]
                    mlflow.log_params({**{k: str(v) for k, v in cfg.items() if k not in ("label", "note")},
                                       "checkpoint": spec["checkpoint"], "revision": spec["revision"],
                                       "early_stopping": f"stop-part loss, patience {cfg['patience']}, best epoch kept"})
                    tasks = result["training"][name]["tasks"]
                    mlflow.log_metrics({"best_epoch_mean": _mean([t["best_epoch"] for t in tasks]),
                                        "seconds_per_fold": _mean([t["seconds"] for t in tasks])})
                mlflow.log_metrics({f"{m}_mean": v["mean"] for m, v in model["metrics"].items() if not np.isnan(v["mean"])})
                mlflow.log_metrics({f"{m}_sd": v["sd"] for m, v in model["metrics"].items() if not np.isnan(v["sd"])})
        mlflow.log_artifacts(str(run_dir))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    parser.add_argument("--resume", type=Path, help="continue this run directory; its config.yaml must match")
    parser.add_argument("--limit", type=int, help="use only the first N development CVs (a smoke test)")
    parser.add_argument("--device", help="cuda, mps or cpu (default: the best available)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    if args.resume:
        run_dir, run_name = args.resume, args.resume.name
        if (run_dir / "config.yaml").read_text(encoding="utf-8") != config_text:
            raise SystemExit(f"{args.config} differs from {run_dir / 'config.yaml'}")
    else:
        started = datetime.now(timezone.utc)
        run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
        run_dir = (args.out or baselines._path(config["output"])) / run_name
        run_dir.mkdir(parents=True)
        (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    device = pick_device(args.device)
    environment_ = environment(device)
    (run_dir / "environment.json").write_text(json.dumps(environment_, indent=2), encoding="utf-8")
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    if args.limit:
        dev = dev.subset(np.arange(args.limit))
    print(f"{dev.version}: {len(dev.records)} development CVs on {environment_.get('gpu') or device.type}", flush=True)

    result, raw = run(config, dev, run_dir, device)
    seeds = config["evaluation"]["seeds"]
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for name, model in raw["models"].items():
            for r in range(len(model["levels"])):
                for i, record in enumerate(dev.records):
                    handle.write(json.dumps({"model": name, "repeat": r, "seed": seeds[r], "id": record["id"],
                                             "levels": dict(zip(GROUPS, model["levels"][r, i].tolist())),
                                             "confidence": dict(zip(GROUPS, np.round(model["confidence"][r, i], 4).tolist()))}) + "\n")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    (run_dir / "explanations.json").write_text(json.dumps(raw["explanations"], ensure_ascii=False, indent=2), encoding="utf-8")
    table = table_3_5(result, config)
    (run_dir / "table-3-5.md").write_text(table, encoding="utf-8")
    (run_dir / "details.md").write_text(baselines.details(result, "Tier 2 details") + "\n" + details(result, config),
                                        encoding="utf-8")
    (run_dir / "model-card.md").write_text(model_card(result, config, environment_), encoding="utf-8")
    _log_mlflow(config, run_dir, result, environment_, run_name)
    print(table)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
