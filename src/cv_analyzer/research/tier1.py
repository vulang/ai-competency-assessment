"""Tier 1: TF-IDF with Logistic Regression, Linear SVM and XGBoost (thesis §2.7).

Features are the union of word 1–2-gram and character 3–5-gram TF-IDF (sublinear tf); min_df and
max_df are chosen by inner cross-validation, as are C for the linear models. Each of the seven
groups gets its own classifier, in one of two encodings:

- softmax: one multiclass model over the levels; the prediction is the most probable level;
- cumulative: three binary models for P(y ≥ 1), P(y ≥ 2), P(y ≥ 3), made monotone by a running
  minimum; the prediction is the number of thresholds with probability ≥ 0.5.

Every model is weighted by class (balanced). XGBoost has a depth limit, stops early on a held-out
part of its training data, and sees only the max_features n-grams with the highest chi² against
its labels, chosen on its training data: trees over every n-gram were too slow for nested CV.

A level, or a threshold side, with fewer than min_support training examples cannot be learned (a
calibrated SVM needs one per calibration fold): in softmax its examples join the level below, and
in cumulative the threshold becomes a constant, the share of positives. The same rule applies to
every model, so they are compared on equal terms.

Confidence is the probability of the predicted level, uncalibrated (calibration is Phase 7).
"""
from collections import Counter
from dataclasses import dataclass, field
from itertools import product

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_selection import SelectKBest, chi2
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import FeatureUnion
from sklearn.svm import LinearSVC
from sklearn.utils.class_weight import compute_sample_weight

from .dataset import GROUPS
from .eval import metrics
from .eval.folds import folds

LEVELS = 4
MODELS = ("logreg", "linear_svm", "xgboost")
ENCODINGS = ("softmax", "cumulative")


def vectorizer(min_df: int, max_df: float, word_ngram=(1, 2), char_ngram=(3, 5)) -> FeatureUnion:
    common = {"lowercase": True, "sublinear_tf": True, "min_df": min_df, "max_df": max_df, "dtype": np.float32}
    return FeatureUnion([
        ("word", TfidfVectorizer(analyzer="word", ngram_range=tuple(word_ngram), **common)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=tuple(char_ngram), **common)),
    ])


def _classifier(model: str, params: dict, seed: int):
    if model == "logreg":
        return LogisticRegression(alpha=1 / params["C"], class_weight="balanced", max_iter=5000)
    if model == "linear_svm":
        return CalibratedClassifierCV(LinearSVC(C=params["C"], class_weight="balanced", max_iter=20000,
                                                random_state=seed), cv=3, method="sigmoid")
    raise ValueError(model)


def _fit_xgboost(X, y: np.ndarray, params: dict, seed: int):
    from xgboost import XGBClassifier
    selector = SelectKBest(chi2, k=min(params["max_features"], X.shape[1])).fit(X, y)
    X = selector.transform(X)
    try:
        X_fit, X_stop, y_fit, y_stop = train_test_split(X, y, test_size=params["validation_fraction"],
                                                        random_state=seed, stratify=y)
    except ValueError:
        X_fit, X_stop, y_fit, y_stop = train_test_split(X, y, test_size=params["validation_fraction"],
                                                        random_state=seed)
    classes = len(np.unique(y))
    model = XGBClassifier(
        n_estimators=params["n_estimators"], max_depth=params["max_depth"], learning_rate=params["learning_rate"],
        subsample=params["subsample"], colsample_bytree=params["colsample_bytree"],
        early_stopping_rounds=params["early_stopping_rounds"], tree_method="hist", random_state=seed, n_jobs=1,
        objective="binary:logistic" if classes == 2 else "multi:softprob",
        eval_metric="logloss" if classes == 2 else "mlogloss")
    model.fit(X_fit, y_fit, sample_weight=compute_sample_weight("balanced", y_fit),
              eval_set=[(X_stop, y_stop)], verbose=False)
    return lambda X_new: model.predict_proba(selector.transform(X_new))


def _fit_proba(model: str, X, y: np.ndarray, params: dict, seed: int):
    """Fit on labels 0..K-1 and return a function giving (n, K) probabilities."""
    if model == "xgboost":
        return _fit_xgboost(X, y, params, seed)
    return _classifier(model, params, seed).fit(X, y).predict_proba


def clip_rare(y: np.ndarray, min_support: int) -> np.ndarray:
    """Merge each level with fewer than min_support examples into the level below, from the top."""
    y = y.copy()
    for level in range(LEVELS - 1, 0, -1):
        if 0 < np.sum(y == level) < min_support:
            y[y == level] = level - 1
    return y


