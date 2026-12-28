"""Branch E with a trained checker of its evidence passages (docs/branch-e-checker-protocol.md).

choose   Compares the candidate LLMs on the text of Vietnamese silver CVs, in bits per character. Uses no labels.
timing   Trains the LLM checker for a few batches and projects the time of the full run. Reports no scores.
train    Runs one version over the folds of Phase 7 and predicts the held-out CVs. An interrupted run continues with --resume.
decide   Applies the criteria of the protocol to the finished runs. Nothing is trained.

The passages come from the stored out-of-fold span model of Branch E and from the rules of Tier 0. The locked test set is not read.
All commands but decide run on the PC: the checkers need its CUDA GPU.

Usage: python -m cv_analyzer.research.branch_e_checker choose CONFIG.yaml
       python -m cv_analyzer.research.branch_e_checker timing CONFIG.yaml
       python -m cv_analyzer.research.branch_e_checker train CONFIG.yaml --version VERSION [--resume RUN]
       python -m cv_analyzer.research.branch_e_checker decide CONFIG.yaml RUN...
"""
import argparse
import hashlib
import json
import math
import time
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
import yaml

from ..annotation.framework import from_seed
from . import baselines, branch_e, compare, indicators, tier0, tier1, tier2
from .branch_e_silver import load_levels, missed
from .dataset import GROUPS, file_sha256
from .eval import metrics
from .eval.data import DevSet, load_dev
from .eval.folds import fold_sha256, folds, repeated_folds
from .indicators import CandidateSpan

THRESHOLDS = tier2.THRESHOLDS
IGNORED = -1
CANDIDATES = ("check-xlmr", "check-llm")
SCORES = ("macro_f1_learnable", "qwk")
REPORTED = ("macro_f1_learnable", "qwk", "mae", "false_evidence_rate")


def passage_labels(spans: list[CandidateSpan], evidence: dict[str, list[dict]], levels: dict[str, int],
                   complete: bool) -> np.ndarray:
    """Per passage and group, the highest level of the evidence it overlaps by at least half of the shorter text.

    Incomplete evidence (silver quotes) leaves a passage without overlap open where the CV has a level above 0.
    """
    labels = np.zeros((len(spans), len(GROUPS)), dtype=int)
    for i, span in enumerate(spans):
        for g, group in enumerate(GROUPS):
            for item in evidence.get(group) or []:
                shared = min(span.end, item["end"]) - max(span.start, item["start"])
                if shared >= 0.5 * min(span.end - span.start, item["end"] - item["start"]):
                    labels[i, g] = max(labels[i, g], int(item["indicator"].split(".")[1]))
            if not complete and labels[i, g] == 0 and levels[group] > 0:
                labels[i, g] = IGNORED
    return labels


def render(record: dict, span: CandidateSpan, context: int) -> str:
    """The section heading and the marked passage with the text around it, within its section."""
    text = record["text"]
    section = next((s for s in record.get("sections") or [] if s["start"] <= span.start < s["end"]),
                   {"heading": "", "body_start": 0, "end": len(text)})
    left = max(min(section["body_start"], span.start), span.start - context)
    right = min(max(section["end"], span.end), span.end + context)
    return (f"{section['heading']}\n{text[left:span.start]}<<{text[span.start:span.end]}>>{text[span.end:right]}").strip()


def gold_passages(dev: DevSet, run_dir: Path, encoder: str, seeds: list[int], splits: list, lexicon, training: dict) -> list:
    """Per repeat and CV, the passages of Branch E: the stored out-of-fold spans merged with the rule spans."""
    rules = [branch_e.rule_spans(r, lexicon, include_weak=True) for r in dev.records]
    repeats = []
    for seed, repeat in zip(seeds, splits):
        found = [None] * len(dev.records)
        for f, (_, test) in enumerate(repeat):
            stored = json.loads((run_dir / "folds" / f"bio_{encoder}_s{seed}_f{f}.json").read_text(encoding="utf-8"))
            if stored["ids"] != [dev.ids[i] for i in test]:
                raise ValueError(f"The span model of seed {seed}, fold {f} predicted other CVs")
            for i, spans in zip(test, stored["spans"]):
                kept = indicators.filter_spans([CandidateSpan(**s) for s in spans], min_chars=training["min_span_chars"],
                                               min_words=training["min_span_words"])
                found[i] = branch_e.merge_candidate_spans(kept, rules[i])
        repeats.append(found)
    return repeats


