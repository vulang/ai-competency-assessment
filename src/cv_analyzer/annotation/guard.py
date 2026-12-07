"""Refuse to send text that still contains a detectable identifier to an LLM (thesis §2.4.3).

Preprocessing already replaced these values; this re-runs the contact detectors on the stored text
as defence in depth, e.g. for text produced by an older preprocessing version.
"""
from ..preprocessing.pii import _contact_candidates
from ..preprocessing.sections import segment

GUARDED_TYPES = ("EMAIL", "PHONE", "URL", "ID_NUMBER")


def residual_identifiers(text: str) -> list[str]:
    """Types of identifiers still detectable in text, sorted; empty when it is safe to send."""
    found = _contact_candidates(text, segment(text))
    return sorted({c.type for c in found if c.type in GUARDED_TYPES})
