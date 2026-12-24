"""Tier 3: an LLM labels each CV against the annotation guide, zero-shot and few-shot (thesis §2.9, §3.6).

The prompt carries the seven groups with their indicators and rubric, the four levels, the level-0 rules
and the boundary rules of guide v4, and asks for one JSON object with, per group, `level`, `confidence`,
`rationale`, `rationale_span` (exact quotes with an indicator code) and `missing_indicators` (the
indicators of the next level up that the CV does not show). Few-shot examples are development CVs with
their gold labels and spans, taken from the training folds of the CV being labelled, so no CV is ever its
own example; the locked test set is not read.

Each mode runs `repeats` times at a low temperature, to measure stability. Every quote is looked up in the
CV text; one that cannot be found is a hallucinated span, reported separately and never used as evidence.
A reply that stays invalid after one repair, a missing group or an invalid level counts as level 0 with
confidence 0. Confidence is the model's own, uncalibrated (calibration is Phase 7).

Only de-identified text is sent: a run refuses to start if any CV it would send, as input or as an
example, still has a detectable identifier or did not go through preprocessing. It also refuses a model
that annotated the dataset, whose labels it would be grading. Replies are cached under
data/cv-private/ (they quote CV text), so a rerun reuses them instead of paying again.

Usage: CV_TIER3_API_KEY=... python -m cv_analyzer.research.tier3 CONFIG.yaml [--limit N] [--out DIR]
"""
import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

import numpy as np
import yaml

from ..annotation import align, guard, prompts
from ..annotation.annotate import _level, _parse
from ..annotation.framework import from_seed
from ..annotation.llm import AnnotatorProfile, LlmUnavailable, complete
from . import baselines, tier0
from .dataset import GROUPS
from .eval.data import DevSet, load_dev
from .eval.folds import folds

PROMPT_VERSION = "tier3-v1"
GUIDELINE = "cv-guide-v4"
MODES = ("zero_shot", "few_shot")
MAX_QUOTES_PER_GROUP = 3
MAX_QUOTE_CHARS = 300
RETRIES = 4

_ROUTE = """Work group by group. For each group, read its indicators and rubric, decide the level, then \
quote the passages that support it.

Return only a JSON object:
{"groups": [{"group": "<GROUP CODE>", "level": <0-3>, "confidence": <0.0-1.0>, "rationale": "<one sentence>",
             "rationale_span": [{"quote": "<exact CV passage>", "indicator": "<INDICATOR CODE>"}],
             "missing_indicators": ["<INDICATOR CODE>", ...]}]}
List all seven groups, in the order given.
- confidence: your probability, from 0 to 1, that the level is right.
- rationale_span: the evidence quotes; empty for level 0.
- missing_indicators: the codes of the group's indicators one level above the level you gave that the CV \
does not show, most important first; empty for level 3."""


class Tier3Error(Exception):
    pass


def system_prompt() -> str:
    return prompts._RULES_V4.format(guideline=GUIDELINE) + prompts._BOUNDARY_RULES_V4 + "\n\n" + _ROUTE


def _gold_quotes(record: dict, group: str) -> list[tuple[str, str | None]]:
    seen, quotes = set(), []
    for span in record["gold"][group]["spans"]:
        if (span["start"], span["end"]) in seen:
            continue
        seen.add((span["start"], span["end"]))
        quotes.append((record["text"][span["start"]:span["end"]][:MAX_QUOTE_CHARS], span.get("indicator")))
    return quotes[:MAX_QUOTES_PER_GROUP]


def render_example(number: int, record: dict) -> str:
    lines = [f"Example {number}:", "<cv>", record["text"], "</cv>", "Gold labels:"]
    for group in GROUPS:
        level = record["gold"][group]["level"]
        quotes = "; ".join(f'"{quote}" ({indicator})' for quote, indicator in _gold_quotes(record, group))
        lines.append(f"- {group} {level}" + (f": {quotes}" if level and quotes else ""))
    return "\n".join(lines)


