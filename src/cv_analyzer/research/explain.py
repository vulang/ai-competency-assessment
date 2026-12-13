"""Tier 1 explanations: the n-grams that weigh most, linear SHAP for a few CVs, and proxy flags (thesis §3.4).

The explained model is TF-IDF + Logistic Regression for P(level ≥ Basic) per group, fitted on the
whole development set with the parameters chosen most often in the cross-validation. For a linear
model on independent features, the SHAP value of feature j is coef_j × (x_j − mean_j), so no SHAP
library is needed.

An n-gram is flagged as a possible proxy when one of its words occurs mostly (at least half of its
occurrences in the development texts) in one of these places: the job title in a CV's header (the
role shortcut the EDA found, thesis §3.3), section headings, institution names, or placeholders left
by de-identification. Flagged features can predict the label from who the candidate is or how the CV
is laid out rather than from what they did. Words that are common elsewhere, such as "data", are
not flagged just because some titles contain them.
"""
import re
from collections import Counter

import numpy as np
from sklearn.linear_model import LogisticRegression

from .dataset import GROUPS
from .tier1 import vectorizer

_WORD = re.compile(r"\w+", re.UNICODE)
_PLACEHOLDER = re.compile(r"\[([A-Z_]+)\]")


def proxy_vocabulary(records: list[dict], share: float = 0.5) -> dict[str, set[str]]:
    total = Counter()
    sources = {name: Counter() for name in ("header_title", "section_heading", "institution", "placeholder")}

    def count(source: str, text: str) -> None:
        sources[source].update(w.lower() for w in _WORD.findall(text))

    for record in records:
        text = record.get("text") or ""
        total.update(w.lower() for w in _WORD.findall(text))
        for name in _PLACEHOLDER.findall(text):
            count("placeholder", name)
        for section in record.get("sections") or []:
            count("section_heading", section.get("heading") or "")
            if section["label"] == "HEADER":
                count("header_title", text[section["start"]:section["end"]])
        for institution in record.get("institutions") or []:
            count("institution", text[institution["start"]:institution["end"]])
    return {name: {w for w, n in counter.items() if n >= share * total[w]} for name, counter in sources.items()}


def proxy_flags(feature: str, vocabulary: dict[str, set[str]]) -> list[str]:
    kind, _, gram = feature.partition("__")
    words = _WORD.findall(gram.lower())
    if kind == "char":
        words = [gram.strip().lower()] if gram.startswith(" ") and gram.endswith(" ") else []
    return [name for name, vocab in vocabulary.items() if any(w in vocab for w in words)]


def explain(records: list[dict], labels: np.ndarray, params: dict, tfidf_fixed: dict, top: int,
            oof_levels: np.ndarray, oof_confidence: np.ndarray, groups: tuple[str, ...], docs_per_group: int) -> dict:
    texts = [r["text"] for r in records]
    vec = vectorizer(params["min_df"], params["max_df"], **tfidf_fixed)
    X = vec.fit_transform(texts)
    names = vec.get_feature_names_out()
    mean = np.asarray(X.mean(axis=0)).ravel()
    vocabulary = proxy_vocabulary(records)
    result = {"model": "logreg P(level ≥ 1)", "params": params, "groups": {}}
    for group in groups:
        g = GROUPS.index(group)
        y = (labels[:, g] >= 1).astype(int)
        if y.sum() < 2:
            continue
        clf = LogisticRegression(alpha=1 / params["C"], class_weight="balanced", max_iter=5000).fit(X, y)
        coef = clf.coef_[0]
        order = np.argsort(coef)

        def describe(index):
            return [{"feature": names[j], "weight": round(float(coef[j]), 4),
                     "proxy": proxy_flags(names[j], vocabulary)} for j in index]

        positive, negative = describe(order[::-1][:top]), describe(order[:top])
        examples = []
        evidence_pred = oof_levels[:, g] >= 1
        for kind, mask in (("true_positive", evidence_pred & (y == 1)), ("false_positive", evidence_pred & (y == 0))):
            candidates = np.flatnonzero(mask)
            for i in candidates[np.argsort(-oof_confidence[candidates, g])][:docs_per_group]:
                row = X[i].toarray().ravel()
                shap = coef * (row - mean)
                strongest = np.argsort(-np.abs(shap))[:top]
                examples.append({"id": records[i]["id"], "kind": kind, "label": int(labels[i, g]),
                                 "oof_level": int(oof_levels[i, g]),
                                 "contributions": [{"feature": names[j], "shap": round(float(shap[j]), 4),
                                                    "proxy": proxy_flags(names[j], vocabulary)} for j in strongest]})
        flagged = sum(bool(f["proxy"]) for f in positive + negative)
        result["groups"][group] = {"positive": positive, "negative": negative, "examples": examples,
                                   "proxy_share_top": round(flagged / (2 * top), 3)}
    return result