def silver_passages(record: dict, lexicon) -> list[CandidateSpan]:
    """The quotes of a silver CV merged with its rule spans."""
    positions = sorted({(s["start"], s["end"]) for spans in record["evidence"].values() for s in spans})
    quotes = [CandidateSpan(start, end, record["text"][start:end], "", "quote") for start, end in positions]
    return branch_e.merge_candidate_spans(quotes, branch_e.rule_spans(record, lexicon, include_weak=True))


class PassageHead:
    """Ordinal targets of the seven groups without class weights. IGNORED cells do not count.

    A threshold with fewer than min_support examples on one side is not learned: it returns the share of examples above it.
    """

    def __init__(self, labels: np.ndarray, min_support: int, device, pretrained: "PassageHead | None" = None):
        known = (labels != IGNORED).sum(0)[:, None]
        above = np.stack([(labels >= k).sum(0) for k in range(1, THRESHOLDS + 1)], axis=1)
        learned = np.minimum(above, known - above) >= min_support
        self.share = above / np.maximum(known, 1)
        clipped = np.clip(self.share, 0.5 / np.maximum(known, 1), 1 - 0.5 / np.maximum(known, 1))
        self.prior = np.log(clipped / (1 - clipped))
        self.predicted = learned | pretrained.predicted if pretrained else learned
        self._learned = torch.tensor(learned, device=device)

    def loss(self, logits: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
        target = (labels[:, :, None] > torch.arange(THRESHOLDS, device=labels.device)).float()
        active = (labels != IGNORED)[:, :, None] & self._learned
        bce = F.binary_cross_entropy_with_logits(logits.float(), target, reduction="none")
        return (bce * active).sum() / (self._learned.sum() * len(labels)).clamp(min=1)

    def at_least(self, logits: np.ndarray) -> np.ndarray:
        """Probability of at least level 1, 2 and 3 per passage and group."""
        return np.minimum.accumulate(np.where(self.predicted, 1 / (1 + np.exp(-logits)), self.share), axis=2)


class LastTokenModel(tier2.Model):
    """The heads on the last token, for decoder models."""

    def forward(self, input_ids, attention_mask, owner, documents: int, inputs_embeds=None) -> torch.Tensor:
        states = self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        last = states[torch.arange(len(states), device=states.device), attention_mask.sum(1) - 1].float()
        return self.shared(self.dropout(last))[:, :, None] + self.biases


class Decoder(tier2.Encoder):
    @property
    def special(self) -> tuple[int, int, int]:
        t = self.tokenizer
        return t.bos_token_id, t.eos_token_id, t.eos_token_id if t.pad_token_id is None else t.pad_token_id


def _four_bits():
    from transformers import BitsAndBytesConfig
    return BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                              bnb_4bit_compute_dtype=torch.bfloat16)


def load_tokenizer(spec: dict):
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(spec["checkpoint"], revision=spec["revision"], **spec.get("tokenizer", {}))


def load_llm(spec: dict):
    """A 4-bit model that predicts the next token, and its tokenizer."""
    import transformers
    tokenizer = load_tokenizer(spec)
    model = getattr(transformers, spec["generator"]).from_pretrained(
        spec["checkpoint"], revision=spec["revision"], quantization_config=_four_bits(), device_map={"": 0}, dtype=torch.bfloat16)
    return model.eval(), tokenizer


def load_checker(name: str, spec: dict) -> tier2.Encoder:
    if "lora" not in spec:
        return tier2.load_encoder(name, spec)
    from transformers import AutoModel

    def build():
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        model = AutoModel.from_pretrained(spec["checkpoint"], revision=spec["revision"], quantization_config=_four_bits(),
                                          device_map={"": 0}, dtype=torch.bfloat16)
        model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={"use_reentrant": False})
        model = getattr(model, "language_model", model)
        model.config.use_cache = False
        return get_peft_model(model, LoraConfig(**spec["lora"]))

    return Decoder(name, spec, load_tokenizer(spec), build)


def tokenize(texts: list[str], encoder: tier2.Encoder) -> list:
    return [tier2.windows([text], encoder, encoder.spec["max_length"], "head") for text in texts]


def cv_levels(at_least: np.ndarray, owner: np.ndarray, documents: int) -> tuple[np.ndarray, np.ndarray]:
    """Level and confidence per CV and group: the highest level that any passage reaches with probability 0.5."""
    best = np.zeros((documents, len(GROUPS), THRESHOLDS))
    np.maximum.at(best, owner, at_least)
    levels = (best >= 0.5).sum(axis=2)
    bounds = np.concatenate([np.ones((documents, len(GROUPS), 1)), best, np.zeros((documents, len(GROUPS), 1))], axis=2)
    return levels, np.take_along_axis(bounds[..., :-1] - bounds[..., 1:], levels[..., None], axis=2)[..., 0]