def messages(framework: dict, text: str, examples: list[dict] = ()) -> list[dict]:
    user = prompts.render_framework(framework)
    if examples:
        user += ("\n\nLabelled examples from the training data, with the gold labels and evidence an adjudicated "
                 "annotation gave them under the guide:\n\n" + "\n\n".join(
                     render_example(n, r) for n, r in enumerate(examples, 1)))
    user += "\n\nCV:\n<cv>\n" + text + "\n</cv>"
    return [{"role": "system", "content": system_prompt()}, {"role": "user", "content": user}]


def choose_examples(records: list[dict], labels: np.ndarray, shots: int, max_chars: int, seed: int) -> list[int]:
    """Indices of few-shot examples: one CV with no evidence, then CVs that add the most (group, level) pairs.

    Only CVs up to max_chars are considered, to keep the prompt short; ties go to a seeded order.
    """
    order = [int(i) for i in np.random.default_rng(seed).permutation(len(records))
             if len(records[i]["text"]) <= max_chars]
    pairs = {i: {(g, int(level)) for g, level in enumerate(labels[i]) if level > 0} for i in order}
    chosen = []
    empty = next((i for i in order if not pairs[i]), None)
    if shots > 1 and empty is not None:
        chosen.append(empty)
    covered: set = set()
    while len(chosen) < shots:
        best = max((i for i in order if i not in chosen), key=lambda i: len(pairs[i] - covered), default=None)
        if best is None:
            break
        chosen.append(best)
        covered |= pairs[best]
    return chosen


def check(reply: str | None, framework: dict, text: str) -> dict:
    """Levels, confidences, located spans and problems per group from one reply."""
    groups = _parse(reply) if reply is not None else None
    by_code = {}
    for item in groups or []:
        if isinstance(item, dict) and isinstance(item.get("group"), str):
            by_code.setdefault(item["group"].strip().upper(), item)
    result = {"parsed": groups is not None, "groups": {}}
    for group in framework["groups"]:
        code = group["code"]
        indicators = {i["code"] for i in group["indicators"]}
        item = by_code.get(code) or {}
        level = _level(item.get("level"))
        confidence = item.get("confidence")
        confidence = float(confidence) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) \
            and 0 <= confidence <= 1 else None
        spans, evidence, quotes, hallucinated = [], [], 0, 0
        entries = item.get("rationale_span") if isinstance(item.get("rationale_span"), list) else []
        for entry in entries:
            quote = entry.get("quote") if isinstance(entry, dict) else entry
            if not isinstance(quote, str):
                continue
            quotes += 1
            located = align.locate(text, quote)
            if located is None:
                hallucinated += 1
            else:
                spans.append(located)
                indicator = entry.get("indicator") if isinstance(entry, dict) else None
                evidence.append({"start": located[0], "end": located[1],
                                 "indicator": indicator if indicator in indicators else None})
        missing = item.get("missing_indicators") if isinstance(item.get("missing_indicators"), list) else []
        result["groups"][code] = {
            "level": level, "confidence": confidence, "spans": spans, "evidence": evidence, "quotes": quotes,
            "hallucinated": hallucinated,
            "missing_indicators": [m for m in missing if isinstance(m, str) and m in indicators],
            "valid": code in by_code and level is not None,
        }
    result["valid"] = result["parsed"] and all(g["valid"] for g in result["groups"].values())
    return result


def refuse_unsafe(records: list[dict]) -> None:
    """Raise before anything is sent if a CV is not de-identified (thesis §2.4.3)."""
    unsafe = [r["id"] for r in records if not r.get("preprocessing_version") or guard.residual_identifiers(r["text"])]
    if unsafe:
        raise Tier3Error(f"{len(unsafe)} CVs are not safe to send to an LLM: {', '.join(unsafe[:5])}")


def refuse_annotator_model(records: list[dict], model: str) -> None:
    annotators = {a.get("model") for r in records for a in r.get("annotations") or []}
    if model in annotators:
        raise Tier3Error(f"{model} annotated this dataset; Tier 3 would be grading its own labels")


