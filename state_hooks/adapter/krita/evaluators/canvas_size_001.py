"""
Task krita-canvas-size-001.

Instruction:
  Create a new 1920×1080 RGB document.

State-based check:
  - active_document.width == 1920
  - active_document.height == 1080
  - active_document.color_model == "RGBA"
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    d = h.active_document(post)
    if d is None:
        return EvalResult.from_reasons([Reason(False, "no active document")])
    return EvalResult.from_reasons([
        h.assert_eq(d.get("width"), 1920, "active_document.width"),
        h.assert_eq(d.get("height"), 1080, "active_document.height"),
        h.assert_eq(d.get("color_model"), "RGBA", "active_document.color_model"),
    ])
