"""
Task drawio-modify-style-size-001.

Instruction:
  Open /home/user/Documents/component-style.drawio. Select the rectangle
  labeled 'Component' and (1) change its fill color to red (#FF0000), and
  (2) resize it so width=200, height=150. Save the file.

State-based check:
  - Locate the cell whose value == "Component" on the active page.
  - style.fillColor must equal #FF0000 (case-insensitive).
  - geometry.width ≈ 200, geometry.height ≈ 150 (tol=2 to match the original
    trace-based evaluator's tolerance).
  - meta.modified must be False (the file was saved).
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


TARGET_LABEL = "Component"
EXPECTED_FILL = "#FF0000"
EXPECTED_W, EXPECTED_H, TOL = 200, 150, 2


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages in snapshot")])

    candidates = h.find_cells(page, label=TARGET_LABEL, vertex=True)
    if not candidates:
        return EvalResult.from_reasons([
            Reason(False, f"no vertex labeled {TARGET_LABEL!r} on active page")
        ])

    # If multiple share the label we evaluate against the best match (one whose
    # geometry is closest to the target size). This avoids false-negatives when
    # the user duplicates the shape during the task.
    def score(c):
        g = c.get("geometry") or {}
        w, h_ = g.get("width") or 0, g.get("height") or 0
        return abs(w - EXPECTED_W) + abs(h_ - EXPECTED_H)
    cell = min(candidates, key=score)
    geom = cell.get("geometry") or {}
    style = cell.get("style") or {}

    reasons = [
        h.assert_color_eq(style.get("fillColor"), EXPECTED_FILL, "fillColor"),
        h.assert_close(geom.get("width"),  EXPECTED_W, "width",  TOL),
        h.assert_close(geom.get("height"), EXPECTED_H, "height", TOL),
        Reason(post.meta.modified is False,
               f"file saved (modified={post.meta.modified})"),
    ]
    return EvalResult.from_reasons(reasons)