class CachedClient:
    """complete() with retries, a reply cache on disk and the latency of the original call.

    Repeat r uses seed + r, so repeated runs are reproducible yet not copies of each other.
    """

    def __init__(self, profile: AnnotatorProfile, cache_dir: Path, complete_fn=complete, sleep=time.sleep):
        self.profile, self.cache_dir, self.complete_fn, self.sleep = profile, Path(cache_dir), complete_fn, sleep
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def key(self, conversation: list[dict], repeat: int) -> str:
        identity = {"base_url": self.profile.base_url, "model": self.profile.model,
                    "temperature": self.profile.temperature, "seed": self.profile.seed,
                    "max_tokens": self.profile.max_tokens, "json_mode": self.profile.json_mode,
                    "extra_body": self.profile.extra_body,
                    "messages": conversation, "repeat": repeat}
        return hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def __call__(self, conversation: list[dict], repeat: int) -> dict:
        path = self.cache_dir / f"{self.key(conversation, repeat)}.json"
        if path.exists():
            return {**json.loads(path.read_text(encoding="utf-8")), "cached": True}
        profile = self.profile if self.profile.seed is None else replace(self.profile, seed=self.profile.seed + repeat)
        for attempt in range(RETRIES):
            started = time.perf_counter()
            try:
                reply, usage = self.complete_fn(profile, conversation)
                break
            except LlmUnavailable:
                if attempt == RETRIES - 1:
                    raise
                self.sleep(2 ** (attempt + 1))
        entry = {"reply": reply, "usage": usage, "latency_s": round(time.perf_counter() - started, 3)}
        path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        return {**entry, "cached": False}


def label(client: CachedClient, framework: dict, record: dict, examples: list[dict], repeat: int) -> dict:
    """One labelling of one CV: up to one repair, then the checked result and its cost."""
    conversation = messages(framework, record["text"], examples)
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    latency, attempts, first_valid, cost, providers = 0.0, 0, None, 0.0, set()
    for attempt in range(2):
        response = client(conversation, repeat)
        attempts += 1
        latency += response["latency_s"]
        reported = response["usage"] or {}
        for key in usage:
            usage[key] += int(reported.get(key) or 0)
        cost = cost + reported["cost"] if isinstance(reported.get("cost"), (int, float)) and cost is not None else None
        if reported.get("provider"):
            providers.add(reported["provider"])
        checked = check(response["reply"], framework, record["text"])
        first_valid = checked["valid"] if first_valid is None else first_valid
        if checked["parsed"]:
            break
        conversation = conversation + [{"role": "assistant", "content": response["reply"]},
                                       prompts.repair_message("not a JSON object with a groups list")]
    return {"id": record["id"], "attempts": attempts, "valid_first": first_valid, "valid": checked["valid"],
            "usage": usage, "cost_usd": cost, "providers": sorted(providers), "latency_s": round(latency, 3),
            "groups": checked["groups"]}