def evidence_of(spans: list[CandidateSpan], at_least: np.ndarray, levels: np.ndarray) -> dict[str, list[dict]]:
    """The passages that reach the level of their group."""
    return {group: [{"start": s.start, "end": s.end} for s, p in zip(spans, at_least) if p[g, levels[g] - 1] >= 0.5]
            for g, group in enumerate(GROUPS) if levels[g] > 0}


def prompt(group: dict, text: str) -> str:
    names = {1: "Basic", 2: "Intermediate", 3: "Advanced"}
    lines = [f"{k} ({names[k]}): " + "; ".join(i["text_en"] for i in group["indicators"] if int(i["level"]) == k) for k in names]
    return (f"You assess evidence of AI competency in a CV. The competency group is: {group['name_en']}.\n\n"
            "Levels and their behaviors:\n0 (No evidence): the passage shows none of the behaviors below\n" + "\n".join(lines)
            + f"\n\nExtract of the CV. Judge only the passage between << and >>; the rest is context.\n\n{text}\n\n"
            "Which level does the passage show? Answer with one digit: 0, 1, 2 or 3.")


@torch.no_grad()
def untrained_probabilities(model, tokenizer, framework: dict, texts: list[str], batch_size: int, log=print) -> np.ndarray:
    """Probability of at least level 1, 2 and 3 per text and group, from the next-token scores of the digits 0 to 3."""
    digits = [tokenizer.encode(str(k), add_special_tokens=False)[-1] for k in range(THRESHOLDS + 1)]
    if len(set(digits)) != len(digits):
        raise ValueError("The tokenizer has no separate tokens for the digits 0 to 3")
    pad = tokenizer.eos_token_id if tokenizer.pad_token_id is None else tokenizer.pad_token_id
    groups = {g["code"]: g for g in framework["groups"]}
    inputs = [tokenizer.apply_chat_template([{"role": "user", "content": prompt(groups[g], t)}], tokenize=True,
                                            add_generation_prompt=True, return_dict=False) for t in texts for g in GROUPS]
    order = sorted(range(len(inputs)), key=lambda i: len(inputs[i]))
    result = np.zeros((len(inputs), THRESHOLDS))
    device = next(model.parameters()).device
    for start in range(0, len(order), batch_size):
        batch = order[start:start + batch_size]
        length = max(len(inputs[i]) for i in batch)
        ids = torch.tensor([[pad] * (length - len(inputs[i])) + list(inputs[i]) for i in batch], device=device)
        mask = torch.tensor([[0] * (length - len(inputs[i])) + [1] * len(inputs[i]) for i in batch], device=device)
        logits = model(input_ids=ids, attention_mask=mask, position_ids=(mask.cumsum(1) - 1).clamp(min=0), logits_to_keep=1).logits
        share = torch.softmax(logits[:, -1, digits].float(), -1).cpu().numpy()
        result[batch] = np.cumsum(share[:, :0:-1], axis=1)[:, ::-1]
        if start // batch_size % 200 == 0:
            log(f"{start} of {len(order)} questions", flush=True)
    return result.reshape(len(texts), len(GROUPS), THRESHOLDS)


def load_silver(spec: dict) -> list[dict]:
    path = baselines._path(spec["path"])
    if file_sha256(path) != spec["sha256"]:
        raise ValueError(f"{path.name} does not match the hash in the configuration")
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def model_spec(config: dict, name: str) -> dict:
    """Settings of a version's model. The LLM is the candidate that `choose` selected."""
    settings = config["models"][name]
    if name != "llm":
        return settings
    if config["chosen_llm"] is None:
        raise ValueError("Run choose first and set chosen_llm in the configuration")
    return {**settings, **config["llm_candidates"][config["chosen_llm"]]}


