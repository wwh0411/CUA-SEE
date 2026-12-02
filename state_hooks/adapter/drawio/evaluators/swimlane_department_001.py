"""
Task drawio-swimlane-department-001.

Instruction (paraphrased):
  Drag a horizontal swimlane template onto the canvas. Rename lane titles to
  department names (e.g. 销售部, 技术部, 财务部). Add process steps inside
  each lane. Connect them with connectors. Resize lanes to fit.

State-based check:
  - Canvas has at least one parent cell with style_base == 'swimlane' (or
    style.shape == 'swimlane').
  - At least 2 swimlane cells (lanes) have non-empty user-typed labels (i.e.
    different from the template default "Lane 1" / "Lane 2" boilerplate).
  - At least one edge cell exists (connectors).
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


# drawio's template default labels — these mean "user did not rename"
_DEFAULT_LANE_LABELS = {"Lane 1", "Lane 2", "Lane 3", "Lane 4",
                        "Pool", "Pool Lane 1", "Pool Lane 2",
                        "List", "Item 1", "Item 2"}


def _is_swimlane(cell: dict) -> bool:
    base = (cell.get("style_base") or "").lower()
    if base == "swimlane":
        return True
    style = cell.get("style") or {}
    return style.get("shape") == "swimlane"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    page = h.active_page(post)
    if page is None:
        return EvalResult.from_reasons([Reason(False, "no pages")])

    cells = page.get("cells") or []
    swimlanes = [c for c in cells if c.get("vertex") and _is_swimlane(c)]
    renamed_labels = {(c.get("value") or "").strip() for c in swimlanes
                      if (c.get("value") or "").strip()
                      and (c.get("value") or "").strip() not in _DEFAULT_LANE_LABELS}
    edges = [c for c in cells if c.get("edge")]

    return EvalResult.from_reasons([
        Reason(bool(swimlanes),
               f"at least one swimlane cell exists (got {len(swimlanes)})"),
        Reason(len(renamed_labels) >= 2,
               f"≥2 lanes renamed to non-default labels (got {len(renamed_labels)}: "
               f"{sorted(renamed_labels)})"),
        Reason(bool(edges),
               f"at least one connector edge exists (got {len(edges)})"),
    ])
