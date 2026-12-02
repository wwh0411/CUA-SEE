"""
Task krita-layer-added-001.

Instruction:
  Add a new paint layer named "Sketch" to the active document.

State-based check:
  - the layer tree contains a layer named "Sketch"
  - its type is "paintlayer"
  - it is visible
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "Sketch"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    layer = h.find_layer(post, TARGET)
    if layer is None:
        return EvalResult.from_reasons([
            Reason(False, f"no layer named {TARGET!r}")])
    return EvalResult.from_reasons([
        Reason(True, f"layer {TARGET!r} present"),
        h.assert_eq(layer.get("type"), "paintlayer", "layer.type"),
        h.assert_eq(layer.get("visible"), True, "layer.visible"),
    ])