def silver_examples(records: list[dict], lexicon, context: int) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Texts, labels and CV position of the silver passages."""
    texts, labels, owner = [], [], []
    for i, record in enumerate(records):
        spans = silver_passages(record, lexicon)
        texts += [render(record, s, context) for s in spans]
        labels.append(passage_labels(spans, record["evidence"], record["levels"], complete=False))
        owner += [i] * len(spans)
    return texts, np.concatenate(labels), np.array(owner)


def silver_split(records: list[dict], owner: np.ndarray, stop_folds: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    labels = np.array([[r["levels"][g] for g in GROUPS] for r in records])
    fit, stop = folds(labels, np.arange(len(records)), stop_folds, seed)[0]
    return np.flatnonzero(np.isin(owner, fit)), np.flatnonzero(np.isin(owner, stop))


def build_model(encoder: tier2.Encoder, dropout: float, device) -> tier2.Model:
    kind = LastTokenModel if isinstance(encoder, Decoder) else tier2.Model
    return kind(encoder.build(), "coral", dropout).to(device)


def run_checker(config: dict, dev: DevSet, run_dir: Path, version_name: str, device, repeats: list, splits: list, seeds: list[int],
                silver: list[dict], lexicon, loader=load_checker, log=print) -> tuple[list[dict], list[dict]]:
    """Outcomes of every fold of a trained checker, and the records of the silver step. Finished folds are read back."""
    chosen = config["versions"][version_name]
    spec = model_spec(config, chosen["model"])
    encoder, context = loader(chosen["model"], spec), config["context_chars"]
    pad, cfg = encoder.special[2], {**config["training"], **spec["training"], "freeze_encoder": False}
    if chosen["silver"]:
        silver_texts, silver_labels, silver_owner = silver_examples(silver, lexicon, context)
        silver_docs = tokenize(silver_texts, encoder)
        log(f"{len(silver_docs)} silver passages", flush=True)
    outcomes, pretraining = [], []
    for r, seed in enumerate(seeds):
        paths = [run_dir / "folds" / f"seed{seed}-fold{f}.json" for f in range(len(splits[r]))]
        info_path = run_dir / "folds" / f"silver-seed{seed}.json"
        if not all(p.exists() for p in paths):
            spans = repeats[r]
            owner = np.array([i for i, found in enumerate(spans) for _ in found])
            labels = np.concatenate([passage_labels(found, branch_e.gold_spans_by_group(record), {}, complete=True)
                                     for record, found in zip(dev.records, spans)])
            docs = tokenize([render(record, s, context) for record, found in zip(dev.records, spans) for s in found], encoder)
            tier2.seed_everything(seed)
            model, silver_head = build_model(encoder, cfg["dropout"], device), None
            if chosen["silver"]:
                started = time.time()
                fit, stop = silver_split(silver, silver_owner, cfg["stop_folds"], seed)
                silver_head = PassageHead(silver_labels[fit], cfg["min_support"], device)
                model.start_at(silver_head.prior)
                info = tier2.fine_tune(model, silver_head, silver_docs, silver_labels, fit, stop, {**cfg, **spec["pretraining"]},
                                       pad, device, seed)
                info_path.write_text(json.dumps({"seed": seed, "fit": len(fit), "stop": len(stop), **info,
                                                 "seconds": round(time.time() - started, 1)}), encoding="utf-8")
                log(f"{version_name} seed {seed}, silver step: {info_path.read_text(encoding='utf-8')}", flush=True)
            state = tier2.trained_state(model)
            for f, (train, test) in enumerate(splits[r]):
                if paths[f].exists():
                    continue
                started = time.time()
                if device.type == "cuda":
                    torch.cuda.reset_peak_memory_stats()
                fit_cvs, stop_cvs = tier2.split_training(dev, train, {**cfg, "train_fraction": 1.0}, seed * 100 + f)
                fit, stop, held_out = (np.flatnonzero(np.isin(owner, cvs)) for cvs in (fit_cvs, stop_cvs, test))
                tier2.seed_everything(seed * 100 + f)
                tier2.restore(model, state)
                head = PassageHead(labels[fit], cfg["min_support"], device, silver_head)
                if silver_head is None:
                    model.start_at(head.prior)
                info = tier2.fine_tune(model, head, docs, labels, fit, stop, cfg, pad, device, seed * 100 + f)
                logits = tier2.predict_logits(model, docs, held_out, cfg["max_tokens"], pad, device).cpu().numpy()
                paths[f].write_text(json.dumps({
                    "ids": [dev.ids[i] for i in test], "owner": [dev.ids[i] for i in owner[held_out]],
                    "at_least": np.round(head.at_least(logits), 5).tolist(), "fit": len(fit), "stop": len(stop), **info,
                    "seconds": round(time.time() - started, 1), "gpu_memory_gb": tier2._gpu_memory_gb(device)}), encoding="utf-8")
                log(f"{version_name} seed {seed} fold {f}: {info['epochs']} epochs (best {info['best_epoch']}), "
                    f"{time.time() - started:.0f} s", flush=True)
            del model
            tier2._release(device)
        for f, path in enumerate(paths):
            outcomes.append({"repeat": r, "fold": f, **json.loads(path.read_text(encoding="utf-8"))})
        if chosen["silver"]:
            pretraining.append(json.loads(info_path.read_text(encoding="utf-8")))
    return outcomes, pretraining


def assemble(dev: DevSet, repeats: list, splits: list, outcomes: list[dict]) -> tuple[np.ndarray, np.ndarray, list]:
    """Levels, confidences and evidence per repeat from the passage probabilities of the folds."""
    shape = (len(repeats), *dev.labels.shape)
    levels, confidence = np.zeros(shape, dtype=int), np.zeros(shape)
    evidence = [[{} for _ in dev.records] for _ in repeats]
    position = {document: i for i, document in enumerate(dev.ids)}
    for out in outcomes:
        r, test = out["repeat"], splits[out["repeat"]][out["fold"]][1]
        owner = np.array([position[i] for i in out["owner"]], dtype=int)
        expected = [i for i in test for _ in repeats[r][i]]
        if out["ids"] != [dev.ids[i] for i in test] or sorted(owner.tolist()) != sorted(expected):
            raise ValueError(f"Repeat {r}, fold {out['fold']} holds other CVs or passages")
        at_least = np.array(out["at_least"]).reshape(-1, len(GROUPS), THRESHOLDS)
        fold_levels, fold_confidence = cv_levels(at_least, owner, len(dev.records))
        levels[r, test], confidence[r, test] = fold_levels[test], fold_confidence[test]
        for i in test:
            evidence[r][i] = evidence_of(repeats[r][i], at_least[owner == i], levels[r, i])
    return levels, confidence, evidence


def run_untrained(config: dict, dev: DevSet, repeats: list, splits: list) -> list[dict]:
    """The chosen LLM without training, asked about every passage and group."""
    model, tokenizer = load_llm(model_spec(config, "llm"))
    texts = [[[render(record, s, config["context_chars"]) for s in found] for record, found in zip(dev.records, spans)]
             for spans in repeats]
    unique = sorted({t for spans in texts for found in spans for t in found})
    framework = from_seed(baselines._path(config["framework"]["seed"]))
    known = dict(zip(unique, untrained_probabilities(model, tokenizer, framework, unique, config["question_batch"])))
    return [{"repeat": r, "fold": f, "ids": [dev.ids[i] for i in test], "owner": [dev.ids[i] for i in test for _ in texts[r][i]],
             "at_least": [known[t].tolist() for i in test for t in texts[r][i]]}
            for r, repeat in enumerate(splits) for f, (_, test) in enumerate(repeat)]


def run_tier1(config: dict, dev: DevSet, splits: list, seeds: list[int], silver: list[dict], jobs: int) -> tuple[np.ndarray, np.ndarray]:
    """logreg-cumulative with the silver CVs added to every training fold."""
    texts = [r["text"] for r in dev.records] + [s["text"] for s in silver]
    labels = np.concatenate([dev.labels, [[s["levels"][g] for g in GROUPS] for s in silver]])
    groups = np.concatenate([dev.groups, dev.groups.max() + 1 + np.arange(len(silver))])
    extra = np.arange(len(dev.records), len(texts))
    extended = [[(np.concatenate([train, extra]), test) for train, test in repeat] for repeat in splits]
    result = baselines.run_tier1(texts, labels, groups, extended, config["tier1"],
                                 tuple(config["evaluation"]["learnable_groups"]), seeds, jobs)
    model, = tier1.variants(config["tier1"])
    return result[model]["levels"][:, :len(dev.records)], result[model]["confidence"][:, :len(dev.records)]


@torch.no_grad()
def bits_per_character(model, tokenizer, texts: list[str]) -> float:
    bits = 0.0
    for text in texts:
        ids = torch.tensor([[tokenizer.bos_token_id, *tokenizer.encode(text, add_special_tokens=False)]],
                           device=next(model.parameters()).device)
        logits = model(input_ids=ids).logits[0, :-1].float()
        bits += float(F.cross_entropy(logits, ids[0, 1:], reduction="sum")) / math.log(2)
    return bits / sum(map(len, texts))


def choose(config: dict, silver: list[dict]) -> dict:
    spec = config["choice"]
    texts = [r["text"][:spec["characters"]] for r in silver if r["language"] == "vi"][:spec["documents"]]
    result = {}
    for name, candidate in config["llm_candidates"].items():
        try:
            model, tokenizer = load_llm(candidate)
            result[name] = {"bits_per_character": round(bits_per_character(model, tokenizer, texts), 4)}
            del model
        except (RuntimeError, ValueError, OSError, ImportError) as error:
            result[name] = {"error": f"{type(error).__name__}: {error}"[:500]}
        tier2._release(torch.device("cuda"))
    return result


def timing(config: dict, silver: list[dict], lexicon, gold_count: int, device, loader=load_checker) -> dict:
    """Seconds per training passage and per predicted passage of the LLM checker, and the projected hours per seed."""
    spec, sample = model_spec(config, "llm"), config["timing_passages"]
    encoder = loader("llm", spec)
    cfg = {**config["training"], **spec["training"], "epochs": 1, "freeze_encoder": False}
    texts, labels, _ = silver_examples(silver, lexicon, config["context_chars"])
    index = np.random.default_rng(0).permutation(len(texts))[:sample]
    docs = tokenize([texts[i] for i in index], encoder)
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats()
    model, head = build_model(encoder, cfg["dropout"], device), PassageHead(labels[index], cfg["min_support"], device)
    started = time.time()
    tier2.fine_tune(model, head, docs, labels[index], np.arange(len(docs)), np.arange(0), cfg, encoder.special[2], device, 0)
    train_seconds = (time.time() - started) / len(docs)
    started = time.time()
    tier2.predict_logits(model, docs, np.arange(len(docs)), cfg["max_tokens"], encoder.special[2], device)
    predict_seconds = (time.time() - started) / len(docs)
    share = 1 - 1 / cfg["stop_folds"]
    silver_step = spec["pretraining"]["epochs"] * len(texts) * (share * train_seconds + (1 - share) * predict_seconds)
    outer = config["evaluation"]["folds"]
    in_fold = gold_count * (outer - 1) / outer
    gold_step = outer * spec["training"]["epochs"] * in_fold * (share * train_seconds + (1 - share) * predict_seconds)
    return {"silver_passages": len(texts), "gold_passages": gold_count, "seconds_per_training_passage": round(train_seconds, 3),
            "seconds_per_predicted_passage": round(predict_seconds, 3), "gpu_memory_gb": tier2._gpu_memory_gb(device),
            "hours_per_seed_at_most": round((silver_step + gold_step + gold_count * predict_seconds) / 3600, 2)}


def decide(dev: DevSet, runs: dict[str, np.ndarray], config: dict) -> dict:
    """Parts A to C of the protocol. `runs` holds the levels of each version, of e-current, tier0 and tier3."""
    evaluation, limits = config["evaluation"], config["criteria"]
    learnable = tuple(evaluation["learnable_groups"])
    keywords = [r["provenance"]["primary_keyword"] for r in dev.records]
    families = {name: np.array([k in members for k in keywords]) for name, members in config["families"].items()}
    samples = metrics.bootstrap(dev.labels, {n: list(v) for n, v in runs.items()}, evaluation["bootstrap"],
                                evaluation["bootstrap_seed"], learnable)
    against = {ref: metrics.difference_intervals(samples, ref) for ref in ("e-current", "tier0", "tier3", "check-xlmr")
               if ref in runs}
    high = dev.labels >= 2
    versions = {}
    for name, levels in runs.items():
        scores = metrics.repeated(dev.labels, list(levels), learnable)
        entry = {"metrics": {m: scores[m]["mean"] for m in REPORTED},
                 "missed": {f: missed(dev.labels, levels, rows) for f, rows in families.items()},
                 "high_levels_recognised": float(np.mean([(v[high] >= 2).mean() for v in levels])),
                 "difference_ci95": {ref: {m: d[name][m] for m in SCORES} for ref, d in against.items() if ref != name}}
        versions[name] = entry
    current = versions["e-current"]["metrics"]["false_evidence_rate"]
    for name in set(CANDIDATES) & set(runs):
        entry = versions[name]
        ci = entry["difference_ci95"]
        entry["criteria"] = {
            "1 above e-current": all(ci["e-current"][m][0] > 0 for m in SCORES),
            "2 above Tier 0": all(ci["tier0"][m][0] > 0 for m in SCORES),
            "3 missed by job family": all(entry["missed"][f] <= limit for f, limit in limits["max_missed"].items()),
            "4 false evidence": entry["metrics"]["false_evidence_rate"] <= current,
        }
        entry["passed"] = all(entry["criteria"].values())
        if entry["passed"]:
            lowest = min(ci["tier3"][m][0] for m in SCORES)
            entry["against_tier3"] = ("better" if lowest > 0 else "not meaningfully worse" if lowest > limits["tier3_margin"]
                                      else "gap reported")
    passed = [n for n in CANDIDATES if n in versions and versions[n]["passed"]]
    if len(passed) == 2:
        clearly = all(versions["check-llm"]["difference_ci95"]["check-xlmr"][m][0] > 0 for m in SCORES)
        chosen = "check-llm" if clearly else "check-xlmr"
    else:
        chosen = passed[0] if passed else "e-current"
    return {"versions": versions, "chosen": chosen}


def render_decision(decision: dict) -> str:
    lines = ["# Branch E with a checker", "", "| Version | Macro-F1 (5 groups) | QWK | MAE | False evidence | Level 2–3 recognised | Missed by job family |",
             "|---|---|---|---|---|---|---|"]
    for name, v in decision["versions"].items():
        m = v["metrics"]
        lines.append(f"| {name} | {m['macro_f1_learnable']:.3f} | {m['qwk']:.3f} | {m['mae']:.3f} | {m['false_evidence_rate']:.3f} | "
                     f"{v['high_levels_recognised']:.2f} | " + "; ".join(f"{f} {x:.2f}" for f, x in v["missed"].items()) + " |")
    for name, v in decision["versions"].items():
        if "criteria" in v:
            lines += ["", f"**{name}**: {'passed' if v['passed'] else 'failed'}"
                      + (f"; against Tier 3: {v['against_tier3']}" if v["passed"] else "")]
            lines += [f"- {c}: {'yes' if ok else 'no'}" for c, ok in v["criteria"].items()]
            lines += [f"- against {ref}: " + ", ".join(f"{m} {lo:+.3f} to {hi:+.3f}" for m, (lo, hi) in d.items())
                      for ref, d in v["difference_ci95"].items()]
    return "\n".join(lines + ["", f"Branch E becomes: **{decision['chosen']}**"]) + "\n"


def libraries() -> dict:
    found = {}
    for name in ("torch", "transformers", "peft", "bitsandbytes"):
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            pass
    return found


def write_run(run_dir: Path, dev: DevSet, name: str, seeds: list[int], levels: np.ndarray, confidence: np.ndarray,
              evidence: list | None, result: dict) -> None:
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for r, seed in enumerate(seeds):
            for i, document in enumerate(dev.ids):
                row = {"model": name, "repeat": r, "seed": seed, "id": document, "levels": dict(zip(GROUPS, levels[r, i].tolist())),
                       "confidence": dict(zip(GROUPS, np.round(confidence[r, i], 4).tolist()))}
                handle.write(json.dumps({**row, "spans": evidence[r][i]} if evidence else row) + "\n")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def train(config: dict, dev: DevSet, name: str, run_dir: Path, started: datetime, jobs: int) -> dict:
    evaluation = config["evaluation"]
    chosen = config["versions"][name]
    seeds = evaluation["seeds"][:chosen.get("repeats", len(evaluation["seeds"]))]
    splits = repeated_folds(dev.labels, dev.groups, evaluation["folds"], evaluation["seeds"])
    result = {"version": name, "dataset": dev.version, "manifest_sha256": dev.manifest_sha256, "documents": len(dev.records),
              "folds_sha256": fold_sha256(splits, dev.ids), "started_at": started.isoformat(), "seeds": seeds,
              "libraries": libraries()}
    splits = splits[:len(seeds)]
    silver = load_silver(config["silver"]) if chosen["silver"] else []
    evidence = None
    if chosen["model"] == "tier1":
        levels, confidence = run_tier1(config, dev, splits, seeds, silver, jobs)
    else:
        phase7 = yaml.safe_load((baselines._path(config["runs"]["branch_e"]) / "config.yaml").read_text(encoding="utf-8"))
        lexicon = tier0.Lexicon.load(baselines._path(phase7["tier0"]["lexicon"]))
        repeats = gold_passages(dev, baselines._path(config["runs"]["spans"]), "xlmr", seeds, splits, lexicon,
                                phase7["branch_e"]["bio"]["training"])
        if chosen["trained"]:
            outcomes, result["silver_step"] = run_checker(config, dev, run_dir, name, torch.device("cuda"), repeats, splits, seeds,
                                                          silver, lexicon)
            result["folds"] = [{k: v for k, v in o.items() if k not in ("ids", "owner", "at_least")} for o in outcomes]
        else:
            outcomes = run_untrained(config, dev, repeats, splits)
        levels, confidence, evidence = assemble(dev, repeats, splits, outcomes)
        spans = [branch_e.evaluate_spans(dev.records, e, l) for e, l in zip(evidence, levels)]
        result["evidence"] = {k: float(np.mean([s[k] for s in spans])) for k in ("precision", "recall", "f1")}
        if chosen["model"] == "llm":
            result["llm"] = config["chosen_llm"]
    scores = metrics.repeated(dev.labels, list(levels), tuple(evaluation["learnable_groups"]))
    result["metrics"] = {m: scores[m] for m in REPORTED}
    write_run(run_dir, dev, name, seeds, levels, confidence, evidence, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("choose", "timing", "train", "decide"):
        commands.add_parser(command).add_argument("config", type=Path)
    training, deciding = commands.choices["train"], commands.choices["decide"]
    training.add_argument("--version", required=True)
    training.add_argument("--resume", type=Path, help="run directory of an interrupted run")
    training.add_argument("--jobs", type=int, default=-1, help="parallel folds of tier1-silver (default: all CPUs)")
    deciding.add_argument("runs", type=Path, nargs="+", metavar="RUN")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))

    if args.command == "decide":
        reference = {key: compare.load_run(baselines._path(config["runs"][key])) for key in ("tier0", "tier3")}
        runs = {"tier0": compare.arrays(reference["tier0"], "tier0", dev.ids)[0][:1],
                "tier3": compare.arrays(reference["tier3"], config["runs"]["tier3_model"], dev.ids)[0],
                "e-current": load_levels(baselines._path(config["runs"]["e-current"]), dev.ids)["clean"]}
        for path in args.runs:
            stored = compare.load_run(path)
            name = stored["result"]["version"]
            if stored["result"]["manifest_sha256"] != dev.manifest_sha256 or name not in config["versions"] or name in runs:
                parser.error(f"{path} is a second run of {name} or a run on another dataset")
            runs[name] = compare.arrays(stored, name, dev.ids)[0]
        if not set(CANDIDATES) <= set(runs):
            parser.error("the decision needs the runs of " + " and ".join(CANDIDATES))
        decision = decide(dev, runs, config)
        decision["runs"] = [p.name for p in args.runs]
        report = render_decision(decision)
        (args.runs[-1] / "decision.json").write_text(json.dumps(decision, indent=2), encoding="utf-8")
        (args.runs[-1] / "decision.md").write_text(report, encoding="utf-8")
        print(report)
        return

    if not torch.cuda.is_available():
        parser.error("no CUDA GPU: run this on the PC")
    if args.command == "choose":
        print(json.dumps(choose(config, load_silver(config["silver"])), indent=2))
        return
    if args.command == "timing":
        phase7 = yaml.safe_load((baselines._path(config["runs"]["branch_e"]) / "config.yaml").read_text(encoding="utf-8"))
        lexicon = tier0.Lexicon.load(baselines._path(phase7["tier0"]["lexicon"]))
        seeds = config["evaluation"]["seeds"][:1]
        splits = repeated_folds(dev.labels, dev.groups, config["evaluation"]["folds"], seeds)
        first, = gold_passages(dev, baselines._path(config["runs"]["spans"]), "xlmr", seeds, splits, lexicon,
                               phase7["branch_e"]["bio"]["training"])
        print(json.dumps(timing(config, load_silver(config["silver"]), lexicon, sum(map(len, first)), torch.device("cuda")), indent=2))
        return

    if args.version not in config["versions"]:
        parser.error("versions: " + ", ".join(config["versions"]))
    started = datetime.now(timezone.utc)
    digest = hashlib.sha256(config_text.encode()).hexdigest()[:8]
    run_dir = args.resume or baselines._path(config["output"]) / f"{started:%Y%m%dT%H%M%SZ}-{args.version}-{digest}"
    if args.resume and (args.resume / "config.yaml").read_text(encoding="utf-8") != config_text:
        parser.error("the run to resume used another configuration")
    (run_dir / "folds").mkdir(parents=True, exist_ok=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    (run_dir / "environment.json").write_text(json.dumps(baselines.environment(), indent=2), encoding="utf-8")
    result = train(config, dev, args.version, run_dir, started, args.jobs)
    print(json.dumps({k: v["mean"] for k, v in result["metrics"].items()}, indent=2))
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
