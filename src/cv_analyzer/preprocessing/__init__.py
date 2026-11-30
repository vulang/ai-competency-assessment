"""Deterministic CV preprocessing shared by data collection, research and inference (thesis §1.4.2).

Any change that can alter the output for some input (extraction, normalization, sectioning,
de-identification, quality rules) must bump PREPROCESSING_VERSION. The golden test in
tests/test_cv_pipeline.py fails when the output changes while the version stays the same.
"""

PREPROCESSING_VERSION = "pp-v1"

from .pipeline import (PreprocessResult, UnreadableDocument, UnsupportedFormat,  # noqa: E402
                       preprocess_bytes, preprocess_text)

__all__ = [
    "PREPROCESSING_VERSION",
    "PreprocessResult",
    "UnreadableDocument",
    "UnsupportedFormat",
    "preprocess_bytes",
    "preprocess_text",
]
