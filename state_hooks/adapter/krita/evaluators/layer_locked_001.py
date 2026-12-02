"""
Task krita-layer-locked-001.

Instruction:
  Lock the "Background" layer.

State-based check:
  - the "Background" layer exists and has locked=True
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h

TARGET = "Background"


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    layer = h.find_layer(post, TARGET)
    if layer is None:
        return EvalResult.from_reasons([
            Reason(False, f"no layer named {TARGET!r}")])
    return EvalResult.from_reasons([
        h.assert_eq(layer.get("locked"), True, "layer.locked"),
    ])