def arrays(outcomes: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Levels and confidences (documents, 7); an invalid cell is level 0 with confidence 0."""
    levels = np.array([[o["groups"][g]["level"] or 0 for g in GROUPS] for o in outcomes], dtype=int)
    confidence = np.array([[o["groups"][g]["confidence"] if o["groups"][g]["level"] is not None
                            and o["groups"][g]["confidence"] is not None else 0.0 for g in GROUPS] for o in outcomes])
    return levels, confidence


def _overlaps(span: tuple[int, int], others: list[dict]) -> bool:
    return any(span[0] < o["end"] and o["start"] < span[1] for o in others)


def operations(outcomes: list[list[dict]], records: list[dict], prices: dict) -> dict:
    """Table 3.6 figures and the span checks for one mode; outcomes[r][i] is repeat r of document i."""
    calls = [o for repeat in outcomes for o in repeat]
    cells = [(o["groups"][g], records[i]["gold"][g]) for repeat in outcomes for i, o in enumerate(repeat) for g in GROUPS]
    quotes = sum(c["quotes"] for c, _ in cells)
    claimed = [(c, gold) for c, gold in cells if c["level"]]
    right = [(c, gold) for c, gold in claimed if c["level"] == gold["level"]]
    levels = [arrays(repeat)[0] for repeat in outcomes]
    pairs = [float((a == b).mean()) for a, b in combinations(levels, 2)]
    tokens_in = np.array([o["usage"]["prompt_tokens"] for o in calls])
    tokens_out = np.array([o["usage"]["completion_tokens"] for o in calls])
    latency = np.array([o["latency_s"] for o in calls])
    cost = None
    if all(o.get("cost_usd") is not None for o in calls):
        cost = float(np.mean([o["cost_usd"] for o in calls]))
    elif prices.get("input") is not None and prices.get("output") is not None:
        cost = float(np.mean(tokens_in * prices["input"] + tokens_out * prices["output"]) / 1e6)
    providers: dict[str, int] = {}
    for o in calls:
        for provider in o.get("providers") or ["(not reported)"]:
            providers[provider] = providers.get(provider, 0) + 1
    return {
        "calls": len(calls),
        "json_valid_first": float(np.mean([o["valid_first"] for o in calls])),
        "json_valid": float(np.mean([o["valid"] for o in calls])),
        "repaired": int(sum(o["attempts"] > 1 for o in calls)),
        "stability_pairwise": float(np.mean(pairs)) if pairs else None,
        "stability_all_repeats": float(np.mean(np.all([lv == levels[0] for lv in levels], axis=0))) if pairs else None,
        "tokens_in_mean": float(tokens_in.mean()), "tokens_out_mean": float(tokens_out.mean()),
        "cost_per_cv_usd": cost, "providers": providers,
        "latency_p50_s": float(np.percentile(latency, 50)), "latency_p95_s": float(np.percentile(latency, 95)),
        "quotes": int(quotes),
        "hallucinated_quote_rate": sum(c["hallucinated"] for c, _ in cells) / quotes if quotes else None,
        "unsupported_level_rate": float(np.mean([not c["spans"] for c, _ in claimed])) if claimed else None,
        "right_level_wrong_span_rate": float(np.mean([not any(_overlaps(s, gold["spans"]) for s in c["spans"])
                                                      for c, gold in right])) if right else None,
        "missing_indicators_given": float(np.mean([bool(c["missing_indicators"]) for c, _ in cells
                                                   if c["level"] is not None and c["level"] < 3])),
    }


def _fmt(value, digits=2, percent=False) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.{max(digits - 2, 0)}f}%" if percent else f"{value:.{digits}f}"


def table_3_6(result: dict, config: dict, documents: int) -> str:
    lines = ["| Cấu hình | Macro-F1 | QWK | JSON hợp lệ | Độ ổn định | Chi phí/CV |", "|---|---|---|---|---|---|"]
    for mode in result["modes"]:
        ops = result["operations"][mode]
        cost = "—" if ops["cost_per_cv_usd"] is None else f"${ops['cost_per_cv_usd']:.4f}"
        lines.append(f"| {'Zero-shot' if mode == 'zero_shot' else 'Few-shot'} | "
                     f"{baselines._cell(result, f'tier3-{mode}', 'macro_f1')} | {baselines._cell(result, f'tier3-{mode}', 'qwk')} | "
                     f"{_fmt(ops['json_valid_first'], 3, True)} | {_fmt(ops['stability_all_repeats'], 3, True)} | {cost} |")
    t3 = config["tier3"]
    lines += ["", f"- {result['dataset']}: {documents} development CVs; the locked test set was not read.",
              f"- Model {t3['model']} at {t3['base_url'].split('/')[2]}, prompt {PROMPT_VERSION}, temperature "
              f"{t3['temperature']}, {t3['repeats']} runs per mode; few-shot uses {t3['shots']} examples from the "
              "CV's training folds.",
              "- Macro-F1 and QWK: mean ± SD over runs (95% bootstrap CI over documents).",
              "- JSON hợp lệ: first replies that parse with a valid level for all seven groups.",
              "- Độ ổn định: CV × group cells with the same level in every run."]
    return "\n".join(lines) + "\n"


def details(result: dict) -> str:
    rows = [("calls", "calls", 0, False), ("JSON valid, first reply", "json_valid_first", 3, True),
            ("JSON valid after one repair", "json_valid", 3, True), ("replies repaired", "repaired", 0, False),
            ("same level, pairs of runs", "stability_pairwise", 3, True),
            ("same level, all runs", "stability_all_repeats", 3, True),
            ("input tokens per CV", "tokens_in_mean", 0, False), ("output tokens per CV", "tokens_out_mean", 0, False),
            ("cost per CV (USD)", "cost_per_cv_usd", 4, False), ("latency p50 (s)", "latency_p50_s", 1, False),
            ("latency p95 (s)", "latency_p95_s", 1, False), ("quotes", "quotes", 0, False),
            ("quotes not found in the CV (hallucinated)", "hallucinated_quote_rate", 3, True),
            ("levels 1–3 without a quote found in the CV", "unsupported_level_rate", 3, True),
            ("right level 1–3, no quote overlapping a gold span", "right_level_wrong_span_rate", 3, True),
            ("levels 0–2 with missing indicators", "missing_indicators_given", 3, True)]
    modes = result["modes"]
    lines = ["## Operations and evidence", "", "| | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
    for name, key, digits, percent in rows:
        lines.append(f"| {name} | " + " | ".join(_fmt(result["operations"][m][key], digits, percent) for m in modes) + " |")
    lines.append("")
    for m in modes:
        served = ", ".join(f"{p} ({n})" for p, n in sorted(result["operations"][m]["providers"].items()))
        lines.append(f"- Providers, {m} (calls): {served}")
    return "\n".join(lines) + "\n"


def _profile(config: dict) -> AnnotatorProfile:
    t3 = config["tier3"]
    if not t3.get("base_url") or not t3.get("model"):
        raise Tier3Error("set tier3.base_url and tier3.model in the configuration")
    return AnnotatorProfile(name="tier3", base_url=t3["base_url"].rstrip("/"), model=t3["model"],
                            api_key=os.environ.get("CV_TIER3_API_KEY", ""), prompt_version=PROMPT_VERSION,
                            temperature=float(t3["temperature"]), seed=t3.get("seed"),
                            json_mode=bool(t3.get("json_mode", True)), max_tokens=t3.get("max_tokens"),
                            extra_body=t3.get("extra_body"),
                            timeout_seconds=float(t3.get("timeout_seconds", 180)))


def run(config: dict, dev: DevSet, framework: dict, client: CachedClient, limit: int | None = None,
        log=print) -> tuple[dict, dict]:
    """Label the development CVs in every mode and repeat; return the evaluated result and the outcomes."""
    t3, evaluation = config["tier3"], config["evaluation"]
    refuse_annotator_model(dev.records, client.profile.model)
    fold_of, examples_of = np.zeros(len(dev.records), dtype=int), {}
    for f, (train, test) in enumerate(folds(dev.labels, dev.groups, evaluation["folds"], evaluation["seeds"][0])):
        fold_of[test] = f
        chosen = choose_examples([dev.records[i] for i in train], dev.labels[train], t3["shots"],
                                 t3["shot_max_chars"], evaluation["seeds"][0] + f)
        examples_of[f] = [dev.records[train[i]] for i in chosen]
    keep = np.arange(len(dev.records))[:limit]
    sent = [dev.records[i] for i in keep]
    if "few_shot" in t3["modes"]:
        sent += [r for f in set(fold_of[keep]) for r in examples_of[f]]
    refuse_unsafe(sent)
    dev_used = dev.subset(keep)
    tasks = [(mode, r, i) for mode in t3["modes"] for r in range(t3["repeats"]) for i in keep]

    def task(item):
        mode, repeat, i = item
        examples = examples_of[fold_of[i]] if mode == "few_shot" else []
        return label(client, framework, dev.records[i], examples, repeat)

    outcomes: dict = {mode: [[None] * len(keep) for _ in range(t3["repeats"])] for mode in t3["modes"]}
    position = {int(i): p for p, i in enumerate(keep)}
    with ThreadPoolExecutor(max_workers=t3["workers"]) as pool:
        for n, ((mode, repeat, i), outcome) in enumerate(zip(tasks, pool.map(task, tasks)), 1):
            outcomes[mode][repeat][position[int(i)]] = outcome
            if n % 50 == 0 or n == len(tasks):
                log(f"{n}/{len(tasks)} calls", flush=True)

    lexicon = tier0.Lexicon.load(baselines._path(config["tier0"]["lexicon"]))
    levels0, confidence0 = tier0.predict(dev_used.records, lexicon)
    models = {"tier0": {"levels": levels0[None], "confidence": confidence0[None], "params": None}}
    for mode in t3["modes"]:
        pairs = [arrays(repeat) for repeat in outcomes[mode]]
        models[f"tier3-{mode}"] = {"levels": np.stack([p[0] for p in pairs]),
                                   "confidence": np.stack([p[1] for p in pairs]), "params": None}
    result = {"dataset": dev.version, "manifest_sha256": dev.manifest_sha256, "documents": len(keep),
              "prompt_version": PROMPT_VERSION, "profile": client.profile.public(), "modes": list(t3["modes"]),
              "few_shot_examples": {str(f): [r["id"] for r in examples_of[f]] for f in sorted(examples_of)},
              **baselines.evaluate(dev_used, models, config),
              "operations": {mode: operations(outcomes[mode], dev_used.records, t3.get("price_per_million") or {})
                             for mode in t3["modes"]}}
    return result, {"models": models, "outcomes": outcomes, "dev": dev_used}


def _log_mlflow(config: dict, run_dir: Path, result: dict, environment: dict, run_name: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(f"sqlite:///{baselines._path(config['mlflow']['database'])}")
    experiment = config["mlflow"]["experiment"]
    if mlflow.get_experiment_by_name(experiment) is None:
        mlflow.create_experiment(experiment, artifact_location=baselines._path(config["mlflow"]["artifacts"]).as_uri())
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name):
        mlflow.set_tags({"dataset": result["dataset"], "git_commit": environment["git_commit"] or "",
                         "prompt_version": PROMPT_VERSION, "model": result["profile"]["model"]})
        mlflow.log_params({k: str(v) for k, v in config["tier3"].items() if k != "price_per_million"})
        for name, model in result["models"].items():
            with mlflow.start_run(run_name=name, nested=True):
                mlflow.log_metrics({f"{m}_mean": v["mean"] for m, v in model["metrics"].items() if not np.isnan(v["mean"])})
                ops = result["operations"].get(name.removeprefix("tier3-"), {})
                mlflow.log_metrics({k: v for k, v in ops.items() if isinstance(v, (int, float))})
        mlflow.log_artifacts(str(run_dir))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--limit", type=int, help="label only the first N development CVs (a spot-check)")
    parser.add_argument("--out", type=Path, help="parent directory for the run (default: the config's output)")
    args = parser.parse_args()
    config_text = args.config.read_text(encoding="utf-8")
    config = yaml.safe_load(config_text)
    profile = _profile(config)
    dev = load_dev(baselines._path(config["dataset"]["manifest"]), baselines._path(config["dataset"]["splits_dir"]))
    framework = from_seed(baselines._path(config["framework"]))
    started = datetime.now(timezone.utc)
    run_name = f"{started:%Y%m%dT%H%M%SZ}-{hashlib.sha256(config_text.encode()).hexdigest()[:8]}"
    run_dir = (args.out or baselines._path(config["output"])) / run_name
    client = CachedClient(profile, baselines._path(config["tier3"]["cache"]))
    result, raw = run(config, dev, framework, client, args.limit)
    result["started_at"] = started.isoformat()

    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(config_text, encoding="utf-8")
    environment = baselines.environment()
    (run_dir / "environment.json").write_text(json.dumps(environment, indent=2), encoding="utf-8")
    with (run_dir / "predictions.jsonl").open("w", encoding="utf-8") as handle:
        for name, model in raw["models"].items():
            for r in range(len(model["levels"])):
                for i, record in enumerate(raw["dev"].records):
                    handle.write(json.dumps({"model": name, "repeat": r, "id": record["id"],
                                             "levels": dict(zip(GROUPS, model["levels"][r, i].tolist())),
                                             "confidence": dict(zip(GROUPS, np.round(model["confidence"][r, i], 4).tolist()))}) + "\n")
    with (run_dir / "calls.jsonl").open("w", encoding="utf-8") as handle:
        for mode, repeats in raw["outcomes"].items():
            for r, outcomes in enumerate(repeats):
                for outcome in outcomes:
                    handle.write(json.dumps({"mode": mode, "repeat": r, **outcome}, ensure_ascii=False) + "\n")
    (run_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    table = table_3_6(result, config, result["documents"])
    (run_dir / "table-3-6.md").write_text(table, encoding="utf-8")
    (run_dir / "details.md").write_text(baselines.details(result, "Tier 3 details") + "\n" + details(result),
                                        encoding="utf-8")
    _log_mlflow(config, run_dir, result, environment, run_name)
    print(table)
    print(f"Run: {run_dir}")


if __name__ == "__main__":
    main()
