"""Seven-group inference with tier fallback, calibration and abstention (thesis §2.11, §2.15).

The bundle's fallback chain (Branch E → Tier 0, or Tier 3 → Tier 1 → Tier 0) is tried in order; a tier
that is not configured, fails, or exceeds its time budget passes the CV on, and every attempt is reported.

A group is NEEDS_REVIEW when its calibrated confidence is below the tier's threshold, or when a level
1–3 has no evidence span. Evidence is the Tier 3 quotes found in the text plus the Branch E spans of the
group, or the sentences the Tier 0 rules support where Branch E has none. Spans are half-open code-point
offsets into the stored text; the response quotes no text.
"""
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import replace
from urllib.parse import urlparse

from ..annotation import align, guard
from ..annotation.llm import AnnotatorProfile, LlmUnavailable, complete
from ..research import tier0, tier3
from ..research.calibration import apply_temperature
from .bundles import LoadedBundle

logger = logging.getLogger("cv_analyzer")
TIER3_ATTEMPTS = 2
_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tier3")


class InferenceRefused(Exception):
    """This CV cannot be analysed with this bundle; `code` is safe to return and log."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class TierUnavailable(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def tier3_configured() -> bool:
    return bool(os.environ.get("CV_TIER3_API_KEY", "").strip())


def tier3_budget_seconds() -> float:
    return float(os.environ.get("CV_TIER3_BUDGET_SECONDS") or 120)


def _tier3_profile(loaded: LoadedBundle) -> AnnotatorProfile:
    spec = loaded.bundle.manifest.get("tier3")
    if not spec or not tier3_configured():
        raise TierUnavailable("llm_not_configured")
    if spec["prompt_version"] != tier3.PROMPT_VERSION:
        raise TierUnavailable("llm_prompt_mismatch")
    return AnnotatorProfile(
        name="tier3", base_url=spec["base_url"], model=spec["model"], api_key=os.environ["CV_TIER3_API_KEY"].strip(),
        prompt_version=spec["prompt_version"], temperature=spec["temperature"], max_tokens=spec["max_tokens"],
        extra_body=spec["extra_body"], timeout_seconds=spec["timeout_seconds"])


def _tier3_client(profile: AnnotatorProfile, deadline: float, complete_fn):
    def call(conversation: list[dict], repeat: int) -> dict:
        for attempt in range(TIER3_ATTEMPTS):
            started = time.monotonic()
            if started >= deadline:
                break
            limited = replace(profile, timeout_seconds=min(profile.timeout_seconds, deadline - started))
            try:
                reply, usage = complete_fn(limited, conversation)
            except LlmUnavailable:
                if attempt == TIER3_ATTEMPTS - 1:
                    raise
                continue
            return {"reply": reply, "usage": usage, "latency_s": time.monotonic() - started}
        raise LlmUnavailable("deadline")
    return call


def _run_tier3(record: dict, loaded: LoadedBundle, rules: dict, llm: dict, complete_fn) -> dict:
    profile = _tier3_profile(loaded)
    if guard.residual_identifiers(record["text"]):
        raise TierUnavailable("pii_residue")
    llm.update(sent=True, model=profile.model, prompt_version=profile.prompt_version,
               endpoint_host=urlparse(profile.base_url).hostname)
    budget = tier3_budget_seconds()
    call = _tier3_client(profile, time.monotonic() + budget, complete_fn)
    future = _executor.submit(tier3.label, call, loaded.framework, record, [], 0)
    try:
        # httpx limits the gap between bytes, not the whole call, so the budget is enforced here.
        outcome = future.result(timeout=budget)
    except FutureTimeout:
        future.cancel()
        raise TierUnavailable("llm_timeout") from None
    except LlmUnavailable:
        raise TierUnavailable("llm_unavailable") from None
    llm.update(usage=outcome["usage"], cost_usd=outcome["cost_usd"], providers=outcome["providers"])
    if not any(g["valid"] for g in outcome["groups"].values()):
        raise TierUnavailable("llm_invalid_output")
    result = {}
    for code, group in outcome["groups"].items():
        valid = group["level"] is not None and group["confidence"] is not None
        result[code] = {
            "level": group["level"] or 0, "confidence": group["confidence"] if valid else 0.0, "thresholds": None,
            "evidence": [{**e, "source": "llm"} for e in group["evidence"]], "missing": group["missing_indicators"]}
    return result


def _run_tier1(record: dict, loaded: LoadedBundle, rules: dict, llm: dict, complete_fn) -> dict:
    if loaded.tier1 is None:
        raise TierUnavailable("tier1_not_loadable")
    try:
        features = loaded.tier1["vectorizer"].transform([record["text"]])
        result = {}
        for code, model in loaded.tier1["classifiers"].items():
            level, confidence = model.predict(features)
            at_least = 1 - model.level_proba(features)[0].cumsum()[:-1]
            result[code] = {"level": int(level[0]), "confidence": float(confidence[0]),
                            "thresholds": [round(float(p), 4) for p in at_least], "evidence": [], "missing": []}
        return result
    except Exception as exc:
        raise TierUnavailable("tier1_failed") from exc


def _run_tier0(record: dict, loaded: LoadedBundle, rules: dict, llm: dict, complete_fn) -> dict:
    return {code: {"level": entry["level"], "confidence": entry["confidence"], "thresholds": None, "evidence": [],
                   "missing": []} for code, entry in rules.items()}


def _run_branch_e(record: dict, loaded: LoadedBundle, rules: dict, llm: dict, complete_fn) -> dict:
    if loaded.branch_e is None:
        raise TierUnavailable("branch_e_not_loadable")
    try:
        return {code: {"level": entry["level"], "confidence": entry["confidence"], "thresholds": None,
                       "evidence": [{"start": s["start"], "end": s["end"], "indicator": s["indicator"], "source": "branch_e"}
                                    for s in entry["spans"]],
                       "missing": [m["code"] for m in entry["missing_indicators"]]}
                for code, entry in loaded.branch_e.predict(record).items()}
    except Exception as exc:
        logger.error("Branch E failed: %s", type(exc).__name__)
        raise TierUnavailable("branch_e_failed") from exc


_RUNNERS = {"branch_e": _run_branch_e, "tier3": _run_tier3, "tier1": _run_tier1, "tier0": _run_tier0}


def _explain(record: dict, loaded: LoadedBundle, attempts: list[dict]) -> dict[str, list[dict]]:
    """Branch E spans per group for a level another tier decided; empty when the bundle has no Branch E, when the
    chain already tried it, or when it fails, which `attempts` reports."""
    if loaded.bundle.branch_e_folder is None or "branch_e" in loaded.bundle.fallback_chain:
        return {}
    started = time.monotonic()
    error, found = None, {}
    try:
        found = {code: cell["evidence"] for code, cell in _run_branch_e(record, loaded, {}, {}, None).items()}
    except TierUnavailable as exc:
        error = exc.code
    attempts.append({"tier": "branch_e", "error": error, "latency_ms": round((time.monotonic() - started) * 1000)})
    return found


def _evidence(level: int, quoted: list[dict], matched: list[dict], hits: list[tier0.Hit],
              sections: list[dict]) -> list[dict]:
    if level == 0:
        return []
    spans = []
    rules = [{"start": h.start, "end": h.end, "indicator": None, "source": "rule"} for h in hits]
    found = quoted + matched
    for span in found if any(s["source"] == "branch_e" for s in found) else found + rules:
        if any(span["start"] < s["end"] and s["start"] < span["end"] and
               (span["source"] == "rule" or span["indicator"] == s["indicator"]) for s in spans):
            continue
        spans.append({**span, "section": align.section_label(sections, span["start"])})
    return sorted(spans, key=lambda s: (s["start"], s["end"]))


def _missing(group: dict, level: int, abstain: bool, suggested: list[str], evidence: list[dict]) -> list[str]:
    """Indicators of the next level the CV does not show, or of the uncertain level itself after abstention."""
    target = max(level, 1) if abstain else level + 1
    shown = {e["indicator"] for e in evidence}
    codes = [i["code"] for i in group["indicators"] if i["level"] == target and i["code"] not in shown]
    preferred = [code for code in dict.fromkeys(suggested) if code in codes]
    return preferred or codes


def analyse(document: dict, loaded: LoadedBundle, allow_llm: bool = True, complete_fn=complete) -> dict:
    """The profile of one CV. `document` has text, sections and preprocessing_version."""
    started = time.monotonic()
    bundle = loaded.bundle
    if document["preprocessing_version"] != bundle.preprocessing_version:
        raise InferenceRefused("preprocessing_version_mismatch")
    record = {"id": "cv", **document}
    rules = tier0.analyse(record, loaded.lexicon)
    llm: dict = {"sent": False}
    attempts, raw, used = [], None, None
    for tier in bundle.fallback_chain:
        tier_started = time.monotonic()
        error = None
        try:
            if tier == "tier3" and not allow_llm:
                raise TierUnavailable("llm_not_allowed")
            raw, used = _RUNNERS[tier](record, loaded, rules, llm, complete_fn), tier
        except TierUnavailable as exc:
            error = exc.code
        attempts.append({"tier": tier, "error": error, "latency_ms": round((time.monotonic() - tier_started) * 1000)})
        if raw is not None:
            break
    if raw is None:
        raise InferenceRefused("no_tier_available")

    tau, temperature = bundle.tau_for(used), bundle.temperature(used)
    matched = _explain(record, loaded, attempts) if any(cell["level"] for cell in raw.values()) else {}
    groups = []
    for group in loaded.framework["groups"]:
        cell = raw[group["code"]]
        level = cell["level"]
        confidence = float(apply_temperature(cell["confidence"], temperature))
        evidence = _evidence(level, cell["evidence"], matched.get(group["code"], []), rules[group["code"]]["hits"], record["sections"])
        reasons = []
        if confidence < tau:
            reasons.append("low_confidence")
        if bundle.require_valid_span and level >= 1 and not evidence:
            reasons.append("no_evidence_span")
        groups.append({
            "group": group["code"], "level": level,
            "status": "NEEDS_REVIEW" if reasons else "SCORED" if level else "NO_EVIDENCE",
            "abstain_reasons": reasons, "confidence": round(confidence, 4), "threshold_probabilities": cell["thresholds"],
            "evidence": evidence,
            "missing_indicators": _missing(group, level, bool(reasons), cell["missing"], evidence)})
    return {
        "bundle_version": bundle.version, "bundle_sha256": loaded.sha256,
        "framework_version": bundle.framework_version, "preprocessing_version": bundle.preprocessing_version,
        "dictionary_version": bundle.dictionary_version, "tier_used": used, "fallback": used != bundle.fallback_chain[0],
        "attempts": attempts, "llm": llm, "groups": groups,
        "latency_ms": round((time.monotonic() - started) * 1000)}
