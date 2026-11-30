import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cv_analyzer.preprocessing import ocr  # noqa: E402
from cv_analyzer.research import synthetic  # noqa: E402

needs_font = pytest.mark.skipif(synthetic.find_font() is None,
                                reason="no TrueType font with Vietnamese glyphs to render PDF fixtures")
needs_ocr = pytest.mark.skipif(ocr.engine() is None, reason="Tesseract with vie+eng is not installed")


def spec_for(output: str, layout: str, seed: int = 7):
    """First synthetic CV spec rendered with the given output format and layout."""
    for index in range(len(synthetic.FORMATS)):
        spec = synthetic.make_spec(index, seed)
        if (spec.output, spec.layout) == (output, layout):
            return spec
    raise ValueError((output, layout))
