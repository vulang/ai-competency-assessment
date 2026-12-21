"""Repeated stratified k-fold over leak groups (thesis §2.4.4, §2.14).

Documents of one leak group (pseudonym, provenance origin or near-duplicate cluster, as the
manifest records it) always fall in the same fold. Folds are stratified on each document's
highest level over the seven groups, so the rare Intermediate and Advanced documents spread
across folds. Each seed gives one repeat.
"""
import hashlib
import json
import warnings

import numpy as np
from sklearn.model_selection import StratifiedGroupKFold

Fold = tuple[np.ndarray, np.ndarray]


def strata(labels: np.ndarray) -> np.ndarray:
    return labels.max(axis=1)


def folds(labels: np.ndarray, groups: np.ndarray, n_splits: int, seed: int) -> list[Fold]:
    splitter = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    with warnings.catch_warnings():
        # A level rarer than n_splits cannot appear in every fold; the split is still valid.
        warnings.filterwarnings("ignore", message="The least populated class", category=UserWarning)
        return list(splitter.split(np.zeros(len(labels)), strata(labels), groups))


def repeated_folds(labels: np.ndarray, groups: np.ndarray, n_splits: int, seeds: list[int]) -> list[list[Fold]]:
    return [folds(labels, groups, n_splits, seed) for seed in seeds]


def fold_sha256(splits: list[list[Fold]], ids: list[str]) -> str:
    """A hash of which fold each document is in, per repeat, so runs can show they used the same folds."""
    assignment = []
    for repeat in splits:
        fold_of = np.zeros(len(ids), dtype=int)
        for k, (_, test) in enumerate(repeat):
            fold_of[test] = k
        assignment.append(dict(zip(ids, fold_of.tolist())))
    return hashlib.sha256(json.dumps(assignment, sort_keys=True).encode()).hexdigest()
