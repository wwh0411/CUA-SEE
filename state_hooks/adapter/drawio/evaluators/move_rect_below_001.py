"""
Task drawio-move-rect-below-001.

Instruction (paraphrased):
  Move rectangle A so that:
    - A's horizontal center == B's horizontal center
    - A's top edge - B's bottom edge == 20 pixels exactly
  B's position, size, and style must be unchanged.

State-based check:
  Locate A and B on the active page. Compute geometric constraints with tol=1.
  If a pre-snapshot is provided, also verify B is byte-identical (position,
  size, style_raw) to its pre-state. Otherwise we only check the relative
  constraint between A and B, matching the original state-based evaluator.
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    by_label: dict[str, dict] = {}
    for c in page.get("cells") or []:
        if c.get("vertex") and c.get("value") in ("A", "B"):
            by_label.setdefault(c["value"], c)

    if "A" not in by_label or "B" not in by_label:
        return EvalResult.from_reasons([
            Reason(False, f"missing A/B (have {list(by_label)})")])

    A_geom = by_label["A"].get("geometry") or {}
    B_geom = by_label["B"].get("geometry") or {}
    for fld in ("x", "y", "width", "height"):
        if A_geom.get(fld) is None or B_geom.get(fld) is None:
            return EvalResult.from_reasons([
                Reason(False, f"missing geometry.{fld} on A or B")])

    A_cx = A_geom["x"] + A_geom["width"] / 2
    B_cx = B_geom["x"] + B_geom["width"] / 2
    gap = A_geom["y"] - (B_geom["y"] + B_geom["height"])

    reasons = [
        Reason(abs(A_cx - B_cx) <= 1,
               f"horizontal centers aligned: A_cx={A_cx}, B_cx={B_cx}, "
               f"diff={A_cx - B_cx:.2f}"),
        Reason(abs(gap - 20) <= 1,
               f"vertical gap (A.top - B.bottom): expected 20, got {gap:.2f}"),
    ]

    if pre is not None:
        pre_page = h.active_page(pre)
        if pre_page is not None:
            pre_B = next((c for c in pre_page.get("cells") or []
                          if c.get("vertex") and c.get("value") == "B"), None)
            if pre_B is not None:
                pre_geom = pre_B.get("geometry") or {}
                geom_same = all(
                    (pre_geom.get(k) is not None and B_geom.get(k) is not None
                     and abs((pre_geom[k] or 0) - (B_geom[k] or 0)) <= 0.001)
                    for k in ("x", "y", "width", "height")
                )
                reasons.append(Reason(geom_same,
                    f"B unchanged in geometry "
                    f"(pre={pre_geom}, post={B_geom})"))
                reasons.append(Reason(pre_B.get("style_raw") == by_label["B"].get("style_raw"),
                    "B's style is unchanged"))

    return EvalResult.from_reasons(reasons)
