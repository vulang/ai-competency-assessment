"""LLM annotation of de-identified CVs (Phase 4, thesis §2.3, §2.4.2).

Two independently configured LLM annotators label each CV for the seven groups on the 0–3 scale and
quote their evidence; a human adjudicates where they disagree. The LLM returns quotes, never offsets:
`align` locates each quote in the stored text, so every span points at the exact normalized text the
annotation guide requires. Only de-identified text is sent (thesis §2.4.3), and `guard` refuses text
in which an identifier is still detectable.
"""

from .annotate import AnnotationError, annotate
from .llm import AnnotatorProfile, load_profiles
from .prompts import PROMPT_VERSIONS

__all__ = ["PROMPT_VERSIONS", "AnnotationError", "AnnotatorProfile", "annotate", "load_profiles"]
