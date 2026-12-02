"""
Task blender-solidify-modifier-001.

Instruction:
  Apply a Solidify modifier with thickness 3.0 to the object named
  "CupBody".

State-based check:
  - object "CupBody" exists
  - it has a modifier of type SOLIDIFY with thickness ≈ 3.0 (tol 0.05)
"""

from __future__ import annotations

from ...core.schema import CanonicalState, EvalResult, Reason
from . import _base as h


def evaluate(pre: CanonicalState | None, post: CanonicalState) -> EvalResult:
    obj = h.find_object(post, "CupBody")
    if obj is None:
        return EvalResult.from_reasons([Reason(False, "no object named 'CupBody'")])
    mod = h.find_modifier(obj, type="SOLIDIFY")
    if mod is None:
        return EvalResult.from_reasons([
            Reason(False, "no SOLIDIFY modifier on CupBody"),
        ])
    return EvalResult.from_reasons([
        Reason(True, f"SOLIDIFY modifier present (name={mod.get('name')!r})"),
        h.assert_close(mod.get("props", {}).get("thickness"), 3.0,
                       "solidify.thickness", tol=0.05),
    ])