@dataclass
class GroupModel:
    model: str
    encoding: str
    params: dict
    min_support: int
    seed: int
    _parts: list = field(default_factory=list)

    def fit(self, X, y: np.ndarray) -> "GroupModel":
        self._parts = []
        if self.encoding == "softmax":
            y = clip_rare(y, self.min_support)
            classes = np.unique(y)
            if len(classes) == 1:
                self._parts.append(("constant", classes, None))
            else:
                index = np.searchsorted(classes, y)
                self._parts.append(("fitted", classes, _fit_proba(self.model, X, index, self.params, self.seed)))
        else:
            for k in range(1, LEVELS):
                positive = (y >= k).astype(int)
                if min(positive.sum(), len(positive) - positive.sum()) < self.min_support:
                    self._parts.append(("constant", float(positive.mean()), None))
                else:
                    self._parts.append(("fitted", None, _fit_proba(self.model, X, positive, self.params, self.seed)))
        return self

    def level_proba(self, X) -> np.ndarray:
        n = X.shape[0]
        if self.encoding == "softmax":
            kind, classes, proba = self._parts[0]
            result = np.zeros((n, LEVELS))
            if kind == "constant":
                result[:, classes[0]] = 1.0
            else:
                result[:, classes] = proba(X)
            return result
        at_least = np.column_stack([np.full(n, value) if kind == "constant" else proba(X)[:, 1]
                                    for kind, value, proba in self._parts])
        at_least = np.minimum.accumulate(at_least, axis=1)
        bounds = np.column_stack([np.ones(n), at_least, np.zeros(n)])
        return bounds[:, :-1] - bounds[:, 1:]

    def predict(self, X) -> tuple[np.ndarray, np.ndarray]:
        proba = self.level_proba(X)
        if self.encoding == "softmax":
            level = proba.argmax(axis=1)
        else:
            level = (1 - np.cumsum(proba, axis=1)[:, :-1] >= 0.5).sum(axis=1)
        return level, proba[np.arange(len(level)), level]


def fit_predict(X_train, Y_train: np.ndarray, X_test, model: str, encoding: str, params: dict,
                min_support: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Levels and confidences (n_test, 7) from one model per group."""
    levels = np.zeros((X_test.shape[0], len(GROUPS)), dtype=int)
    confidence = np.zeros((X_test.shape[0], len(GROUPS)))
    for g in range(len(GROUPS)):
        fitted = GroupModel(model, encoding, params, min_support, seed).fit(X_train, Y_train[:, g])
        levels[:, g], confidence[:, g] = fitted.predict(X_test)
    return levels, confidence


def _grid(spec: dict) -> list[dict]:
    keys = sorted(spec)
    return [dict(zip(keys, values)) for values in product(*(spec[k] for k in keys))]


def variants(config: dict) -> list[str]:
    return [f"{m}-{e}" for m in config["models"] for e in config["encodings"]]


def nested(texts: list[str], Y: np.ndarray, groups: np.ndarray, test_texts: list[str],
           config: dict, learnable: tuple[str, ...], seed: int) -> dict[str, dict]:
    """Choose features and parameters per variant by inner group k-fold, refit, predict the test texts.

    Returns, per variant, the chosen parameters and the test levels and confidences.
    """
    tfidf_grid = _grid({"min_df": config["tfidf"]["min_df"], "max_df": config["tfidf"]["max_df"]})
    fixed = {"word_ngram": config["tfidf"]["word_ngram"], "char_ngram": config["tfidf"]["char_ngram"]}
    inner = folds(Y, groups, config["inner_folds"], seed)
    candidates = {}
    for tfidf in tfidf_grid:
        oof: dict[tuple, np.ndarray] = {}
        for train, val in inner:
            vec = vectorizer(**tfidf, **fixed)
            X_train = vec.fit_transform([texts[i] for i in train])
            X_val = vec.transform([texts[i] for i in val])
            for model in config["models"]:
                for params in _grid(config[model].get("grid", {})):
                    for encoding in config["encodings"]:
                        key = (model, encoding, tuple(sorted(params.items())))
                        levels, _ = fit_predict(X_train, Y[train], X_val, model, encoding,
                                                {**config[model].get("fixed", {}), **params},
                                                config["min_support"], seed)
                        oof.setdefault(key, np.zeros_like(Y))[val] = levels
        for (model, encoding, params), pred in oof.items():
            score = metrics.summary(Y, pred, learnable)["macro_f1_learnable"]
            name = f"{model}-{encoding}"
            if name not in candidates or score > candidates[name][0]:
                candidates[name] = (score, tfidf, dict(params))
    result, cache = {}, {}
    for name, (score, tfidf, params) in candidates.items():
        model, encoding = name.split("-")
        key = tuple(sorted(tfidf.items()))
        if key not in cache:
            vec = vectorizer(**tfidf, **fixed)
            cache[key] = (vec.fit_transform(texts), vec.transform(test_texts))
        X_train, X_test = cache[key]
        levels, confidence = fit_predict(X_train, Y, X_test, model, encoding,
                                         {**config[model].get("fixed", {}), **params}, config["min_support"], seed)
        result[name] = {"params": {**tfidf, **params}, "inner_score": score,
                        "levels": levels, "confidence": confidence}
    return result


def modal_params(chosen: list[dict]) -> dict:
    """The parameter set chosen most often across outer folds."""
    counts = Counter(tuple(sorted(p.items())) for p in chosen)
    return dict(counts.most_common(1)[0][0])
