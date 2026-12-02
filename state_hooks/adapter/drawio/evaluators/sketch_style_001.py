"""
Task drawio-sketch-style-001.

Instruction (paraphrased):
  Create some rectangles and connectors. Select all. Enable "Sketch" style and
  change the Jiggle value to something other than the default 2.

State-based check:
  - ≥1 cell has style.sketch == "1".
  - ≥1 cell has style.jiggle set to a value other than "2" (or floating-point
    string thereof — drawio writes whatever the user typed, so we compare
    numerically).
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    sketch_cells = []
    jiggle_off_default = []
    for c in page.get("cells") or []:
        style = c.get("style") or {}
        if style.get("sketch") == "1":
            sketch_cells.append(c)
        jig = style.get("jiggle")
        if jig is not None:
            try:
                if abs(float(jig) - 2.0) > 0.0001:
                    jiggle_off_default.append(c)
            except ValueError:
                pass

    return EvalResult.from_reasons([
        Reason(bool(sketch_cells),
               f"at least one cell has sketch=1 (got {len(sketch_cells)})"),
        Reason(bool(jiggle_off_default),
               f"at least one cell has jiggle != 2 (got {len(jiggle_off_default)})"),
    ])
