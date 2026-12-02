"""
Task krita-brush-preset-001.

Instruction:
  Select the brush preset "Basic-5 Size Opacity" in the active view.

State-based check:
  - view.current_brush_preset_name == "Basic-5 Size Opacity"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "Basic-5 Size Opacity"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    v = h.view(post)
    if v is None:
        return EvalResult.from_reasons([Reason(False, "no active view")])
    return EvalResult.from_reasons([
        h.assert_eq(v.get("current_brush_preset_name"), TARGET,
                    "view.current_brush_preset_name"),
    ])
