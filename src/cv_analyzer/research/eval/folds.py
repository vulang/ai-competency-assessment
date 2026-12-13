"""Repeated stratified k-fold over leak groups (thesis §2.4.4, §2.14).

Documents of one leak group (pseudonym, provenance origin or near-duplicate cluster, as the
manifest records it) always fall in the same fold. Folds are stratified on each document's
highest level over the seven groups, so the rare Intermediate and Advanced documents spread
across folds. Each seed gives one repeat.
"""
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
